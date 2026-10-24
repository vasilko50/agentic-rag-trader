"""Portfolio-level backtest of ``DonchianTrendStrategy`` across several
futures markets sharing one account — the widened test from
``docs/trend_following_portfolio_preregistration.md``.

Why portfolio-level, not one-market-at-a-time: trend following is
inherently a portfolio strategy (the edge, if any, shows up as a
handful of big winners spread across markets and years — see the
MCL-only run, which found none of that because a single market over
3.4 years is ~1 statistical observation). One ``DonchianTrendStrategy``
instance per instrument is added to the same ``BacktestEngine``/venue/
account, so the combined equity curve — not any one market's — is what
gets evaluated.

Known limitation, accepted for this go/no-go test rather than fixed:
each strategy instance's ``RiskEngine``/``CircuitBreaker`` only sees its
own instrument's positions, not the whole portfolio's — so
MAX_OPEN_POSITIONS etc. are enforced per-market, not portfolio-wide.
Real portfolio-level risk governance is a separate piece of work; this
script is about getting a real read on the signal first.

Usage:
    python runners/run_trend_portfolio_backtest.py
    python runners/run_trend_portfolio_backtest.py --symbols CL NG GC --start-date 2010-06-07 --end-date 2020-12-31
"""

from __future__ import annotations

import argparse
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

