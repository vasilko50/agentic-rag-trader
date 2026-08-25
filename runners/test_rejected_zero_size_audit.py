"""Standalone integration test proving the REJECTED_ZERO_SIZE audit
wiring actually persists a row — the other item flagged as remaining
verification (alongside the halt-path test in
runners/test_risk_actor_halt.py) before the delayed-data plumbing phase
counts as done. This was the original reason GC was kept in the first
IB Gateway smoke test (--symbols CL GC ZN): GC was the market that
silently zero-rounded under the old 10% max_position_size_pct cap
before that bug was found and fixed. This script proves the FIX end to
end without waiting on a real GC breakout, which could be months away.

Forces a real breakout deterministically (entry_period=1 so the
Donchian channel is "warmed up" after a single bar, same technique as
the halt-path test), with max_position_size_pct set absurdly small so
_position_size() in signals/trend_following.py is guaranteed to round
to zero — then checks the audit DB directly for a persisted
FallbackEvent row with reason='REJECTED_ZERO_SIZE', not just that the
in-memory evaluate_entry() call returned the right rejection_reason
(that part was already covered by tests/unit/test_signals.py — this
script is specifically about the DB write actually happening from
inside a running Strategy).

Usage:
    python runners/test_rejected_zero_size_audit.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from nautilus_trader.backtest.engine import BacktestEngine, BacktestEngineConfig
from nautilus_trader.model.currencies import USD
from nautilus_trader.model.data import Bar, BarType
from nautilus_trader.model.enums import AccountType, OmsType
from nautilus_trader.model.identifiers import Venue
from nautilus_trader.model.objects import Money, Price, Quantity
from nautilus_trader.test_kit.providers import TestInstrumentProvider

from database.db_manager import DatabaseManager
from database.schema import FallbackEvent
from nautilus_integration.trend_config import DonchianStrategyConfig
from nautilus_integration.trend_strategy import DonchianTrendStrategy

VENUE = "ZEROSIZE"
AUDIT_DB_PATH = "./data/test_rejected_zero_size_audit.db"
CB_STATE_PATH = "./data/test_rejected_zero_size_cb.json"
DAY_NS = 86_400_000_000_000
START_TS = 1_700_000_000_000_000_000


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

    engine = BacktestEngine(config=BacktestEngineConfig(trader_id="ZEROSIZETEST-001"))
    engine.add_venue(
        venue=Venue(VENUE),
        oms_type=OmsType.NETTING,
        account_type=AccountType.MARGIN,
        base_currency=USD,
        starting_balances=[Money(1_000_000, USD)],
    )

    instrument = TestInstrumentProvider.future(symbol="ZSZFUT", underlying="ZSZ", venue=VENUE)
    engine.add_instrument(instrument)
    bar_type = BarType.from_str(f"{instrument.id}-1-DAY-LAST-EXTERNAL")
    precision = instrument.price_increment.precision

    bars = [
        # Bar 0: small range so ATR is warmed up non-zero; also sets the
        # entry_period=1 Donchian upper band at high=100.1 for bar 1 to break.
        _make_bar(bar_type, precision, 99.9, 100.1, 99.8, 100.0, START_TS),
        # Bar 1: genuine breakout (high clears bar 0's upper band by a lot).
        _make_bar(bar_type, precision, 100.0, 110.5, 99.9, 110.0, START_TS + DAY_NS),
    ]
    engine.add_data(bars)

    strategy_config = DonchianStrategyConfig(
        instrument_id=instrument.id,
        bar_type=bar_type,
        contract_multiplier=100.0,
        entry_period=1,
        exit_period=1,
        atr_period=1,
        # Absurdly small on purpose: guarantees _position_size()'s
        # size_by_max rounds to 0 regardless of ATR/price, without
        # needing to reproduce GC's exact real-world notional.
        max_position_size_pct=0.0001,
        circuit_breaker_enabled=False,
        circuit_breaker_state_path=CB_STATE_PATH,
        audit_db_path=AUDIT_DB_PATH,
        order_id_tag="ZEROSIZE",
    )
    engine.add_strategy(DonchianTrendStrategy(config=strategy_config))

    print(f"Running 2-bar forced-breakout test with max_position_size_pct={strategy_config.max_position_size_pct}...")
    engine.run()

    db_manager = DatabaseManager(db_path=AUDIT_DB_PATH)
    with db_manager.get_session() as session:
        events = session.query(FallbackEvent).filter(FallbackEvent.reason == "REJECTED_ZERO_SIZE").all()
        rows = [(e.timestamp, e.instrument_id, e.reason, e.detail) for e in events]

    print(f"\nFallbackEvent rows with reason='REJECTED_ZERO_SIZE' found in {AUDIT_DB_PATH}: {len(rows)}")
    for ts, instrument_id, reason, detail in rows:
        print(f"  {ts} | {instrument_id} | {reason} | {detail}")

    positions = engine.trader.generate_positions_report()
    print(f"\nPositions actually opened: {len(positions)} (expected 0 — the whole point is the signal was rejected before becoming an order)")

    if not rows:
        print("\nFAIL: no REJECTED_ZERO_SIZE row was persisted — the audit wiring did not fire, or the breakout/sizing setup didn't force the intended rejection.")
        return 1
    if len(positions) != 0:
        print("\nFAIL: a position was opened — the test setup didn't actually force a zero-size rejection (max_position_size_pct wasn't small enough, or the breakout didn't fire).")
        return 1

    print("\nPASS: a genuine breakout fired, position sizing correctly rejected it as zero, and the rejection was persisted to the audit DB with reason=REJECTED_ZERO_SIZE — the exact path GC would have hit in the sandbox test.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
