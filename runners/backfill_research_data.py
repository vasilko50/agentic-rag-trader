"""Pull the extra Databento data the pandas-only research harness
(``research/``) needs on top of what ``backfill_futures_continuous.py``
already cached:

1. The **second** contract by volume (``{root}.v.1``) for every market.
   Two uses: (a) carry — the slope between the front and second contract
   is the roll yield; (b) correct roll-day returns. The ratio
   back-adjustment in ``backfill_futures_continuous.back_adjust`` takes
   ``new_close[t] / old_close[t-1]`` as the roll ratio, which silently
   sets every roll day's real return to zero (one day per roll, ~12x a
   year for monthly contracts). With the incoming contract's own
   previous close (it was ``v.1`` the day before) the roll-day return
   is exact.
2. ES (S&P 500 e-mini) front + second — benchmark only, for the
   passive 60/40 proxy in docs/sleeve_and_holdout_preregistration.md.
   Never traded by any strategy.
3. A **holdout** period, 2025-01-01 to 2026-09-30, for the front and
   second contracts of every market. Nothing in this repo has looked at
   these dates yet; the pre-registrations fix how they're used before
   they're pulled into any analysis.
4. ``instrument_id -> raw_symbol`` symbology (e.g. 22770 -> CLK0) for
   every contract that appears in any pull — carry needs the contract
   months, which only the raw symbol carries. CME reuses instrument ids
   after expiry, so the mapping is saved with its validity intervals,
   not as a flat dict.

Same cache layout and file naming as ``backfill_futures_continuous.py``
(``data/databento_futures_raw/{symbol}_{start}_{end}.parquet``) so the
front-contract files already pulled for 2010-2024 are reused, not
re-bought. ``ohlcv-1d`` is cheap: the whole pull was quoted at ~$1.40
via ``metadata.get_cost`` before running it.

Usage:
    python runners/backfill_research_data.py
    python runners/backfill_research_data.py --roots CL GC --skip-holdout
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pandas as pd
from dotenv import load_dotenv

load_dotenv()

import databento as db
from loguru import logger

from core.futures_specs import RESEARCH_DATASETS

DATASET = "GLBX.MDP3"
# Earliest available day per dataset; requests are clamped to it (the
# cache file keeps the period's name so research/data.py finds it).
DATASET_STARTS = {"GLBX.MDP3": "2010-06-06", "IFUS.IMPACT": "2018-12-23"}


def dataset_of(root: str) -> str:
    return RESEARCH_DATASETS.get(root, DATASET)

TRADED_ROOTS = [
    "CL", "NG", "GC", "HG", "6E", "6J", "ZC", "ZN",
    "RB", "HO", "SI", "PL", "ZS", "ZW", "ZM", "LE",
    "ZB", "ZF", "ZT", "6A", "6B", "6C", "6S", "RTY", "YM", "NKD",
]
BENCHMARK_ROOTS = ["ES"]

# (start, end) as passed to Databento — end is exclusive there. Shared
# with research/data.py, which reads the cache files by these names.
from research.data import HOLDOUT_PERIOD, MAIN_PERIOD  # noqa: E402


def cache_path(cache_dir: Path, symbol: str, period: tuple[str, str]) -> Path:
    return cache_dir / f"{symbol}_{period[0]}_{period[1]}.parquet"


def fetch(client: db.Historical, symbol: str, period: tuple[str, str], cache_dir: Path,
          dataset: str = DATASET) -> pd.DataFrame:
    path = cache_path(cache_dir, symbol, period)
    if path.exists():
        logger.info(f"Reusing cached pull: {path.name}")
        return pd.read_parquet(path)
    logger.info(f"Fetching {symbol} {period[0]} -> {period[1]}")
    start = max(period[0], DATASET_STARTS.get(dataset, period[0]))
    if start >= period[1]:
        return pd.DataFrame()
    df = client.timeseries.get_range(
        dataset=dataset,
        symbols=[symbol],
        schema="ohlcv-1d",
        start=start,
        end=period[1],
        stype_in="continuous",
    ).to_df()
    df = df.sort_index()
    cache_dir.mkdir(parents=True, exist_ok=True)
    df.to_parquet(path)
    return df


def resolve_symbology(
    client: db.Historical, root: str, frames: list[pd.DataFrame], out_dir: Path,
    dataset: str = DATASET,
) -> Path:
    """instrument_id -> raw_symbol with validity intervals, one call per
    root over the full date span. Saved as JSON; research/data.py reads
    it with an as-of-date lookup (ids are reused across years)."""
    out_path = out_dir / f"symbology_{root}.json"
    if out_path.exists():
        logger.info(f"Reusing cached symbology: {out_path.name}")
        return out_path

    ids = sorted({int(i) for f in frames for i in f["instrument_id"].unique()})
    start = min(f.index.min() for f in frames).strftime("%Y-%m-%d")
    end = (max(f.index.max() for f in frames) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")

    merged: dict[str, list[dict]] = {}
    # Batches keep each request comfortably under the API's symbol cap.
    for i in range(0, len(ids), 500):
        batch = [str(x) for x in ids[i:i + 500]]
        result = client.symbology.resolve(
            dataset=dataset,
            symbols=batch,
            stype_in="instrument_id",
            stype_out="raw_symbol",
            start_date=start,
            end_date=end,
        )
        if result.get("not_found"):
            logger.warning(f"[{root}] symbology not_found: {result['not_found'][:10]}")
        for key, intervals in result["result"].items():
            merged.setdefault(key, []).extend(intervals)

    out_path.write_text(json.dumps({"root": root, "start": start, "end": end, "result": merged}, indent=1))
    logger.info(f"[{root}] resolved {len(merged)}/{len(ids)} instrument ids -> {out_path.name}")
    return out_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Backfill second-contract, benchmark and holdout data for research/")
    parser.add_argument("--roots", nargs="+", default=TRADED_ROOTS + BENCHMARK_ROOTS)
    parser.add_argument("--cache-dir", default="./data/databento_futures_raw")
    parser.add_argument("--skip-holdout", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    cache_dir = Path(args.cache_dir)
    client = db.Historical(os.environ["DATABENTO_API_KEY"])

    periods = [MAIN_PERIOD] + ([] if args.skip_holdout else [HOLDOUT_PERIOD])
    failed = []
    for root in args.roots:
        frames = []
        for rank in (0, 1):
            for period in periods:
                try:
                    df = fetch(client, f"{root}.v.{rank}", period, cache_dir, dataset_of(root))
                except Exception as e:
                    logger.error(f"[{root}.v.{rank}] {period}: {e}")
                    failed.append(f"{root}.v.{rank} {period}")
                    continue
                if df.empty:
                    logger.warning(f"[{root}.v.{rank}] {period}: no rows")
                    continue
                frames.append(df)
        if frames:
            try:
                resolve_symbology(client, root, frames, cache_dir, dataset_of(root))
            except Exception as e:
                logger.error(f"[{root}] symbology: {e}")
                failed.append(f"{root} symbology")

    if failed:
        print("FAILED:", *failed, sep="\n  ")
        return 1
    print("All pulls OK.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
