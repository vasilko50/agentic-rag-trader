"""Backfill the local ParquetDataCatalog with historical bars from
Interactive Brokers (migration plan Phase 2).

This is the bootstrap data source: we're trading on IB, so pulling
history from the same broker means identical instrument definitions and
no live/backtest data mismatch, at zero extra cost. Everything
downstream (the backtest engine, later phases) only ever reads from
``ParquetDataCatalog`` — so if a proper vendor (e.g. Databento) is added
later for deeper/cleaner history, nothing else in the system needs to
change, only this script gets a sibling.

Known limitations of this bootstrap source (tracked, not solved here):
- IB's basic historical bars are not guaranteed dividend-adjusted, and
  split adjustment is not officially documented — the price-outlier
  check below flags large single-bar jumps for manual review rather
  than silently "fixing" them.
- Thinly-traded/small-cap/recent-IPO symbols (e.g. AXTI, CRCL) may have
  short or gappy history on IB.
- IB enforces historical-data pacing; this script chunks requests and
  sleeps between them, but a full multi-year, multi-symbol backfill is
  still slow by nature (that's an IB limit, not something to route
  around).

Requires TWS or IB Gateway running locally with the API enabled (see
docs/PAPER_TRADING_SETUP.md). Safe to re-run: each run just re-derives
and re-reports coverage; it does not delete anything from the catalog.

Usage:
    python runners/backfill_catalog.py
    python runners/backfill_catalog.py --symbols SPY QQQ --start-date 2023-01-01 --end-date 2024-12-31
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).parent.parent))

import pandas as pd
from ibapi.common import MarketDataTypeEnum
from loguru import logger

from nautilus_trader.adapters.interactive_brokers.common import IBContract
from nautilus_trader.adapters.interactive_brokers.historical import (
    HistoricInteractiveBrokersClient,
)
from nautilus_trader.model.data import Bar
from nautilus_trader.persistence.catalog import ParquetDataCatalog

from orchestrator.config import Config

DEFAULT_CHUNK_DAYS = 30  # keep each IB historical request pacing-friendly
RETRY_ATTEMPTS = 3
RETRY_BACKOFF_SECONDS = 15
INTER_CHUNK_SLEEP_SECONDS = 2
INTER_SYMBOL_SLEEP_SECONDS = 3
PRICE_OUTLIER_THRESHOLD_PCT = 30.0  # flag, don't auto-adjust — see module docstring

_TIMEFRAME_TO_BAR_SPEC = {
    "1min": "1-MINUTE-LAST",
    "5min": "5-MINUTE-LAST",
    "15min": "15-MINUTE-LAST",
    "1hour": "1-HOUR-LAST",
}


@dataclass
class SymbolCoverage:
    symbol: str
    instrument_id: Optional[str] = None
    bar_type: Optional[str] = None
    total_bars: int = 0
    first_timestamp: Optional[str] = None
    last_timestamp: Optional[str] = None
    duplicate_timestamps: int = 0
    intraday_gaps: list[tuple[str, str, int]] = field(default_factory=list)
    price_outliers: list[tuple[str, float, float, float]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.total_bars > 0 and not self.errors


def _make_contract(symbol: str) -> IBContract:
    return IBContract(secType="STK", exchange="SMART", symbol=symbol, currency="USD")


def _date_chunks(start: datetime, end: datetime, chunk_days: int):
    current = start
    while current < end:
        chunk_end = min(current + timedelta(days=chunk_days), end)
        yield current, chunk_end
        current = chunk_end


def _bar_interval_ns(bar_spec: str) -> int:
    """Parse e.g. '5-MINUTE-LAST' -> nanoseconds per bar."""
    amount_str, unit, _agg = bar_spec.split("-")
    unit_seconds = {"SECOND": 1, "MINUTE": 60, "HOUR": 3600, "DAY": 86400}[unit.upper()]
    return int(amount_str) * unit_seconds * 1_000_000_000


def _detect_intraday_gaps(
    timestamps_ns: list[int], bar_spec: str, tz_name: str, max_gap_multiplier: float = 3.0
) -> list[tuple[str, str, int]]:
    """
    Flag consecutive-bar gaps larger than `max_gap_multiplier` bar
    intervals, but only *within* the same trading day — this is what
    distinguishes a real data-quality gap (e.g. a feed outage) from an
    expected overnight/weekend/holiday gap, which would otherwise
    dominate the report as false positives.
    """
    interval_ns = _bar_interval_ns(bar_spec)
    tz = ZoneInfo(tz_name)
    gaps = []

    for prev_ns, curr_ns in zip(timestamps_ns, timestamps_ns[1:]):
        gap_ns = curr_ns - prev_ns
        if gap_ns <= interval_ns * max_gap_multiplier:
            continue

        prev_dt = datetime.fromtimestamp(prev_ns / 1e9, tz=tz)
        curr_dt = datetime.fromtimestamp(curr_ns / 1e9, tz=tz)
        if prev_dt.date() != curr_dt.date():
            continue  # expected session boundary, not a data gap

        gaps.append((prev_dt.isoformat(), curr_dt.isoformat(), gap_ns // interval_ns))

    return gaps


def _detect_price_outliers(
    bars: list[Bar], threshold_pct: float = PRICE_OUTLIER_THRESHOLD_PCT
) -> list[tuple[str, float, float, float]]:
    """Flag suspiciously large bar-to-bar close jumps for manual review
    (possible unadjusted split, bad tick, or halted-stock reopen)."""
    outliers = []
    prev_close: Optional[float] = None
    for bar in sorted(bars, key=lambda b: b.ts_event):
        close = float(bar.close)
        if prev_close and prev_close > 0:
            pct_change = abs(close - prev_close) / prev_close * 100
            if pct_change > threshold_pct:
                outliers.append(
                    (str(pd.Timestamp(bar.ts_event, unit="ns")), prev_close, close, pct_change)
                )
        prev_close = close
    return outliers


async def backfill_symbol(
    client: HistoricInteractiveBrokersClient,
    catalog: ParquetDataCatalog,
    symbol: str,
    bar_spec: str,
    start: datetime,
    end: datetime,
    tz_name: str,
    chunk_days: int,
) -> SymbolCoverage:
    coverage = SymbolCoverage(symbol=symbol)
    contract = _make_contract(symbol)

    try:
        instruments = await client.request_instruments(contracts=[contract])
    except Exception as e:
        coverage.errors.append(f"instrument lookup failed: {e}")
        logger.error(f"{symbol}: instrument lookup failed: {e}")
        return coverage

    if not instruments:
        coverage.errors.append("no instrument resolved by IB (check symbol/permissions)")
        logger.warning(f"{symbol}: no instrument resolved by IB")
        return coverage

    instrument = instruments[0]
    coverage.instrument_id = str(instrument.id)
    catalog.write_data([instrument])
    logger.info(f"{symbol}: resolved instrument {instrument.id}")

    all_bars: list[Bar] = []
    for chunk_start, chunk_end in _date_chunks(start, end, chunk_days):
        bars: list[Bar] = []
        for attempt in range(1, RETRY_ATTEMPTS + 1):
            try:
                bars = await client.request_bars(
                    bar_specifications=[bar_spec],
                    start_date_time=chunk_start,
                    end_date_time=chunk_end,
                    tz_name=tz_name,
                    contracts=[contract],
                    use_rth=True,
                )
                break
            except Exception as e:
                logger.warning(
                    f"{symbol} [{chunk_start.date()}-{chunk_end.date()}] "
                    f"attempt {attempt}/{RETRY_ATTEMPTS} failed: {e}"
                )
                if attempt == RETRY_ATTEMPTS:
                    coverage.errors.append(f"{chunk_start.date()}-{chunk_end.date()}: {e}")
                else:
                    await asyncio.sleep(RETRY_BACKOFF_SECONDS)

        if bars:
            # Write as we go: partial progress survives a crash/disconnect
            # partway through a multi-year backfill.
            catalog.write_data(bars)
            all_bars.extend(bars)
            logger.info(
                f"{symbol}: wrote {len(bars)} bars for "
                f"{chunk_start.date()} to {chunk_end.date()}"
            )
        else:
            logger.debug(f"{symbol}: no bars for {chunk_start.date()} to {chunk_end.date()}")

        await asyncio.sleep(INTER_CHUNK_SLEEP_SECONDS)

    if all_bars:
        coverage.bar_type = str(all_bars[0].bar_type)
        coverage.total_bars = len(all_bars)
        timestamps = sorted(b.ts_event for b in all_bars)
        coverage.first_timestamp = str(pd.Timestamp(timestamps[0], unit="ns"))
        coverage.last_timestamp = str(pd.Timestamp(timestamps[-1], unit="ns"))
        coverage.duplicate_timestamps = len(timestamps) - len(set(timestamps))
        coverage.intraday_gaps = _detect_intraday_gaps(timestamps, bar_spec, tz_name)
        coverage.price_outliers = _detect_price_outliers(all_bars)
    elif not coverage.errors:
        coverage.errors.append("zero bars returned for the entire date range")

    return coverage


def _format_report(coverages: list[SymbolCoverage], bar_spec: str, tz_name: str) -> str:
    lines = [
        "# IB Catalog Backfill Report",
        "",
        f"- Bar specification: `{bar_spec}`",
        f"- Timezone: `{tz_name}` (Nautilus stores everything internally as UTC nanoseconds; "
        "this is only the exchange-local anchor used for the RTH window)",
        "",
        "| Symbol | Instrument ID | Bars | First | Last | Dupes | Intraday gaps | Price outliers | Status |",
        "|---|---|---|---|---|---|---|---|---|",
    ]

    for c in coverages:
        status = "OK" if c.ok else "FAILED" if not c.total_bars else "WARN"
        lines.append(
            f"| {c.symbol} | {c.instrument_id or '-'} | {c.total_bars} | "
            f"{c.first_timestamp or '-'} | {c.last_timestamp or '-'} | "
            f"{c.duplicate_timestamps} | {len(c.intraday_gaps)} | "
            f"{len(c.price_outliers)} | {status} |"
        )

    lines.append("")
    lines.append("## Details")

    for c in coverages:
        if not (c.errors or c.intraday_gaps or c.price_outliers):
            continue
        lines.append(f"\n### {c.symbol}")
        for err in c.errors:
            lines.append(f"- ERROR: {err}")
        for start_ts, end_ts, missing in c.intraday_gaps[:20]:
            lines.append(f"- GAP: {start_ts} -> {end_ts} (~{missing} bars missing)")
        if len(c.intraday_gaps) > 20:
            lines.append(f"- ... and {len(c.intraday_gaps) - 20} more gaps")
        for ts, prev_close, close, pct in c.price_outliers[:20]:
            lines.append(
                f"- OUTLIER: {ts} {prev_close:.2f} -> {close:.2f} ({pct:+.1f}%) "
                "- possible unadjusted split/dividend or bad tick, review manually"
            )

    return "\n".join(lines)


def parse_args() -> argparse.Namespace:
    config = Config.load_from_file()

    parser = argparse.ArgumentParser(description="Backfill ParquetDataCatalog from Interactive Brokers")
    parser.add_argument("--symbols", nargs="+", default=config.strategy.symbols)
    parser.add_argument("--start-date", default=config.backtesting.start_date)
    parser.add_argument("--end-date", default=config.backtesting.end_date)
    parser.add_argument(
        "--bar-spec",
        default=_TIMEFRAME_TO_BAR_SPEC.get(config.strategy.timeframe, "5-MINUTE-LAST"),
        help="IB bar specification, e.g. 5-MINUTE-LAST (default derived from config.yaml strategy.timeframe)",
    )
    parser.add_argument("--tz", default=config.risk.trading_hours.timezone)
    parser.add_argument("--catalog-path", default="./data/catalog")
    parser.add_argument("--report-path", default="./data/catalog_report.md")
    parser.add_argument("--chunk-days", type=int, default=DEFAULT_CHUNK_DAYS)
    parser.add_argument("--host", default=config.ib.host)
    parser.add_argument("--port", type=int, default=config.get_ib_port())
    parser.add_argument("--client-id", type=int, default=config.ib.client_id + 100)  # avoid clashing with a running trading session
    return parser.parse_args()


async def main() -> int:
    args = parse_args()

    start = datetime.strptime(args.start_date, "%Y-%m-%d")
    end = datetime.strptime(args.end_date, "%Y-%m-%d")

    catalog = ParquetDataCatalog(args.catalog_path)

    logger.info(f"Connecting to IB at {args.host}:{args.port} (client_id={args.client_id})...")
    client = HistoricInteractiveBrokersClient(
        host=args.host,
        port=args.port,
        client_id=args.client_id,
        # This adapter defaults to REALTIME, which a plain paper account
        # without a live market data subscription can't use — even for
        # historical requests, per IB error 2188. Match the old
        # ib_client.py's approach of explicitly requesting delayed data.
        market_data_type=MarketDataTypeEnum.DELAYED,
    )
    await client.connect()
    logger.info("Connected.")

    coverages: list[SymbolCoverage] = []
    for i, symbol in enumerate(args.symbols):
        logger.info(f"--- Backfilling {symbol} ({i + 1}/{len(args.symbols)}) ---")
        coverage = await backfill_symbol(
            client=client,
            catalog=catalog,
            symbol=symbol,
            bar_spec=args.bar_spec,
            start=start,
            end=end,
            tz_name=args.tz,
            chunk_days=args.chunk_days,
        )
        coverages.append(coverage)
        await asyncio.sleep(INTER_SYMBOL_SLEEP_SECONDS)

    report = _format_report(coverages, args.bar_spec, args.tz)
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
    sys.exit(asyncio.run(main()))