DEFAULT_SYMBOLS = ["CL", "NG", "GC", "HG", "6E", "6J", "ZC", "ZN"]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Portfolio backtest of DonchianTrendStrategy across futures markets")
    parser.add_argument("--symbols", nargs="+", default=DEFAULT_SYMBOLS)
    parser.add_argument("--catalog-path", default="./data/catalog")
    parser.add_argument("--start-date", default=None)
    parser.add_argument("--end-date", default=None)
    parser.add_argument("--initial-capital", type=float, default=1_000_000.0)
    parser.add_argument("--audit-db-dir", default="./data/trend_portfolio_audit")
    parser.add_argument("--circuit-breaker-dir", default="./data/trend_portfolio_cb")
    parser.add_argument("--run-tag", default="run", help="Distinguishes audit-db/circuit-breaker files across IS/OOS calls")
    parser.add_argument("--positions-csv", default=None)
    parser.add_argument("--fills-csv", default=None, help="Save the order fills report (one row per fill)")
    parser.add_argument(
        "--event-gate", choices=["off", "shadow", "enforce"], default="off",
        help="Event-risk gate mode (risk/event_calendar.py); off keeps the pre-registered behaviour.",
    )
    parser.add_argument(
        "--disable-circuit-breaker", action="store_true",
        help="Skip the circuit breaker's should_halt() gate — see run_trend_backtest.py's flag of the same name.",
    )
    parser.add_argument("--entry-period", type=int, default=20, help="Donchian entry-breakout lookback (bars)")
    parser.add_argument("--exit-period", type=int, default=10, help="Donchian exit-breakout lookback (bars)")
    parser.add_argument(
        "--pessimistic", action="store_true",
        help="Realistic-cost mode: $4/contract/side commission (PerContractFeeModel). "
        "Slippage is handled separately, at the signal level (see "
        "signals/trend_following.py), not here — a FillModel-based attempt "
        "(OneTickSlippageFillModel) was found to behave unrealistically on daily bars.",
    )
    parser.add_argument(
        "--gross-leverage-cap", type=float, default=4.0,
        help="Portfolio-wide gross notional cap, as a multiple of equity — see risk/notional_limits.py. "
        "Default derived from runners/diagnose_margin_constraint.py's worst historical point (~6.4x observed).",
    )
    parser.add_argument(
        "--cluster-leverage-cap", type=float, default=2.0,
        help="Per-cluster notional cap, as a multiple of equity — see risk/notional_limits.py.",
    )
    parser.add_argument(
        "--margin-utilization-cap", type=float, default=0.5,
        help="Real margin_used/equity gate — inert in backtests (margin_init=0 on every "
        "catalog instrument), a live-only last line of defense. See "
        "nautilus_integration/trend_config.py.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()

    Path(args.audit_db_dir).mkdir(parents=True, exist_ok=True)
    Path(args.circuit_breaker_dir).mkdir(parents=True, exist_ok=True)

    fee_model = None
    if args.pessimistic:
        fee_model = PerContractFeeModel(commission=Money(4.0, USD))
        logger.info(
            "Pessimistic mode: $4/contract/side commission. Slippage is NOT modeled "
            "via FillModel here — OneTickSlippageFillModel was tried and found "
            "unreliable on daily bars (every logged fill came out *better* than its "
            "signal price, the opposite of realistic slippage). The adverse-price "
            "adjustment now lives in signals/trend_following.py's entry_price "
            "calculation itself (1 tick against the position, deterministic, "
            "auditable), combined with MARKET_IF_TOUCHED entries so the backtest "
            "isn't assuming a favorable limit fill on a breakout."
        )

    engine = BacktestEngine(config=BacktestEngineConfig(trader_id="TREND-PORTFOLIO-001"))
    engine.add_venue(
        venue=Venue("GLBX"),
        oms_type=OmsType.NETTING,
        account_type=AccountType.MARGIN,
        base_currency=USD,
        starting_balances=[Money(args.initial_capital, USD)],
        fee_model=fee_model,
    )

    loaded = []
    for symbol_root in args.symbols:
        instrument = _find_catalog_instrument(args.catalog_path, symbol_root)
        if instrument is None:
            logger.warning(f"[{symbol_root}] Not found in catalog — skipping")
            continue

        bar_type = BarType.from_str(f"{instrument.id}-1-DAY-LAST-EXTERNAL")
        bars = sorted(
            _load_catalog_bars(args.catalog_path, bar_type, args.start_date, args.end_date),
            key=lambda b: b.ts_event,
        )
        if not bars:
            logger.warning(f"[{symbol_root}] No bars in requested range — skipping")
            continue

        engine.add_instrument(instrument)
        engine.add_data(bars)

        spec = FUTURES_SPECS.get(symbol_root)
        contract_multiplier = spec.multiplier if spec else 100.0

        strategy_config = DonchianStrategyConfig(
            instrument_id=instrument.id,
            bar_type=bar_type,
            contract_multiplier=contract_multiplier,
            circuit_breaker_enabled=not args.disable_circuit_breaker,
            entry_period=args.entry_period,
            exit_period=args.exit_period,
            order_id_tag=symbol_root,
            audit_db_path=f"{args.audit_db_dir}/{args.run_tag}_{symbol_root}.db",
            circuit_breaker_state_path=f"{args.circuit_breaker_dir}/{args.run_tag}_{symbol_root}.json",
            gross_leverage_cap=args.gross_leverage_cap,
            cluster_leverage_cap=args.cluster_leverage_cap,
            margin_utilization_cap=args.margin_utilization_cap,
            event_gate_mode=args.event_gate,
        )
        strategy = DonchianTrendStrategy(config=strategy_config)
        engine.add_strategy(strategy)
        loaded.append((symbol_root, len(bars), bars[0].ts_event, bars[-1].ts_event))

    if not loaded:
        logger.error("No instruments loaded — nothing to backtest")
        return 1

    logger.info(f"Loaded {len(loaded)} markets: {[s for s, *_ in loaded]}")
    for symbol_root, n_bars, first_ts, last_ts in loaded:
        first_d = pd.Timestamp(first_ts, unit="ns").date()
        last_d = pd.Timestamp(last_ts, unit="ns").date()
        logger.info(f"  {symbol_root}: {n_bars} bars, {first_d} to {last_d}")

    engine.run()

    fills_report = engine.trader.generate_order_fills_report()
    positions_report = engine.trader.generate_positions_report()

    print("\n" + "=" * 70)
    print(f"PORTFOLIO TREND BACKTEST SUMMARY — {len(loaded)} markets, {args.start_date or 'earliest'} to {args.end_date or 'latest'}")
    print("=" * 70)
    print(f"Orders filled: {len(fills_report)}")
    print(f"Positions: {len(positions_report)}")

    if not positions_report.empty:
        pnl = positions_report["realized_pnl"].astype(str).str.replace(" USD", "").astype(float)
        total_pnl = pnl.sum()
        wins = (pnl > 0).sum()
        print(f"Total realized PnL: {total_pnl:,.2f} USD")
        print(f"Win rate: {wins}/{len(positions_report)} ({wins / len(positions_report) * 100:.1f}%)")

        print("\nPer-market PnL breakdown:")
        by_symbol = positions_report.copy()
        by_symbol["pnl"] = pnl
        by_symbol["symbol"] = by_symbol["instrument_id"].astype(str).str.split(".").str[0]
        breakdown = by_symbol.groupby("symbol")["pnl"].agg(["sum", "count"])
        for symbol_root, row in breakdown.iterrows():
            print(f"  {symbol_root}: {row['sum']:,.2f} USD over {int(row['count'])} trades")

        print("\nPer-year PnL breakdown:")
        by_symbol["year"] = pd.to_datetime(by_symbol["ts_closed"]).dt.year
        by_year = by_symbol.groupby("year")["pnl"].agg(["sum", "count"])
        for year, row in by_year.iterrows():
            print(f"  {year}: {row['sum']:,.2f} USD over {int(row['count'])} trades")

    pnl_stats = engine.portfolio.analyzer.get_performance_stats_pnls(USD)
    returns_stats = engine.portfolio.analyzer.get_performance_stats_returns()
    print("\nPnL stats:", pnl_stats)
    print("Returns stats:", returns_stats)

    if args.positions_csv:
        Path(args.positions_csv).parent.mkdir(parents=True, exist_ok=True)
        positions_report.to_csv(args.positions_csv)
        logger.info(f"Positions report saved to {args.positions_csv}")
    if args.fills_csv:
        Path(args.fills_csv).parent.mkdir(parents=True, exist_ok=True)
        fills_report.to_csv(args.fills_csv)
        logger.info(f"Fills report saved to {args.fills_csv}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
