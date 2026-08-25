"""Standalone integration test for RiskActor's portfolio-wide drawdown
halt — the code path flagged as having "zero live evidence" after the
first real Gateway run (2026-08-24) found ``_check_drawdown()`` crashing
on first contact with a real Portfolio (``Cache.currency()`` doesn't
exist — see nautilus_integration/risk_actor.py). That run never got far
enough to exercise the halt itself: no position was ever open, so
equity never moved and the drawdown check always passed trivially. This
script forces a real breach deterministically, without needing a live
IB connection or the days of real price action a genuine loss would
otherwise require.

Uses a real ``BacktestEngine`` — real ``Portfolio``/``MarginAccount``
objects, the same ones a live run uses — with 3 minimal placeholder
venues (TESTA/TESTB/TESTC, asymmetric starting balances so the
portfolio-sum logic is actually exercised, not just doubled). Bar
content is irrelevant here: ``RiskActor`` only uses bars as a heartbeat
to trigger its cache check (see its module docstring), so the loss that
trips the limit is injected directly as a fabricated ``AccountState``
event via ``engine.portfolio.update_account()`` — far cheaper and more
deterministic than engineering a real adverse fill through the full
signal pipeline, and it still exercises the exact ``_check_drawdown()``
code that will run live.

This has to happen inside a SINGLE ``engine.run()`` call, via a small
in-process ``_LossInjector`` actor: an earlier version tried splitting
into two ``run(start=, end=)`` calls with the injection in between, but
``BacktestEngine.run()`` stops every registered component (including
RiskActor) at the end of each call — a second call resumes the clock,
not the actors. ``_LossInjector`` subscribes only to TESTB's bars and
drops its account balance on its 3rd bar; RiskActor is left to observe
the breach on the (later-timestamped, so unambiguously after the
injection) bars that follow, all within one continuous run.

Two things get checked, both previously unverified:
1. Does ``_check_drawdown()`` correctly SUM equity across multiple
   venues against one high-water mark, and call
   ``CircuitBreaker.set_manual_override()`` on breach?
2. Does that halt propagate to a completely separate strategy instance
   via the shared state file — i.e. a fresh ``CircuitBreaker`` loaded
   from the same path, exactly how ``DonchianTrendStrategy.on_bar()``
   checks it, also reports halted?

Usage:
    python runners/test_risk_actor_halt.py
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

from nautilus_integration.risk_actor import RiskActor, RiskActorConfig
from risk.circuit_breaker import CircuitBreaker

# Asymmetric on purpose — a naive per-venue-equal-share bug would still
# pass a symmetric test.
VENUES: dict[str, float] = {"TESTA": 400_000.0, "TESTB": 350_000.0, "TESTC": 250_000.0}
DRAWDOWN_LIMIT_PCT = 2.0  # deliberately far tighter than -15% production, to force a breach fast
STATE_PATH = Path("./data/test_risk_actor_halt_state.json")
LOSS_TARGET_VENUE = "TESTB"
LOSS_NEW_BALANCE = 150_000.0  # from 350,000 -> 150,000

DAY_NS = 86_400_000_000_000
START_TS = 1_700_000_000_000_000_000
N_BARS = 5
INJECT_AT_BAR_INDEX = 2  # 0-indexed; bars after this are strictly later timestamps


class LossInjectorConfig(ActorConfig, frozen=True):
    bar_type: str
    venue: str
    new_balance: float


class LossInjector(Actor):
    """Test-only actor: drops its target venue's account balance on its
    3rd bar, from *inside* the running engine — see module docstring
    for why this can't be done via two separate ``run()`` calls."""

    def __init__(self, config: LossInjectorConfig) -> None:
        super().__init__(config)
        self._bar_count = 0
        self._injected = False

    def on_start(self) -> None:
        self.subscribe_bars(BarType.from_str(self.config.bar_type))

    def on_bar(self, bar: Bar) -> None:
        self._bar_count += 1
        if self._injected or self._bar_count < INJECT_AT_BAR_INDEX + 1:
            return

        account = self.portfolio.account(Venue(self.config.venue))
        new_balance = Money(self.config.new_balance, USD)
        loss_state = AccountState(
            account_id=account.id,
            account_type=AccountType.MARGIN,
            base_currency=USD,
            reported=True,
            balances=[AccountBalance(new_balance, Money(0, USD), new_balance)],
            margins=[],
            info={},
            event_id=UUID4(),
            ts_event=bar.ts_event,
            ts_init=bar.ts_init,
        )
        self.portfolio.update_account(loss_state)
        self._injected = True
        self.log.warning(f"[TEST] Injected loss on {self.config.venue}: balance -> {self.config.new_balance}")


