"""Backfill the local ParquetDataCatalog with historical bars from Databento.

Switched to from the original IB-based backfill (``runners/backfill_catalog.py``)
because the IB account in use is a standalone demo (no linked, KYC'd live
account), and Interactive Brokers ties API-level market data — including
*historical* bars, not just live streaming — to an account-level
subscription that demo accounts cannot obtain. Databento's pay-as-you-go
historical data has no such account-tier gate.

This does not replace IB going forward: once a real IBKR account exists,
IB becomes viable again for live/paper execution and its own market
data. This script's output (the ``ParquetDataCatalog``) is consumed by
the exact same ``runners/run_backtest.py`` either way — only the source
of the catalog's bars changes.

Databento specifics:
- Dataset: ``DBEQ.BASIC`` — Databento's consolidated US equities feed
  (all major exchanges combined), the standard low-cost choice for
  stocks/ETFs.
- Schema: only ``ohlcv-1s/1m/1h/1d`` exist — there is no native 5-minute
  schema. We pull 1-minute bars and aggregate to 5-minute ourselves
  (matching config.yaml's ``strategy.timeframe``), rather than changing
  the strategy's timeframe to fit what happens to be available.
- Cost is one-time per date range pulled (pay-as-you-go, no
  subscription) — re-running with the same range re-uses the downloaded
  DBN file on disk instead of re-billing, via
  ``load_databento_files_if_exist=True``.

Usage:
    python runners/backfill_catalog_databento.py
    python runners/backfill_catalog_databento.py --symbols SPY QQQ --start-date 2023-04-01 --end-date 2024-12-31
"""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).parent.parent))

from dotenv import load_dotenv

load_dotenv()

from loguru import logger
from nautilus_trader.adapters.databento.data_utils import databento_data, init_databento_client
from nautilus_trader.model.data import Bar, BarType
from nautilus_trader.model.instruments import Instrument
from nautilus_trader.model.objects import Price, Quantity
from nautilus_trader.persistence.catalog import ParquetDataCatalog

from orchestrator.config import Config
from runners.backfill_catalog import SymbolCoverage, _detect_intraday_gaps, _detect_price_outliers, _format_report

DATASET = "DBEQ.BASIC"
SOURCE_SCHEMA = "ohlcv-1m"
TARGET_BAR_MINUTES = 5


