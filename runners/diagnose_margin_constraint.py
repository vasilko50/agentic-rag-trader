"""Margin-constraint diagnostic for the 26-market walk-forward backtest
(docs/trend_following_25market_preregistration.md).

Why this exists: the -51.85% peak-to-trough drawdown figure ($2.74M ->
$1.32M, 2022-07 to 2024-11) that calibrated RiskActor's -15% hard limit
comes from a real, mark-to-market equity curve — but it assumes
positions were allowed to ride out the full drawdown untouched. Checked
directly: every catalog instrument used in this backtest has
``margin_init=0``/``margin_maint=0`` (see runners/backfill_futures_
continuous.py's instrument construction), and ``BacktestEngine.add_venue()``
— the low-level API this project's runners use, not the declarative
``BacktestNode``/``BacktestVenueConfig`` path — has no
``liquidation_enabled`` equivalent at all. So nothing in the existing
backtest infrastructure would ever have forced an early liquidation on
a real margin call. A real IB account could have been forced out
earlier, at a worse price, than what the backtest's equity curve shows.

Building full liquidation simulation (switching to the declarative
BacktestNode API, or hand-rolling a margin-call actor) is a real
engineering task on its own — this script answers the narrower, cheaper
question first: was margin ever actually CLOSE to binding during the
historical run, or is the concern hypothetical? Reconstructs, from the
saved positions CSV (data/trend_26market_full55fixed_positions.csv or
regenerated fresh) plus a real re-run's account equity time series, the
implied margin usage on every day a position was open — using a
SPAN-like proxy rate (not real, time-varying CME SPAN figures, which
aren't available for reconstruction here), documented as an
approximation, not a certified figure. If implied usage never comes
close to breaching, the -51.85% figure is corroborated as realistic. If
it does come close or breach, that's the concrete case for building
real liquidation simulation before this figure is trusted for sizing
decisions.

Usage:
    python runners/diagnose_margin_constraint.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pandas as pd
from loguru import logger
from nautilus_trader.backtest.engine import BacktestEngine, BacktestEngineConfig
from nautilus_trader.backtest.models import PerContractFeeModel
from nautilus_trader.model.currencies import USD
from nautilus_trader.model.data import BarType
from nautilus_trader.model.enums import AccountType, OmsType
from nautilus_trader.model.identifiers import Venue
from nautilus_trader.model.objects import Money

from nautilus_integration.trend_config import DonchianStrategyConfig
from nautilus_integration.trend_strategy import DonchianTrendStrategy
from runners.backfill_futures_continuous import FUTURES_SPECS
from runners.run_backtest import _find_catalog_instrument, _load_catalog_bars
from runners.run_25market_walkforward import SYMBOLS, ENTRY_PERIOD, EXIT_PERIOD, WINDOWS

CATALOG_PATH = "./data/catalog"
INITIAL_CAPITAL = 1_000_000.0
# Documented approximation, not real CME SPAN margin (which is
# time-varying and product-specific, and isn't available for a 14.5-year
# reconstruction here). Checked across 8%/12%/15% of notional — a
# representative-to-stressed range across the CME futures in this
# portfolio — to see whether the conclusion is sensitive to the exact
# rate, not just whether one specific guess happens to pass.
AUDIT_DB_DIR = "./data/margin_diag_audit"
CIRCUIT_BREAKER_DIR = "./data/margin_diag_cb"


def main() -> int:
    Path(AUDIT_DB_DIR).mkdir(parents=True, exist_ok=True)
    Path(CIRCUIT_BREAKER_DIR).mkdir(parents=True, exist_ok=True)

    fee_model = PerContractFeeModel(commission=Money(4.0, USD))

    engine = BacktestEngine(config=BacktestEngineConfig(trader_id="MARGIN-DIAG-001"))
    engine.add_venue(
        venue=Venue("GLBX"),
        oms_type=OmsType.NETTING,
        account_type=AccountType.MARGIN,
        base_currency=USD,
        starting_balances=[Money(INITIAL_CAPITAL, USD)],
        fee_model=fee_model,
    )

    start_date, end_date = WINDOWS[0][0], WINDOWS[-1][1]
    loaded = []
    for symbol_root in SYMBOLS:
        instrument = _find_catalog_instrument(CATALOG_PATH, symbol_root)
        if instrument is None:
            logger.warning(f"[{symbol_root}] Not found in catalog — skipping")
            continue
        bar_type = BarType.from_str(f"{instrument.id}-1-DAY-LAST-EXTERNAL")
        bars = sorted(_load_catalog_bars(CATALOG_PATH, bar_type, start_date, end_date), key=lambda b: b.ts_event)
        if not bars:
            continue
        engine.add_instrument(instrument)
        engine.add_data(bars)

        spec = FUTURES_SPECS.get(symbol_root)
        contract_multiplier = spec.multiplier if spec else 100.0
        strategy_config = DonchianStrategyConfig(
            instrument_id=instrument.id,
            bar_type=bar_type,
            contract_multiplier=contract_multiplier,
            circuit_breaker_enabled=False,
            entry_period=ENTRY_PERIOD,
            exit_period=EXIT_PERIOD,
            order_id_tag=symbol_root,
            audit_db_path=f"{AUDIT_DB_DIR}/{symbol_root}.db",
            circuit_breaker_state_path=f"{CIRCUIT_BREAKER_DIR}/{symbol_root}.json",
        )
        engine.add_strategy(DonchianTrendStrategy(config=strategy_config))
        loaded.append(symbol_root)

    logger.info(f"Loaded {len(loaded)} markets: {loaded}")
    logger.info("Running full 2010-06-07 to 2024-12-30 backtest (this takes a while)...")
    engine.run()

    positions = engine.trader.generate_positions_report()
    account_report = engine.trader.generate_account_report(Venue("GLBX"))

    positions = positions[positions["ts_closed"].notna()].copy()
    positions["ts_opened_dt"] = pd.to_datetime(positions["ts_opened"]).dt.tz_localize(None)
    positions["ts_closed_dt"] = pd.to_datetime(positions["ts_closed"]).dt.tz_localize(None)
    positions["multiplier"] = positions["instrument_id"].astype(str).str.split(".").str[0].map(
        lambda s: FUTURES_SPECS[s].multiplier if s in FUTURES_SPECS else 100.0
    )
    positions["avg_px_open"] = positions["avg_px_open"].astype(float)
    positions["peak_qty"] = positions["peak_qty"].astype(float)
    positions["notional"] = (positions["avg_px_open"] * positions["peak_qty"] * positions["multiplier"]).abs()

    account_report = account_report.copy()
    idx = pd.to_datetime(account_report.index)
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    account_report.index = idx
    account_report["total"] = account_report["total"].astype(str).str.replace(" USD", "").astype(float)
    equity_by_day = account_report["total"].groupby(account_report.index.normalize()).last().sort_index()

    print("\n" + "=" * 70)
    print("MARGIN CONSTRAINT DIAGNOSTIC (with gross/cluster notional caps applied)")
    print("=" * 70)
    print(f"Equity series: {len(equity_by_day)} days, {equity_by_day.index.min().date()} to {equity_by_day.index.max().date()}")
    print(f"Closed positions used for open-notional reconstruction: {len(positions)}")

    starting_capital = float(equity_by_day.iloc[0])
    ending_equity = float(equity_by_day.iloc[-1])
    total_return_pct = (ending_equity - starting_capital) / starting_capital * 100

    running_peak = equity_by_day.cummax()
    drawdown_series = (equity_by_day - running_peak) / running_peak * 100
    trough_idx = drawdown_series.idxmin()
    max_drawdown_pct = drawdown_series.min()
    peak_idx = equity_by_day.loc[:trough_idx].idxmax()

    print("\n--- Corrected equity curve (with the notional cap active) ---")
    print(f"Starting capital: ${starting_capital:,.0f} -> Ending equity: ${ending_equity:,.0f} ({total_return_pct:+.1f}%)")
    print(f"Peak-to-trough drawdown: {max_drawdown_pct:.2f}%, from ${equity_by_day[peak_idx]:,.0f} on {peak_idx.date()} to ${equity_by_day[trough_idx]:,.0f} on {trough_idx.date()}")
    print("(Baseline, uncapped run: -51.85%, $2,740,777 on 2022-07-05 -> $1,319,650 on 2024-11-06, ending ~$1,377,906)")

    print("\n--- Implied margin usage vs equity, across a range of proxy rates ---")
    for margin_rate in (0.08, 0.12, 0.15):
        worst_ratio = 0.0
        worst_day = None
        worst_detail = None
        for day, equity in equity_by_day.items():
            open_mask = (positions["ts_opened_dt"] <= day) & (positions["ts_closed_dt"] > day)
            open_notional = positions.loc[open_mask, "notional"].sum()
            implied_margin = open_notional * margin_rate
            ratio = implied_margin / equity if equity > 0 else float("inf")
            if ratio > worst_ratio:
                worst_ratio = ratio
                worst_day = day
                worst_detail = (equity, open_notional, implied_margin, int(open_mask.sum()))

        print(f"\n  Rate {margin_rate:.0%}:")
        if worst_day is not None:
            equity, open_notional, implied_margin, n_open = worst_detail
            print(f"    Worst point: {worst_day.date()}, equity ${equity:,.0f}, open notional ${open_notional:,.0f} ({n_open} positions), implied margin ${implied_margin:,.0f} = {worst_ratio:.1%} of equity")
            if worst_ratio >= 1.0:
                print("    *** BREACH ***")
            elif worst_ratio >= 0.5:
                print("    Within range of a plausible constraint (>=50%)")
            else:
                print("    Safe margin of headroom (<50%)")
        else:
            print("    No open positions found on any equity-series day.")

    return 0


if __name__ == "__main__":
    sys.exit(main())