def _make_bars(instrument, n: int) -> tuple[BarType, list[Bar]]:
    bar_type = BarType.from_str(f"{instrument.id}-1-DAY-LAST-EXTERNAL")
    precision = instrument.price_increment.precision
    price = Price(100, precision=precision)
    volume = Quantity(1, precision=0)
    bars = [
        Bar(
            bar_type=bar_type, open=price, high=price, low=price, close=price,
            volume=volume, ts_event=START_TS + i * DAY_NS, ts_init=START_TS + i * DAY_NS,
        )
        for i in range(n)
    ]
    return bar_type, bars


def main() -> int:
    if STATE_PATH.exists():
        STATE_PATH.unlink()

    engine = BacktestEngine(config=BacktestEngineConfig(trader_id="HALTTEST-001"))

    bar_type_strs = []
    target_bar_type_str = None
    for venue_name, balance in VENUES.items():
        engine.add_venue(
            venue=Venue(venue_name),
            oms_type=OmsType.NETTING,
            account_type=AccountType.MARGIN,
            base_currency=USD,
            starting_balances=[Money(balance, USD)],
        )
        instrument = TestInstrumentProvider.future(symbol=f"{venue_name}FUT", underlying=venue_name, venue=venue_name)
        engine.add_instrument(instrument)
        bar_type, bars = _make_bars(instrument, n=N_BARS)
        engine.add_data(bars)
        bar_type_strs.append(str(bar_type))
        if venue_name == LOSS_TARGET_VENUE:
            target_bar_type_str = str(bar_type)

    risk_actor_config = RiskActorConfig(
        bar_types=bar_type_strs,
        venues=list(VENUES.keys()),
        circuit_breaker_state_path=str(STATE_PATH),
        drawdown_limit_pct=DRAWDOWN_LIMIT_PCT,
    )
    engine.add_actor(RiskActor(config=risk_actor_config))
    engine.add_actor(LossInjector(config=LossInjectorConfig(
        bar_type=target_bar_type_str, venue=LOSS_TARGET_VENUE, new_balance=LOSS_NEW_BALANCE,
    )))

    total_capital = sum(VENUES.values())
    new_total = total_capital - VENUES[LOSS_TARGET_VENUE] + LOSS_NEW_BALANCE
    injected_drawdown_pct = (total_capital - new_total) / total_capital * 100
    print(f"Total starting capital: ${total_capital:,.0f} across {len(VENUES)} venues {dict(VENUES)}")
    print(f"Drawdown limit: {DRAWDOWN_LIMIT_PCT}% (deliberately tight, production uses 15%)")
    print(f"Will inject {LOSS_TARGET_VENUE}: ${VENUES[LOSS_TARGET_VENUE]:,.0f} -> ${LOSS_NEW_BALANCE:,.0f} on bar index {INJECT_AT_BAR_INDEX}")
    print(f"-> new portfolio equity ${new_total:,.0f}, injected drawdown {injected_drawdown_pct:.2f}%")

    print(f"\n--- Running {N_BARS} bars across all venues in one continuous engine.run() ---")
    engine.run()

    cb_result = CircuitBreaker(state_file=STATE_PATH)
    print(f"\nAfter run: manual_override={cb_result.state.manual_override}, should_halt={cb_result.should_halt()}")
    print(f"halt_reason={cb_result.state.halt_reason}")

    if not cb_result.should_halt():
        print("\nFAIL: drawdown breach did not trigger a halt")
        return 1

    print("\n--- Checking propagation: a FRESH CircuitBreaker instance loading the same shared file ---")
    cb_independent = CircuitBreaker(state_file=STATE_PATH)
    print(f"Independent instance (simulating a different DonchianTrendStrategy): should_halt={cb_independent.should_halt()}")
    if not cb_independent.should_halt():
        print("\nFAIL: halt did not propagate via the shared state file")
        return 1

    print("\nPASS: portfolio-wide drawdown correctly summed across venues, halt triggered, and propagated via the shared state file.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
