"""Run a backtest of ``DonchianTrendStrategy`` on Nautilus's own
``BacktestEngine`` — the trend-following counterpart to ``run_backtest.py``,
built for the smallest-step test in
``docs/trend_following_mcl_preregistration.md``.

Usage:
    python runners/run_trend_backtest.py --symbol MCL
    python runners/run_trend_backtest.py --symbol MCL --start-date 2021-08-01 --end-date 2023-08-31
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).parent.parent))

from loguru import logger
from nautilus_trader.backtest.engine import BacktestEngine, BacktestEngineConfig
from nautilus_trader.backtest.models import FillModel, LatencyModel
from nautilus_trader.model.currencies import USD
from nautilus_trader.model.data import BarType
from nautilus_trader.model.enums import AccountType, OmsType
from nautilus_trader.model.objects import Money

from nautilus_integration.trend_config import DonchianStrategyConfig
from nautilus_integration.trend_strategy import DonchianTrendStrategy
from runners.run_backtest import _find_catalog_instrument, _load_catalog_bars


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Backtest DonchianTrendStrategy")
    parser.add_argument("--symbol", default="MCL")
    parser.add_argument("--bar-spec", default="1-DAY-LAST")
    parser.add_argument("--catalog-path", default="./data/catalog")
    parser.add_argument("--start-date", default=None)
    parser.add_argument("--end-date", default=None)
    parser.add_argument("--initial-capital", type=float, default=100_000.0)
    parser.add_argument("--contract-multiplier", type=float, default=100.0)
    parser.add_argument("--pessimistic", action="store_true")
    parser.add_argument("--audit-db-path", default="./data/trend_backtest_audit.db")
    parser.add_argument("--circuit-breaker-state-path", default="./data/trend_backtest_circuit_breaker_state.json")
    parser.add_argument("--keep-circuit-breaker-state", action="store_true")
    parser.add_argument(
        "--disable-circuit-breaker", action="store_true",
        help="Skip the circuit breaker's should_halt() gate. It latches permanently once "
        "tripped (correct for live trading — halt for human review) but silently truncates "
        "a backtest after the first losing streak, since nothing calls .reset().",
    )
    parser.add_argument(
        "--positions-csv", default=None,
        help="Save the full per-trade positions report here (entry/exit timestamps + PnL) — "
        "needed to correctly slice an IS/OOS split post-hoc for a stateful, rolling-window "
        "signal like this one, where re-running with a truncated --start-date would give the "
        "indicator a cold start instead of genuine multi-year warmup.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()

    cb_state_path = Path(args.circuit_breaker_state_path)
    if not args.keep_circuit_breaker_state and cb_state_path.exists():
        cb_state_path.unlink()

    instrument = _find_catalog_instrument(args.catalog_path, args.symbol)
    if instrument is None:
        logger.error(f"No catalog instrument found for {args.symbol} at {args.catalog_path}")
        return 1

    bar_type = BarType.from_str(f"{instrument.id}-{args.bar_spec}-EXTERNAL")
    bars = sorted(
        _load_catalog_bars(args.catalog_path, bar_type, args.start_date, args.end_date),
        key=lambda b: b.ts_event,
    )
    if not bars:
        logger.error(
            f"No catalog data for {args.symbol} in range "
            f"[{args.start_date or 'earliest'}, {args.end_date or 'latest'}]"
        )
        return 1

    logger.info(f"Backtesting {instrument.id} / {bar_type} on {len(bars)} bars")

    fill_model = None
    latency_model = None
    if args.pessimistic:
        fill_model = FillModel(prob_fill_on_limit=0.5, prob_slippage=0.5, random_seed=7)
        latency_model = LatencyModel(
            base_latency_nanos=500_000_000,
            insert_latency_nanos=300_000_000,
            update_latency_nanos=300_000_000,
            cancel_latency_nanos=200_000_000,
        )

    engine = BacktestEngine(config=BacktestEngineConfig(trader_id="TREND-BACKTESTER-001"))
    engine.add_venue(
        venue=instrument.id.venue,
        oms_type=OmsType.NETTING,
        account_type=AccountType.MARGIN,
        base_currency=USD,
        starting_balances=[Money(args.initial_capital, USD)],
        fill_model=fill_model,
        latency_model=latency_model,
    )
    engine.add_instrument(instrument)
    engine.add_data(bars)

    strategy_config = DonchianStrategyConfig(
        instrument_id=instrument.id,
        bar_type=bar_type,
        contract_multiplier=args.contract_multiplier,
        circuit_breaker_enabled=not args.disable_circuit_breaker,
        audit_db_path=args.audit_db_path,
        circuit_breaker_state_path=args.circuit_breaker_state_path,
    )
    strategy = DonchianTrendStrategy(config=strategy_config)
    engine.add_strategy(strategy)

    engine.run()

    fills_report = engine.trader.generate_order_fills_report()
    positions_report = engine.trader.generate_positions_report()

    print("\n" + "=" * 70)
    print(f"TREND BACKTEST SUMMARY — symbol={args.symbol}, pessimistic={args.pessimistic}")
    print("=" * 70)
    print(f"Orders filled: {len(fills_report)}")
    print(f"Positions: {len(positions_report)}")

    if not positions_report.empty:
        total_pnl = positions_report["realized_pnl"].astype(str).str.replace(" USD", "").astype(float).sum()
        wins = (positions_report["realized_pnl"].astype(str).str.replace(" USD", "").astype(float) > 0).sum()
        print(f"Total realized PnL: {total_pnl:,.2f} USD")
        print(f"Win rate: {wins}/{len(positions_report)} ({wins / len(positions_report) * 100:.1f}%)")

    pnl_stats = engine.portfolio.analyzer.get_performance_stats_pnls(USD)
    returns_stats = engine.portfolio.analyzer.get_performance_stats_returns()
    print("\nPnL stats:", pnl_stats)
    print("Returns stats:", returns_stats)

    if args.positions_csv:
        Path(args.positions_csv).parent.mkdir(parents=True, exist_ok=True)
        positions_report.to_csv(args.positions_csv)
        logger.info(f"Positions report saved to {args.positions_csv}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
