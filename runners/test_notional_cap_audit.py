"""Standalone integration test proving the new portfolio notional/
cluster cap (risk/notional_limits.py, wired into
nautilus_integration/trend_strategy.py) actually rejects a real order
attempt and persists the rejection to the audit DB — the same
"prove the DB write happens from inside a running Strategy" standard
already applied to REJECTED_ZERO_SIZE (test_rejected_zero_size_audit.py)
and the portfolio drawdown halt (test_risk_actor_halt.py).

Two instruments, same cluster (ZN and ZB are both "Rates" — see
risk/notional_limits.py's CLUSTERS; the Nautilus instrument symbol
itself must be the bare root "ZN"/"ZB", matching how real catalog/IB
instruments are keyed — an earlier attempt using "ZNFUT"/"ZBFUT" test
symbols silently defeated the cluster lookup, see the sizing note
below), sharing one account:
- ZN breaks out on day 2, fills on day 3 (~4.7% of equity — ATR-based
  risk sizing turned out to be the binding constraint, not
  max_position_size_pct, see below).
- ZB stays flat through day 3, then breaks out on day 4, while ZN's
  position is still open. With cluster_leverage_cap=0.07 (7% of
  equity), ZN alone (~4.7%) fits; ZN + ZB (~9.4%) does not — ZB's entry
  should be rejected with REJECTED_CLUSTER_CAP and persisted to the
  audit DB, exactly like REJECTED_ZERO_SIZE.

Usage:
    python runners/test_notional_cap_audit.py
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

VENUE = "TESTCLUSTER"
AUDIT_DB_PATH = "./data/test_notional_cap_audit.db"
CB_STATE_PATH = "./data/test_notional_cap_cb.json"
DAY_NS = 86_400_000_000_000
# TestInstrumentProvider.future()'s default contract window is
# 2021-03-19 to 2021-12-17 — bars must fall inside that or the matching
# engine refuses fills ("reached expiration"), found by this script's
# first run using the same START_TS as the other test scripts (which
# never needed a real fill, so the expiry never mattered there).
START_TS = 1_622_505_600_000_000_000  # 2021-06-01T00:00:00Z

# max_position_size_pct turned out NOT to be the binding constraint —
# the default risk_pct=1.0%/atr_stop_multiplier=2.0 ATR-based sizing
# was tighter, giving a real ~4% of equity per position (4 contracts @
# ~$100.11, x100 multiplier, on $1M equity), found empirically from
# this script's earlier runs rather than predicted — hand-computing the
# ATR-based size ahead of time is fragile, so the cap below is set from
# the OBSERVED single-position notional, not a theoretical one.
SINGLE_POSITION_SIZE_PCT = 40.0  # left generous on purpose so it isn't the actual constraint
CLUSTER_CAP = 0.07  # ~7% of equity: fits one ~4% position, not two (~8%).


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

    engine = BacktestEngine(config=BacktestEngineConfig(trader_id="CLUSTERCAPTEST-001"))
    engine.add_venue(
        venue=Venue(VENUE),
        oms_type=OmsType.NETTING,
        account_type=AccountType.MARGIN,
        base_currency=USD,
        starting_balances=[Money(1_000_000, USD)],
    )

    common_kwargs = dict(
        circuit_breaker_enabled=False,
        circuit_breaker_state_path=CB_STATE_PATH,
        audit_db_path=AUDIT_DB_PATH,
        max_position_size_pct=SINGLE_POSITION_SIZE_PCT,
        gross_leverage_cap=100.0,  # not the constraint under test
        cluster_leverage_cap=CLUSTER_CAP,
        # exit_period=1 (not e.g. 10): DonchianChannel needs `period`
        # bars before initialized=True, and on_bar's `ready` gate
        # requires BOTH channels initialized — a longer exit_period
        # than the 3 bars this test feeds would leave ready=False the
        # whole run and no signal would ever be evaluated at all
        # (found by this script's first run: 0 positions AND 0
        # audit rows, not even a rejection).
        exit_period=1,
        atr_period=1,
    )

    # ZN: breaks out on bar 1 (signal fires, MARKET_IF_TOUCHED order
    # created) and FILLS on bar 2 (its high clears the trigger) — a
    # signal firing is not the same as a position opening: a MIT order
    # created at one bar's close can only fill on a LATER bar touching
    # the trigger, never the same bar that generated it. ZB's breakout
    # must come strictly after ZN's fill, not just its signal, for the
    # cluster check to see ZN as an open position (found by this
    # script's first attempt: both signals fired and both orders were
    # accepted, but neither had filled yet, so the cluster check never
    # saw any open exposure to reject against).
    zn_instrument = TestInstrumentProvider.future(symbol="ZN", underlying="ZN", venue=VENUE)
    engine.add_instrument(zn_instrument)
    zn_bar_type = BarType.from_str(f"{zn_instrument.id}-1-DAY-LAST-EXTERNAL")
    zn_precision = zn_instrument.price_increment.precision
    zn_bars = [
        _make_bar(zn_bar_type, zn_precision, 99.9, 100.1, 99.8, 100.0, START_TS),                  # day1: warmup
        _make_bar(zn_bar_type, zn_precision, 100.0, 110.5, 99.9, 110.0, START_TS + DAY_NS),         # day2: breakout signal
        # day3's LOW must dip back to/through the ~100.11 trigger for
        # the MIT order to actually fill — a bar that gaps straight
        # through and stays there (e.g. low=109.8, never revisiting the
        # trigger level) does not register as "touched" (found by this
        # script's third attempt: OrderAccepted but never OrderFilled,
        # even with high=110.4 far above the trigger). High still stays
        # BELOW day2's 110.5 so this doesn't also read as a second,
        # unwanted breakout (found in the second attempt).
        # low=100.0 straddles the ~100.11 trigger without dropping below
        # day2's low (99.9) — going below that would also read as a
        # SHORT breakout against day2's channel if the LONG fill hasn't
        # been reflected in current_position_qty yet by the time this
        # bar's signal check runs.
        _make_bar(zn_bar_type, zn_precision, 105.0, 110.4, 100.0, 110.1, START_TS + 2 * DAY_NS),    # day3: MIT order fills, no new breakout
        _make_bar(zn_bar_type, zn_precision, 110.0, 110.3, 109.9, 110.0, START_TS + 3 * DAY_NS),    # day4: holding, no new signal
    ]
    engine.add_data(zn_bars)
    engine.add_strategy(DonchianTrendStrategy(config=DonchianStrategyConfig(
        # contract_multiplier=1.0, not the earlier 100.0: this must
        # match the REAL traded instrument's own .multiplier (which
        # TestInstrumentProvider.future() sets to 1 by default) — in
        # production these already match (both come from the same
        # FUTURES_SPECS[symbol].multiplier), but a mismatched value
        # here made _check_notional_caps under-count ZN's EXISTING
        # notional (computed from the real position.multiplier=1) while
        # over-counting ZB's NEW notional (computed from this config's
        # contract_multiplier=100), silently defeating the cap in this
        # test (found by this script's fourth attempt: ZB submitted
        # despite what looked like enough combined notional to reject).
        instrument_id=zn_instrument.id, bar_type=zn_bar_type, contract_multiplier=1.0,
        entry_period=1, order_id_tag="ZN", **common_kwargs,
    )))

    # ZB: stays flat through days 1-3, breaks out on day 4 — strictly
    # after ZN's day-3 fill, so ZN shows up as an open position when
    # ZB's cluster check runs.
    zb_instrument = TestInstrumentProvider.future(symbol="ZB", underlying="ZB", venue=VENUE)
    engine.add_instrument(zb_instrument)
    zb_bar_type = BarType.from_str(f"{zb_instrument.id}-1-DAY-LAST-EXTERNAL")
    zb_precision = zb_instrument.price_increment.precision
    zb_bars = [
        _make_bar(zb_bar_type, zb_precision, 99.9, 100.1, 99.8, 100.0, START_TS),                # day1: warmup
        _make_bar(zb_bar_type, zb_precision, 100.0, 100.05, 99.9, 100.0, START_TS + DAY_NS),      # day2: no breakout
        _make_bar(zb_bar_type, zb_precision, 100.0, 100.05, 99.9, 100.0, START_TS + 2 * DAY_NS),  # day3: no breakout
        _make_bar(zb_bar_type, zb_precision, 100.0, 110.5, 99.9, 110.0, START_TS + 3 * DAY_NS),   # day4: breakout, ZN already open
    ]
    engine.add_data(zb_bars)
    engine.add_strategy(DonchianTrendStrategy(config=DonchianStrategyConfig(
        instrument_id=zb_instrument.id, bar_type=zb_bar_type, contract_multiplier=1.0,
        entry_period=1, order_id_tag="ZB", **common_kwargs,
    )))

    print(f"max_position_size_pct={SINGLE_POSITION_SIZE_PCT}, cluster_leverage_cap={CLUSTER_CAP} (both ZN/ZB are 'Rates')")
    print("Running: ZN breaks out day 2 and fills day 3, ZB breaks out day 4 while ZN is open...")
    engine.run()

    positions = engine.trader.generate_positions_report()
    print(f"\nPositions actually opened: {len(positions)}")
    if not positions.empty:
        print(positions[["instrument_id", "avg_px_open", "peak_qty"]].to_string(index=False))

    db_manager = DatabaseManager(db_path=AUDIT_DB_PATH)
    with db_manager.get_session() as session:
        events = session.query(FallbackEvent).filter(
            FallbackEvent.reason.in_(["REJECTED_CLUSTER_CAP", "REJECTED_NOTIONAL_CAP"])
        ).all()
        rows = [(e.timestamp, e.instrument_id, e.reason, e.detail) for e in events]

    print(f"\nFallbackEvent rows with a cap-rejection reason: {len(rows)}")
    for ts, instrument_id, reason, detail in rows:
        print(f"  {ts} | {instrument_id} | {reason} | {detail}")

    opened_ids = "".join(positions["instrument_id"].astype(str)) if not positions.empty else ""
    zn_opened = str(zn_instrument.id) in opened_ids
    zb_opened = str(zb_instrument.id) in opened_ids

    if not zn_opened:
        print("\nFAIL: ZN never opened — test setup didn't force the expected first breakout.")
        return 1
    if zb_opened:
        print("\nFAIL: ZB opened despite the cluster cap — the check did not block it.")
        return 1
    if not any(reason == "REJECTED_CLUSTER_CAP" for _, _, reason, _ in rows):
        print("\nFAIL: no REJECTED_CLUSTER_CAP row was persisted — ZB's entry was silently skipped instead of audit-logged.")
        return 1

    print("\nPASS: ZN opened within the cluster cap, ZB's later same-cluster breakout was correctly rejected as REJECTED_CLUSTER_CAP and persisted to the audit DB.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
