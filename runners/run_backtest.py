"""Run a backtest of ``AgenticStrategy`` on Nautilus's own ``BacktestEngine``
(migration plan Phase 3).

Data source: reads bars from the local ``ParquetDataCatalog`` (see
``runners/backfill_catalog.py``) if it has data for the requested
instrument/bar-type/date-range. If the catalog is empty (you haven't run
a backfill yet), falls back to a synthetic mean-reverting random walk —
useful for proving the pipeline runs end-to-end, but **not** a validated
backtest. The report says clearly which one you got.

Per the plan's Phase 3 exit criteria, run this three ways and compare:

    python runners/run_backtest.py --agent-mode off
    python runners/run_backtest.py --agent-mode fallback_only
    python runners/run_backtest.py --agent-mode full

And once with pessimistic fill/latency assumptions:

    python runners/run_backtest.py --agent-mode off --pessimistic
"""

from __future__ import annotations

import argparse
import random
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).parent.parent))

import pandas as pd
from loguru import logger
from nautilus_trader.backtest.engine import BacktestEngine, BacktestEngineConfig
from nautilus_trader.backtest.models import FillModel, LatencyModel
from nautilus_trader.model.currencies import USD
from nautilus_trader.model.data import Bar, BarType
from nautilus_trader.model.enums import AccountType, OmsType
from nautilus_trader.model.instruments import Instrument
from nautilus_trader.model.objects import Money, Price, Quantity
from nautilus_trader.persistence.catalog import ParquetDataCatalog
from nautilus_trader.test_kit.providers import TestInstrumentProvider

from nautilus_integration.config import AgentMode, AgenticStrategyConfig
from nautilus_integration.strategy import AgenticStrategy
from orchestrator.config import Config


def _find_catalog_instrument(catalog_path: str, symbol: str) -> Optional[Instrument]:
    """Look up the real instrument definition for `symbol` in the catalog.

    We don't know the venue upfront — Databento resolves e.g. SPY to
    SPY.XCHI, IB resolves it to SPY.ARCA — so this searches by raw
    symbol across whatever's actually in the catalog instead of
    guessing a venue and building a synthetic instrument that wouldn't
    match the real one (wrong venue -> wrong bar_type -> "no data found").
    """
    catalog = ParquetDataCatalog(catalog_path)
    try:
        instruments = catalog.instruments()
    except Exception as e:
        logger.warning(f"Could not read instruments from catalog at {catalog_path}: {e}")
        return None

    for instrument in instruments:
        if instrument.id.symbol.value == symbol:
            return instrument
    return None


HIGH_PRECISION_SCALE = 10**16


