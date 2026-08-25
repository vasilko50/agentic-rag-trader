"""Standalone integration test proving the new real-margin-utilization
gate (account.margin_used / account.equity, see
DonchianStrategyConfig.margin_utilization_cap and
nautilus_integration/trend_strategy.py's _check_margin_utilization)
actually rejects a real entry attempt and persists the rejection to the
audit DB — the same standard already applied to REJECTED_ZERO_SIZE,
the portfolio drawdown halt, and the notional/cluster cap.

This gate is inert in every other backtest in this project (every
catalog instrument has margin_init=margin_maint=0, so
account.balance_locked() never moves) — it only matters live, reading
IB's real AccountState. To prove it fires without a live Gateway, this
script injects a fabricated AccountState directly (same technique as
test_risk_actor_halt.py's LossInjector) setting `locked` to 60% of
equity — comfortably above the 50% default cap — right before a forced
breakout, then checks that the entry is rejected with
REJECTED_MARGIN_UTILIZATION and the rejection is persisted.

Usage:
    python runners/test_margin_utilization_audit.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from nautilus_trader.backtest.engine import BacktestEngine, BacktestEngineConfig
from nautilus_trader.common.actor import Actor
from nautilus_trader.config import ActorConfig
from nautilus_trader.core.uuid import UUID4
from nautilus_trader.model.currencies import USD
from nautilus_trader.model.data import Bar, BarType
from nautilus_trader.model.enums import AccountType, OmsType
from nautilus_trader.model.events.account import AccountState
from nautilus_trader.model.identifiers import Venue
from nautilus_trader.model.objects import AccountBalance, Money, Price, Quantity
from nautilus_trader.test_kit.providers import TestInstrumentProvider

from database.db_manager import DatabaseManager
from database.schema import FallbackEvent
from nautilus_integration.trend_config import DonchianStrategyConfig
from nautilus_integration.trend_strategy import DonchianTrendStrategy

VENUE = "TESTMARGIN"
AUDIT_DB_PATH = "./data/test_margin_utilization_audit.db"
CB_STATE_PATH = "./data/test_margin_utilization_cb.json"
DAY_NS = 86_400_000_000_000
START_TS = 1_622_505_600_000_000_000  # 2021-06-01T00:00:00Z, inside TestInstrumentProvider's default contract window
MARGIN_UTILIZATION_CAP = 0.5
INJECTED_LOCKED_FRACTION = 0.6  # 60% of equity, above the 50% cap


class MarginInjectorConfig(ActorConfig, frozen=True):
    bar_type: str
    venue: str
    locked_fraction: float


class MarginInjector(Actor):
    """Test-only actor: sets balance_locked to a fixed fraction of
    starting equity on its first bar, from inside the running engine —
    same technique as test_risk_actor_halt.py's LossInjector."""

    def __init__(self, config: MarginInjectorConfig) -> None:
        super().__init__(config)
        self._injected = False

    def on_start(self) -> None:
        self.subscribe_bars(BarType.from_str(self.config.bar_type))

    def on_bar(self, bar: Bar) -> None:
        if self._injected:
            return
        account = self.portfolio.account(Venue(self.config.venue))
        equity = account.balance_total(USD).as_decimal()
        locked = Money(float(equity) * self.config.locked_fraction, USD)
        free = Money(float(equity) - float(locked), USD)
        total = Money(float(equity), USD)
        state = AccountState(
            account_id=account.id,
            account_type=AccountType.MARGIN,
            base_currency=USD,
            reported=True,
            balances=[AccountBalance(total, locked, free)],
            margins=[],
            info={},
            event_id=UUID4(),
            ts_event=bar.ts_event,
            ts_init=bar.ts_init,
        )
        self.portfolio.update_account(state)
        self._injected = True
        self.log.warning(f"[TEST] Injected margin_locked={locked} on equity={equity}")


def _make_bar(bar_type: BarType, precision: int, o: float, h: float, l: float, c: float, ts: int) -> Bar:
    return Bar(
        bar_type=bar_type,
        open=Price(round(o, precision), precision=precision),
        high=Price(round(h, precision), precision=precision),
        low=Price(round(l, precision), precision=precision),
        close=Price(round(c, precision), precision=precision),
        volume=Quantity(1, precision=0),
        ts_event=ts, ts_init=ts,
    )


def main() -> int:
    for path in (AUDIT_DB_PATH, CB_STATE_PATH):
        p = Path(path)
        if p.exists():
            p.unlink()

    engine = BacktestEngine(config=BacktestEngineConfig(trader_id="MARGINUTILTEST-001"))
    engine.add_venue(
        venue=Venue(VENUE),
        oms_type=OmsType.NETTING,
        account_type=AccountType.MARGIN,
        base_currency=USD,
        starting_balances=[Money(1_000_000, USD)],
    )

    instrument = TestInstrumentProvider.future(symbol="ZN", underlying="ZN", venue=VENUE)
    engine.add_instrument(instrument)
    bar_type = BarType.from_str(f"{instrument.id}-1-DAY-LAST-EXTERNAL")
    precision = instrument.price_increment.precision

    bars = [
        _make_bar(bar_type, precision, 99.9, 100.1, 99.8, 100.0, START_TS),               # day1: warmup, injector fires here
        _make_bar(bar_type, precision, 100.0, 110.5, 99.9, 110.0, START_TS + DAY_NS),     # day2: breakout, should be rejected
    ]
    engine.add_data(bars)

    engine.add_strategy(DonchianTrendStrategy(config=DonchianStrategyConfig(
        instrument_id=instrument.id, bar_type=bar_type, contract_multiplier=1.0,
        entry_period=1, exit_period=1, atr_period=1, order_id_tag="ZN",
        circuit_breaker_enabled=False, circuit_breaker_state_path=CB_STATE_PATH,
        audit_db_path=AUDIT_DB_PATH,
        margin_utilization_cap=MARGIN_UTILIZATION_CAP,
    )))
    engine.add_actor(MarginInjector(config=MarginInjectorConfig(
        bar_type=str(bar_type), venue=VENUE, locked_fraction=INJECTED_LOCKED_FRACTION,
    )))

    print(f"margin_utilization_cap={MARGIN_UTILIZATION_CAP}, injecting locked={INJECTED_LOCKED_FRACTION:.0%} of equity")
    print("Running: injector sets margin_locked=60% on day 1, ZN breaks out day 2...")
    engine.run()

    positions = engine.trader.generate_positions_report()
    print(f"\nPositions actually opened: {len(positions)}")

    db_manager = DatabaseManager(db_path=AUDIT_DB_PATH)
    with db_manager.get_session() as session:
        events = session.query(FallbackEvent).filter(FallbackEvent.reason == "REJECTED_MARGIN_UTILIZATION").all()
        rows = [(e.timestamp, e.instrument_id, e.reason, e.detail) for e in events]

    print(f"\nFallbackEvent rows with reason='REJECTED_MARGIN_UTILIZATION': {len(rows)}")
    for ts, instrument_id, reason, detail in rows:
        print(f"  {ts} | {instrument_id} | {reason} | {detail}")

    if not positions.empty:
        print("\nFAIL: a position was opened despite margin utilization being above the cap.")
        return 1
    if not rows:
        print("\nFAIL: no REJECTED_MARGIN_UTILIZATION row was persisted — the entry was silently skipped instead of audit-logged.")
        return 1

    print("\nPASS: the breakout was correctly rejected due to real margin utilization exceeding the cap, and the rejection was persisted to the audit DB.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
