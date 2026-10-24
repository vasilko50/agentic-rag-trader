"""Measure real bid/ask spreads, by market and hour of day, from
Databento's 1-minute top-of-book (bbo-1m) — to check the harness's cost
assumption ($4 commission + ONE tick of slippage per contract per side)
against the market, especially at the hour the harness assumes it
trades (the UTC-day open, 00:00 UTC, which is overnight in Chicago).

A market order crossing the spread pays half the spread relative to the
mid; the harness charges a full tick relative to a traded price. So the
assumption is conservative wherever the typical spread is about one
tick, and optimistic wherever it is much wider.

    python runners/measure_spreads.py                      # default sample months
    python runners/measure_spreads.py --months 2024-01 2024-05

Pulls are cached under data/databento_bbo/ (one file per market per
month); the default sample is ~$1-2 per month for all markets at
bbo-1m. Writes docs/research/spread_study.md.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import numpy as np
import pandas as pd
from dotenv import load_dotenv

load_dotenv()

import databento as db
from loguru import logger

from core.futures_specs import TICK_VALUE_USD
from research.data import multiplier_of
from research.prereg import NEW_ROOTS, TRADED_ROOTS

CACHE = Path("./data/databento_bbo")
CME_NEW = [r for r in NEW_ROOTS if r not in ("KC", "SB", "CC", "CT")]
DEFAULT_MONTHS = ["2020-03", "2024-01", "2024-05", "2024-09"]


def tick_size(root: str) -> float:
    return TICK_VALUE_USD[root] / multiplier_of(root)


def fetch_month(client: db.Historical, root: str, month: str) -> pd.DataFrame:
    path = CACHE / f"{root}_bbo-1m_{month}.parquet"
    if path.exists():
        return pd.read_parquet(path)
    start = pd.Timestamp(month + "-01")
    end = start + pd.offsets.MonthBegin(1)
    logger.info(f"Fetching bbo-1m {root} {month}")
    for attempt in range(4):
        try:
            df = client.timeseries.get_range(
                dataset="GLBX.MDP3", symbols=[f"{root}.v.0"], schema="bbo-1m",
                start=start.strftime("%Y-%m-%d"), end=end.strftime("%Y-%m-%d"), stype_in="continuous",
            ).to_df()
            break
        except db.BentoServerError as e:  # transient 5xx from the API
            if attempt == 3:
                raise
            logger.warning(f"{root} {month}: {e} — retrying")
            time.sleep(10 * (attempt + 1))
    keep = [c for c in ("bid_px_00", "ask_px_00", "bid_sz_00", "ask_sz_00") if c in df.columns]
    df = df[keep]
    CACHE.mkdir(parents=True, exist_ok=True)
    df.to_parquet(path)
    return df


def spread_table(roots: list[str], months: list[str], client: db.Historical) -> pd.DataFrame:
    rows = []
    for root in roots:
        frames = [fetch_month(client, root, m) for m in months]
        df = pd.concat([f for f in frames if not f.empty])
        if df.empty:
            continue
        df = df[(df["bid_px_00"] > 0) & (df["ask_px_00"] > df["bid_px_00"])]
        df.index = pd.DatetimeIndex(df.index).tz_convert("UTC")
        df = df[df.index.dayofweek < 5]
        ticks = (df["ask_px_00"] - df["bid_px_00"]) / tick_size(root)
        by_hour = ticks.groupby(df.index.hour).median()
        best_hour = int(by_hour.idxmin())
        rows.append({
            "market": root,
            "median_spread_ticks_all": float(ticks.median()),
            "median_at_00utc": float(by_hour.get(0, np.nan)),
            "p90_at_00utc": float(ticks[df.index.hour == 0].quantile(0.9)) if (df.index.hour == 0).any() else np.nan,
            "best_hour_utc": best_hour,
            "median_at_best_hour": float(by_hour.min()),
            "half_spread_usd_best_hour": float(by_hour.min()) / 2 * TICK_VALUE_USD[root],
            "assumed_slippage_usd": TICK_VALUE_USD[root],
            "minutes_sampled": int(len(ticks)),
        })
    return pd.DataFrame(rows).set_index("market")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Bid/ask spread study from bbo-1m")
    parser.add_argument("--months", nargs="+", default=DEFAULT_MONTHS)
    parser.add_argument("--roots", nargs="+", default=TRADED_ROOTS + CME_NEW)
    parser.add_argument("--out", default="docs/research/spread_study.md")
    args = parser.parse_args()

    client = db.Historical(os.environ["DATABENTO_API_KEY"])
    table = spread_table(args.roots, args.months, client)
    table["assumption_vs_best_hour"] = np.where(
        table["half_spread_usd_best_hour"] <= table["assumed_slippage_usd"], "conservative", "OPTIMISTIC")
    table["assumption_vs_00utc"] = np.where(
        table["median_at_00utc"] / 2 <= 1.0, "conservative", "OPTIMISTIC")
    print(table.round(2).to_string())

    n_opt_00 = int((table["assumption_vs_00utc"] == "OPTIMISTIC").sum())
    lines = [
        "# Spread study: is \"one tick per side\" a realistic cost?",
        "",
        f"Source: Databento GLBX.MDP3 `bbo-1m` (top of book sampled each minute), front contract by volume, "
        f"weekdays of {', '.join(args.months)}. Generated by `runners/measure_spreads.py`.",
        "",
        "The harness charges $4 commission + **one full tick** per contract per side, relative to a traded "
        "price. A market order pays about **half the spread** relative to the mid. So the tick assumption is "
        "conservative wherever the median spread is <= 2 ticks.",
        "",
        f"At 00:00 UTC — the hour the harness's next-open fills correspond to — {n_opt_00} of {len(table)} markets "
        "have a median spread wider than 2 ticks (assumption OPTIMISTIC there); at each market's most liquid "
        "hour the comparison is in the last column.",
        "",
        "| Market | Median spread (ticks), all hours | at 00:00 UTC (median / p90) | Best hour UTC | Median at best hour | "
        "Half-spread $ at best hour | Assumed $ per side | 1 tick vs 00:00 UTC | 1 tick vs best hour |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for m, r in table.iterrows():
        lines.append(
            f"| {m} | {r.median_spread_ticks_all:.1f} | {r.median_at_00utc:.1f} / {r.p90_at_00utc:.1f} | "
            f"{int(r.best_hour_utc):02d}:00 | {r.median_at_best_hour:.1f} | ${r.half_spread_usd_best_hour:.2f} | "
            f"${r.assumed_slippage_usd:.2f} | {r.assumption_vs_00utc} | {r.assumption_vs_best_hour} |"
        )
    Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(f"\nWrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