def _read_bars_direct(
    catalog_path: str,
    bar_type: BarType,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> list[Bar]:
    """Read a bar parquet without Nautilus's Rust reader.

    The catalog on disk was written by a high-precision (128-bit) build:
    price/size columns are ``fixed_size_binary[16]``. The installed
    standard-precision 1.231.0 reader expects 8 bytes and *panics*
    (``PrecisionMismatch``) — a Rust abort, so it can't even be caught.
    Decoding the little-endian i128 raw values ourselves keeps the whole
    backtest suite runnable against the existing catalog.
    """
    import pyarrow.parquet as pq

    bar_dir = Path(catalog_path) / "data" / "bar" / str(bar_type)
    files = sorted(bar_dir.glob("*.parquet"))
    if not files:
        return []

    start_ns = int(pd.Timestamp(start_date, tz="UTC").value) if start_date else None
    end_ns = int(pd.Timestamp(end_date, tz="UTC").value) if end_date else None

    bars: list[Bar] = []
    for file in files:
        table = pq.read_table(file)
        meta = table.schema.metadata or {}
        price_precision = int(meta.get(b"price_precision", b"2"))
        size_precision = int(meta.get(b"size_precision", b"0"))
        cols = {c: table.column(c).to_pylist() for c in
                ("open", "high", "low", "close", "volume", "ts_event", "ts_init")}
        for i in range(table.num_rows):
            ts_event = cols["ts_event"][i]
            if (start_ns is not None and ts_event < start_ns) or (
                end_ns is not None and ts_event > end_ns
            ):
                continue
            raw = [
                int.from_bytes(cols[c][i], "little", signed=True) / HIGH_PRECISION_SCALE
                for c in ("open", "high", "low", "close", "volume")
            ]
            bars.append(
                Bar(
                    bar_type=bar_type,
                    open=Price(raw[0], price_precision),
                    high=Price(raw[1], price_precision),
                    low=Price(raw[2], price_precision),
                    close=Price(raw[3], price_precision),
                    volume=Quantity(raw[4], size_precision),
                    ts_event=ts_event,
                    ts_init=cols["ts_init"][i],
                )
            )
    bars.sort(key=lambda b: b.ts_event)
    return bars


def _load_catalog_bars(
    catalog_path: str,
    bar_type: BarType,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> list[Bar]:
    try:
        return _read_bars_direct(catalog_path, bar_type, start_date, end_date)
    except Exception as e:
        logger.warning(f"Direct parquet read failed for {bar_type}: {e}")
    catalog = ParquetDataCatalog(catalog_path)
    try:
        bars = catalog.bars(bar_types=[str(bar_type)], start=start_date, end=end_date)
    except Exception as e:
        logger.warning(f"Could not read catalog at {catalog_path}: {e}")
        return []
    return bars


def _generate_synthetic_bars(
    instrument_id_str: str, bar_type: BarType, days: int, price_precision: int
) -> list[Bar]:
    """Mean-reverting random walk with enough noise to actually trip the
    RSI/Bollinger entry conditions — a smoke-test fixture, not a backtest
    you should draw conclusions from."""
    rng = random.Random(42)
    base_price = 100.0
    price = base_price
    start = datetime(2024, 1, 2, 9, 35, tzinfo=timezone.utc)
    bars: list[Bar] = []

    bars_per_day = 78  # ~6.5h RTH / 5min
    for day in range(days):
        for i in range(bars_per_day):
            change = rng.gauss(0, 1.2)
            price += change
            price += (base_price - price) * 0.08  # mean reversion pull
            price = max(20.0, price)

            open_ = price - rng.gauss(0, 0.2)
            high = max(open_, price) + abs(rng.gauss(0, 0.3))
            low = min(open_, price) - abs(rng.gauss(0, 0.3))
            volume = max(1, int(rng.gauss(1_000_000, 200_000)))

            ts = start + timedelta(days=day, minutes=5 * i)
            ts_ns = int(ts.timestamp() * 1e9)

            bars.append(
                Bar(
                    bar_type=bar_type,
                    open=Price(round(open_, price_precision), precision=price_precision),
                    high=Price(round(high, price_precision), precision=price_precision),
                    low=Price(round(low, price_precision), precision=price_precision),
                    close=Price(round(price, price_precision), precision=price_precision),
                    volume=Quantity(volume, precision=0),
                    ts_event=ts_ns,
                    ts_init=ts_ns,
                )
            )

    return bars


def parse_args() -> argparse.Namespace:
    config = Config.load_from_file()

    parser = argparse.ArgumentParser(description="Backtest AgenticStrategy")
    parser.add_argument("--symbol", default=config.strategy.symbols[0])
    parser.add_argument("--bar-spec", default="5-MINUTE-LAST")
    parser.add_argument("--catalog-path", default="./data/catalog")
    parser.add_argument(
        "--start-date", default=None,
        help="Restrict catalog bars to this date onward (ISO date, e.g. 2023-04-01). "
        "For in-sample/out-of-sample splits — see runners/run_is_oos_validation.py.",
    )
    parser.add_argument("--end-date", default=None, help="Restrict catalog bars up to this date (ISO date)")
    parser.add_argument(
        "--agent-mode",
        choices=[m.value for m in AgentMode],
        default=AgentMode.OFF.value,
    )
    parser.add_argument("--initial-capital", type=float, default=config.backtesting.initial_capital)
    parser.add_argument("--synthetic-days", type=int, default=60)
    parser.add_argument("--pessimistic", action="store_true", help="Use a pessimistic FillModel/LatencyModel")
    parser.add_argument("--audit-db-path", default="./data/backtest_audit.db")
    parser.add_argument("--circuit-breaker-state-path", default="./data/backtest_circuit_breaker_state.json")
    parser.add_argument(
        "--rsi-oversold", type=float, default=None,
        help="Override config.yaml's strategy.rsi_oversold (for A/B comparisons without editing config.yaml)",
    )
    parser.add_argument("--rsi-overbought", type=float, default=None)
    parser.add_argument("--bb-touch-tolerance-pct", type=float, default=None)
    parser.add_argument(
        "--keep-circuit-breaker-state",
        action="store_true",
        help="Don't reset the circuit breaker state file before this run "
        "(default: always start a backtest with a clean circuit breaker — "
        "state persistence across restarts is a live/paper trading concern, "
        "not a backtest one; sharing state between backtest runs would make "
        "a later run silently inherit an earlier run's halt).",
    )
    parser.add_argument(
        "--disable-circuit-breaker", action="store_true",
        help="Skip the circuit breaker's should_halt() gate. It latches permanently once "
        "tripped (correct for live trading — halt for human review) but silently truncates "
        "a backtest after the first losing streak, since nothing calls .reset().",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    config = Config.load_from_file()

    cb_state_path = Path(args.circuit_breaker_state_path)
    if not args.keep_circuit_breaker_state and cb_state_path.exists():
        cb_state_path.unlink()

    instrument = _find_catalog_instrument(args.catalog_path, args.symbol)
    bars: list[Bar] = []
    data_source = "catalog"

    if instrument is not None:
        bar_type = BarType.from_str(f"{instrument.id}-{args.bar_spec}-EXTERNAL")
        bars = sorted(
            _load_catalog_bars(args.catalog_path, bar_type, args.start_date, args.end_date),
            key=lambda b: b.ts_event,
        )

    if not bars:
        reason = (
            f"No catalog data for {args.symbol} in range "
            f"[{args.start_date or 'earliest'}, {args.end_date or 'latest'}]"
            if instrument is not None
            else f"No catalog data for {args.symbol}"
        )
        logger.warning(
            f"{reason} at {args.catalog_path} — "
            "falling back to SYNTHETIC data. This run only proves the "
            "pipeline executes; it is not a validated backtest. Run "
            "runners/backfill_catalog_databento.py first for a real one."
        )
        instrument = TestInstrumentProvider.equity(args.symbol, venue="SMART")
        bar_type = BarType.from_str(f"{instrument.id}-{args.bar_spec}-EXTERNAL")
        bars = _generate_synthetic_bars(
            str(instrument.id), bar_type, args.synthetic_days, instrument.price_precision
        )
        data_source = "synthetic"

    logger.info(f"Backtesting {instrument.id} / {bar_type} on {len(bars)} bars ({data_source} data)")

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
        logger.info("Using pessimistic FillModel/LatencyModel")

    engine = BacktestEngine(config=BacktestEngineConfig(trader_id="BACKTESTER-001"))
    engine.add_venue(
        venue=instrument.id.venue,
        oms_type=OmsType.NETTING,
        account_type=AccountType.MARGIN,  # mean reversion shorts too; a CASH account can't
        base_currency=USD,
        starting_balances=[Money(args.initial_capital, USD)],
        fill_model=fill_model,
        latency_model=latency_model,
    )
    engine.add_instrument(instrument)
    engine.add_data(bars)

    # config.yaml's strategy.* fields are all Optional (None = "use the
    # AgenticStrategyConfig default"), so only pass through the ones the
    # user actually set instead of clobbering defaults with None.
    strategy_overrides = {
        k: v
        for k, v in {
            "timeframe": config.strategy.timeframe,
            "rsi_oversold": config.strategy.rsi_oversold,
            "rsi_overbought": config.strategy.rsi_overbought,
            "rsi_period": config.strategy.rsi_period,
            "bb_period": config.strategy.bb_period,
            "bb_std": config.strategy.bb_std,
            "atr_period": config.strategy.atr_period,
            "risk_reward_ratio": config.strategy.risk_reward_ratio,
            "risk_pct": config.strategy.risk_pct,
            "bb_touch_tolerance_pct": config.strategy.bb_touch_tolerance_pct,
        }.items()
        if v is not None
    }
    # CLI flags win over config.yaml for these three, so A/B parameter
    # comparisons don't require editing config.yaml back and forth.
    if args.rsi_oversold is not None:
        strategy_overrides["rsi_oversold"] = args.rsi_oversold
    if args.rsi_overbought is not None:
        strategy_overrides["rsi_overbought"] = args.rsi_overbought
    if args.bb_touch_tolerance_pct is not None:
        strategy_overrides["bb_touch_tolerance_pct"] = args.bb_touch_tolerance_pct

    strategy_config = AgenticStrategyConfig(
        instrument_id=instrument.id,
        bar_type=bar_type,
        agent_mode=AgentMode(args.agent_mode),
        audit_db_path=args.audit_db_path,
        circuit_breaker_state_path=args.circuit_breaker_state_path,
        circuit_breaker_enabled=not args.disable_circuit_breaker,
        llm_provider=config.agent.llm_provider,
        llm_model=config.agent.model,
        llm_temperature=config.agent.temperature,
        llm_max_tokens=config.agent.max_tokens,
        llm_timeout_seconds=config.agent.timeout_seconds,
        api_base_url=config.agent.api_base_url,
        **strategy_overrides,
        # Deliberately NOT manage_stop=True: its market-exit sequence
        # polls on the clock to confirm positions closed, but a backtest
        # clock stops advancing the instant the data runs out, so the
        # strategy would never reach STOPPED (any still-open position at
        # the data boundary is already reflected in the engine's own
        # "Unrealized PnLs" report).
    )
    strategy = AgenticStrategy(config=strategy_config)
    engine.add_strategy(strategy)

    engine.run()

    fills_report = engine.trader.generate_order_fills_report()
    positions_report = engine.trader.generate_positions_report()

    print("\n" + "=" * 70)
    print(f"BACKTEST SUMMARY — agent_mode={args.agent_mode}, data={data_source}, pessimistic={args.pessimistic}")
    print("=" * 70)
    print(f"Orders filled: {len(fills_report)}")
    print(f"Positions: {len(positions_report)}")

    if not positions_report.empty:
        total_pnl = positions_report["realized_pnl"].astype(str).str.replace(" USD", "").astype(float).sum()
        wins = (positions_report["realized_pnl"].astype(str).str.replace(" USD", "").astype(float) > 0).sum()
        print(f"Total realized PnL: {total_pnl:,.2f} USD")
        print(f"Win rate: {wins}/{len(positions_report)} ({wins / len(positions_report) * 100:.1f}%)")

    general_stats = engine.portfolio.analyzer.get_performance_stats_general()
    pnl_stats = engine.portfolio.analyzer.get_performance_stats_pnls(USD)
    print("\nGeneral stats:", general_stats)
    print("PnL stats:", pnl_stats)

    return 0


if __name__ == "__main__":
    sys.exit(main())
