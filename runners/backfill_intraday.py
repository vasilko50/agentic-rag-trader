"""Pull 1-minute bars of the front continuous contract from Databento,
the raw input of ``research/intraday.py`` (15m / 1h / 4h candles).

Only the MAIN period is pulled unless ``--holdout`` is given: 2025+ is
the holdout, and data that isn't on disk can't be looked at by accident.
The quote from ``metadata.get_cost`` is checked against ``--max-cost``
before anything is bought; cached files are never re-bought.

    python runners/backfill_intraday.py --roots GC --max-cost 20
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import databento as db
from dotenv import load_dotenv

from research.data import HOLDOUT_PERIOD, MAIN_PERIOD
from research.intraday import INTRADAY_DIR, minute_path

DATASET = "GLBX.MDP3"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--roots", nargs="+", default=["GC"])
    parser.add_argument("--max-cost", type=float, required=True, help="USD; abort if the quote is higher")
    parser.add_argument("--holdout", action="store_true", help="pull 2025+ INSTEAD of the main period")
    args = parser.parse_args()

    load_dotenv()
    client = db.Historical(os.environ["DATABENTO_API_KEY"])
    period = HOLDOUT_PERIOD if args.holdout else MAIN_PERIOD
    requests = {
        root: dict(dataset=DATASET, symbols=[f"{root}.v.0"], stype_in="continuous",
                   schema="ohlcv-1m", start=period[0], end=period[1])
        for root in args.roots if not minute_path(root, period).exists()
    }
    if not requests:
        print("Everything is cached already.")
        return 0
    quote = sum(client.metadata.get_cost(**r) for r in requests.values())
    print(f"Quote for {sorted(requests)}: ${quote:.2f}")
    if quote > args.max_cost:
        print(f"Above --max-cost ${args.max_cost:.2f}; nothing bought.")
        return 1
    INTRADAY_DIR.mkdir(parents=True, exist_ok=True)
    for root, request in requests.items():
        df = client.timeseries.get_range(**request).to_df().sort_index()
        path = minute_path(root, period)
        df[["instrument_id", "open", "high", "low", "close", "volume"]].to_parquet(path)
        print(f"{path}: {len(df):,} rows, {df.index.min()} -> {df.index.max()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