def _aggregate_bars(bars_1m: list[Bar], instrument: Instrument, target_minutes: int) -> list[Bar]:
    """
    Aggregate 1-minute bars into `target_minutes`-minute bars.

    Standard OHLCV rollup: open of the first constituent bar, high/low
    across all of them, close of the last, volume summed. Buckets are
    aligned to clean `target_minutes` boundaries, which works cleanly
    here because US market sessions (9:30 ET open) already fall on a
    5-minute boundary.
    """
    if not bars_1m:
        return []

    bars_1m = sorted(bars_1m, key=lambda b: b.ts_event)
    bucket_ns = target_minutes * 60 * 1_000_000_000

    buckets: dict[int, list[Bar]] = defaultdict(list)
    for bar in bars_1m:
        bucket_start = (bar.ts_event // bucket_ns) * bucket_ns
        buckets[bucket_start].append(bar)

    bar_type = BarType.from_str(f"{instrument.id}-{target_minutes}-MINUTE-LAST-EXTERNAL")
    price_precision = instrument.price_precision
    size_precision = instrument.size_precision

    aggregated: list[Bar] = []
    for bucket_start in sorted(buckets.keys()):
        group = buckets[bucket_start]
        open_ = float(group[0].open)
        close = float(group[-1].close)

        # Databento itself flags some days as reduced-quality (see the
        # BentoWarning logged during download), which can produce a
        # constituent bar with an inverted or inconsistent high/low. Fold
        # open/close into the high/low envelope so the aggregated bar is
        # always internally consistent (Nautilus enforces low <= open,
        # close <= high) instead of raising and losing the whole bucket.
        high = max([float(b.high) for b in group] + [open_, close])
        low = min([float(b.low) for b in group] + [open_, close])
        volume = sum(int(b.volume) for b in group)

        aggregated.append(
            Bar(
                bar_type=bar_type,
                open=Price(round(open_, price_precision), precision=price_precision),
                high=Price(round(high, price_precision), precision=price_precision),
                low=Price(round(low, price_precision), precision=price_precision),
                close=Price(round(close, price_precision), precision=price_precision),
                volume=Quantity(volume, precision=size_precision),
                # Inherit the source's own timestamp convention (Databento
                # timestamps ohlcv bars at interval start) rather than
                # recomputing it, so we never introduce our own off-by-one
                # assumption about start vs. end labeling.
                ts_event=group[0].ts_event,
                ts_init=group[0].ts_init,
            )
        )

    return aggregated


def backfill_symbol(
    symbol: str,
    start_time: str,
    end_time: str,
    raw_data_path: Path,
    catalog: ParquetDataCatalog,
    tz_name: str,
) -> SymbolCoverage:
    coverage = SymbolCoverage(symbol=symbol)

    try:
        result = databento_data(
            symbols=[symbol],
            start_time=start_time,
            end_time=end_time,
            schema=SOURCE_SCHEMA,
            file_prefix=symbol,
            dataset=DATASET,
            to_catalog=True,
            base_path=raw_data_path,
            as_legacy_cython=True,
            load_databento_files_if_exist=True,
        )
    except Exception as e:
        coverage.errors.append(f"Databento request failed: {e}")
        logger.error(f"{symbol}: Databento request failed: {e}")
        return coverage

    definitions: list[Instrument] = result.get("nautilus_definition") or []
    bars_1m: list[Bar] = result.get("nautilus_data") or []

    if not definitions:
        coverage.errors.append("no instrument definition returned by Databento")
        return coverage

    instrument = definitions[0]
    coverage.instrument_id = str(instrument.id)
    catalog.write_data([instrument])
    logger.info(f"{symbol}: resolved instrument {instrument.id}, {len(bars_1m)} 1-minute bars")

    if not bars_1m:
        coverage.errors.append("zero 1-minute bars returned for the requested range")
        return coverage

    bars_5m = _aggregate_bars(bars_1m, instrument, TARGET_BAR_MINUTES)
    catalog.write_data(bars_5m)

    coverage.bar_type = str(bars_5m[0].bar_type)
    coverage.total_bars = len(bars_5m)
    timestamps = sorted(b.ts_event for b in bars_5m)
    coverage.first_timestamp = str(__import__("pandas").Timestamp(timestamps[0], unit="ns"))
    coverage.last_timestamp = str(__import__("pandas").Timestamp(timestamps[-1], unit="ns"))
    coverage.duplicate_timestamps = len(timestamps) - len(set(timestamps))
    coverage.intraday_gaps = _detect_intraday_gaps(
        timestamps, f"{TARGET_BAR_MINUTES}-MINUTE-LAST", tz_name
    )
    coverage.price_outliers = _detect_price_outliers(bars_5m)

    logger.info(f"{symbol}: wrote {len(bars_5m)} aggregated {TARGET_BAR_MINUTES}-minute bars")
    return coverage


def parse_args() -> argparse.Namespace:
    config = Config.load_from_file()

    parser = argparse.ArgumentParser(description="Backfill ParquetDataCatalog from Databento")
    parser.add_argument("--symbols", nargs="+", default=config.strategy.symbols)
    parser.add_argument("--start-date", default=config.backtesting.start_date)
    parser.add_argument("--end-date", default=config.backtesting.end_date)
    parser.add_argument("--tz", default=config.risk.trading_hours.timezone)
    parser.add_argument("--catalog-path", default="./data/catalog")
    parser.add_argument("--raw-data-path", default="./data/databento_raw")
    parser.add_argument("--report-path", default="./data/catalog_report_databento.md")
    return parser.parse_args()


def main() -> int:
    args = parse_args()

    init_databento_client()  # reads DATABENTO_API_KEY from the environment (.env)

    catalog = ParquetDataCatalog(args.catalog_path)
    raw_data_path = Path(args.raw_data_path)

    start_time = f"{args.start_date}T00:00:00"
    end_time = f"{args.end_date}T00:00:00"

    coverages: list[SymbolCoverage] = []
    for i, symbol in enumerate(args.symbols):
        logger.info(f"--- Backfilling {symbol} ({i + 1}/{len(args.symbols)}) via Databento ---")
        coverage = backfill_symbol(symbol, start_time, end_time, raw_data_path, catalog, args.tz)
        coverages.append(coverage)

    report = _format_report(coverages, f"{TARGET_BAR_MINUTES}-MINUTE-LAST (aggregated from {SOURCE_SCHEMA})", args.tz)
    report_path = Path(args.report_path)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(report, encoding="utf-8")

    print(report)
    print(f"\nReport saved to: {report_path}")
    print(f"Catalog written to: {args.catalog_path}")

    failed = [c for c in coverages if not c.ok]
    if failed:
        print(f"\n{len(failed)}/{len(coverages)} symbol(s) had problems: "
              f"{', '.join(c.symbol for c in failed)}")
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
