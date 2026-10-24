"""Per-market daily panels for the research harness, built straight from
the cached Databento continuous pulls — no Nautilus, no catalog.

Why not reuse the catalog's back-adjusted bars: those are ratio-adjusted
with ``new_close[t] / old_close[t-1]`` as each roll's ratio
(``runners/backfill_futures_continuous.back_adjust``), which zeroes the
real return on every roll day, and their dollar P&L is only correct for
the most recent contract segment (ratio adjustment preserves percentage
moves, not price differences). Here every row carries the RAW prices of
the contract actually held that day, so contract-count sizing and
dollar P&L are exact, and the roll-day return is measured on the
incoming contract itself — it was the second contract by volume
(``v.1``) the day before, so its previous close is known.

Panel columns (one row per weekday the front contract printed a bar):

- ``contract``, ``symbol``, ``month_idx``: held contract (``v.0``) id,
  raw symbol (e.g. CLM0) and its delivery month as ``year * 12 + month``.
- ``open``/``high``/``low``/``close``: raw prices of the held contract.
- ``prev_close_held``: the held contract's own close on the previous row.
  On a roll row that is the incoming contract's close from ``v.1``; if
  the incoming contract wasn't ``v.1`` the day before it's NaN and
  ``roll_fallback`` is True (the row's gap move is then dropped, the same
  thing the catalog does on every roll).
- ``roll``: held contract differs from the previous row's.
- ``ret``: close-to-close return of the held contract.
- ``adj_open``/``adj_high``/``adj_low``/``adj_close``: a causal
  (forward-built) return index — ``cumprod(1 + ret)`` — and the day's
  O/H/L scaled by the same factor. Scale-free signals only.
- ``next_contract``/``next_symbol``/``next_month_idx``/``next_close``:
  the second contract by volume, for carry. NaN-ed out when it isn't a
  LATER delivery month than the held one (just after a roll ``v.1`` is
  briefly the expiring old front).
- ``notional``: ``close * multiplier``, USD per contract.

Weekend rows are dropped. CME's Sunday-evening session prints its own
UTC-dated bar; dropping it folds that move into Monday's close-to-close
return (and a Sunday roll into Monday's roll row), so nothing is lost.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

from core.futures_specs import BENCHMARK_SPECS, FUTURES_SPECS, RESEARCH_SPECS

RAW_DIR = Path("./data/databento_futures_raw")

# Same period strings the cache files are named with (see
# runners/backfill_research_data.py). MAIN is everything 2010-2024;
# HOLDOUT is the untouched 2025-01 .. 2026-09 span.
MAIN_PERIOD = ("2010-06-06", "2024-12-31")
HOLDOUT_PERIOD = ("2025-01-01", "2026-10-01")

MONTH_CODES = {c: i + 1 for i, c in enumerate("FGHJKMNQUVXZ")}

# Product launch dates where Databento's continuous root resolves to an
# unrelated earlier product before the real one existed. TN: sparse
# 2010-2012 rows of a different CBOT product at another price level,
# then nothing until the Ultra 10-Year note's listing on 2016-01-11
# (docs/research/prereg/trend_v2_new_markets.md lists TN "from 2016").
DATA_START: dict[str, str] = {"TN": "2016-01-11"}

PANEL_COLUMNS = [
    "contract", "symbol", "month_idx", "open", "high", "low", "close",
    "prev_close_held", "roll", "roll_fallback", "ret",
    "adj_open", "adj_high", "adj_low", "adj_close",
    "next_contract", "next_symbol", "next_month_idx", "next_close", "notional",
]


@dataclass(frozen=True)
class Symbology:
    """``instrument_id -> raw_symbol`` with validity intervals. CME
    reuses instrument ids after expiry, so a flat dict would be wrong
    across a 16-year span."""

    intervals: dict[int, list[tuple[pd.Timestamp, pd.Timestamp, str]]]

    @classmethod
    def load(cls, path: Path) -> "Symbology":
        raw = json.loads(path.read_text())
        intervals: dict[int, list[tuple[pd.Timestamp, pd.Timestamp, str]]] = {}
        for key, items in raw["result"].items():
            intervals[int(key)] = sorted(
                (pd.Timestamp(i["d0"]), pd.Timestamp(i["d1"]), i["s"]) for i in items
            )
        return cls(intervals)

    def symbol_at(self, instrument_id: int, date: pd.Timestamp) -> str | None:
        for d0, d1, symbol in self.intervals.get(int(instrument_id), []):
            if d0 <= date < d1:
                return symbol
        return None


def parse_month_idx(raw_symbol: str | None, root: str, asof: pd.Timestamp) -> float:
    """Delivery month of a raw futures symbol as ``year * 12 + month``.

    CME raw symbols carry a one-digit year (``CLM0``), so the decade is
    inferred from the as-of date: the contract is the matching year in
    ``[asof.year - 1, asof.year + 8]`` — nothing front/second-month is
    more than a year expired or a decade out. Returns NaN for anything
    that doesn't look like ``<root><month code><year digits>`` (e.g. a
    calendar spread), which callers treat as "no carry reading today".
    """
    if not isinstance(raw_symbol, str) or not raw_symbol.startswith(root):
        return np.nan
    m = re.fullmatch(r"([FGHJKMNQUVXZ])(\d{1,2})", raw_symbol[len(root):])
    if not m:
        return np.nan
    month = MONTH_CODES[m.group(1)]
    digits = m.group(2)
    if len(digits) == 2:
        year = 2000 + int(digits)
    else:
        d = int(digits)
        year = next(y for y in range(asof.year - 1, asof.year + 9) if y % 10 == d)
    return float(year * 12 + month)


def multiplier_of(root: str) -> float:
    spec = FUTURES_SPECS.get(root) or BENCHMARK_SPECS.get(root) or RESEARCH_SPECS.get(root)
    if spec is None:
        raise KeyError(f"No contract spec for {root}")
    return float(spec.multiplier)


def _load_rank(root: str, rank: int, raw_dir: Path, periods: tuple[tuple[str, str], ...]) -> pd.DataFrame:
    frames = []
    for start, end in periods:
        path = raw_dir / f"{root}.v.{rank}_{start}_{end}.parquet"
        if path.exists():
            df = pd.read_parquet(path)
            if "publisher_id" in df.columns and df["publisher_id"].nunique() > 1:
                # ICE (IFUS.IMPACT) prints a second, low-volume bar per day
                # from another publisher (off-book/block trades), often with
                # 0.0 lows/closes. Keep the venue's main feed: the publisher
                # with the most volume. CME files have a single publisher.
                main = df.groupby("publisher_id")["volume"].sum().idxmax()
                df = df[df["publisher_id"] == main]
            frames.append(df)
    if not frames:
        raise FileNotFoundError(f"No cached pulls for {root}.v.{rank} in {raw_dir} (periods {periods})")
    df = pd.concat(frames)
    df = df[~df.index.duplicated(keep="last")].sort_index()
    df.index = pd.DatetimeIndex(df.index).tz_convert(None).normalize()
    df = df[df.index.dayofweek < 5]
    return df[["instrument_id", "open", "high", "low", "close", "volume"]]


def build_market_panel(
    root: str,
    raw_dir: Path = RAW_DIR,
    periods: tuple[tuple[str, str], ...] = (MAIN_PERIOD,),
) -> pd.DataFrame:
    """Daily panel for one market — see module docstring for columns."""
    front = _load_rank(root, 0, raw_dir, periods)
    if root in DATA_START:
        front = front[front.index >= pd.Timestamp(DATA_START[root])]

    # Bad prints: ICE's main feed occasionally carries 0.0 as a day's low
    # or close (e.g. KC 2023-12-14, 2024-06-12) on otherwise normal
    # volume. A day without a valid close is dropped — the next row's
    # close-to-close return still spans the move, since the contract is
    # unchanged; a zero open/high/low is treated as missing and rebuilt
    # from the day's valid prices below, so a channel low can't fall to 0.
    # None of the CME files contain such rows.
    bad_close = ~(front["close"] > 0)
    dropped_bad_rows = int(bad_close.sum())
    front = front[~bad_close].copy()
    for col in ("open", "high", "low"):
        front[col] = front[col].where(front[col] > 0)
    second = _load_rank(root, 1, raw_dir, periods).reindex(front.index)
    second["close"] = second["close"].where(second["close"] > 0)

    symbology_path = raw_dir / f"symbology_{root}.json"
    symbology = Symbology.load(symbology_path) if symbology_path.exists() else None

    panel = pd.DataFrame(index=front.index)
    panel["contract"] = front["instrument_id"].astype("int64")
    for col in ("open", "high", "low", "close"):
        panel[col] = front[col].astype(float)
    # Fold open/close into high/low, same defensive envelope as the
    # catalog backfill: a degraded source day must not produce an
    # internally inconsistent bar.
    panel["high"] = panel[["high", "open", "close"]].max(axis=1)
    panel["low"] = panel[["low", "open", "close"]].min(axis=1)
    panel["open"] = panel["open"].fillna(panel["close"].shift(1)).fillna(panel["close"])

    prev_contract = panel["contract"].shift(1)
    roll = panel["contract"].ne(prev_contract) & prev_contract.notna()
    same_prev_close = panel["close"].shift(1)
    # The incoming contract's previous close, if it was v.1 yesterday.
    incoming_prev = second["close"].shift(1).where(second["instrument_id"].shift(1) == panel["contract"])
    panel["prev_close_held"] = np.where(roll, incoming_prev, same_prev_close)
    panel["roll"] = roll
    panel["roll_fallback"] = roll & panel["prev_close_held"].isna()
    panel["ret"] = panel["close"] / panel["prev_close_held"] - 1.0

    # Causal return index: starts at 1 on the first row, never uses a
    # later row. Scale-free signals (channel position, % vol) are
    # unaffected by its arbitrary level.
    growth = (1.0 + panel["ret"].fillna(0.0)).cumprod()
    factor = growth / panel["close"]
    panel["adj_close"] = growth
    for col in ("open", "high", "low"):
        panel[f"adj_{col}"] = panel[col] * factor

    panel["next_contract"] = second["instrument_id"]
    panel["next_close"] = second["close"].astype(float)

    if symbology is not None:
        panel["symbol"] = [symbology.symbol_at(c, d) for c, d in zip(panel["contract"], panel.index)]
        panel["next_symbol"] = [
            symbology.symbol_at(c, d) if pd.notna(c) else None
            for c, d in zip(panel["next_contract"], panel.index)
        ]
    else:
        panel["symbol"] = None
        panel["next_symbol"] = None
    panel["month_idx"] = [parse_month_idx(s, root, d) for s, d in zip(panel["symbol"], panel.index)]
    panel["next_month_idx"] = [parse_month_idx(s, root, d) for s, d in zip(panel["next_symbol"], panel.index)]

    later = panel["next_month_idx"] > panel["month_idx"]
    for col in ("next_close", "next_month_idx"):
        panel[col] = panel[col].where(later)
    panel["next_contract"] = panel["next_contract"].where(later)
    panel["next_symbol"] = panel["next_symbol"].where(later)

    panel["notional"] = panel["close"] * multiplier_of(root)
    panel = panel[PANEL_COLUMNS]
    panel.attrs["dropped_bad_rows"] = dropped_bad_rows
    return panel


@lru_cache(maxsize=None)
def _cached_panel(root: str, raw_dir: str, periods: tuple[tuple[str, str], ...]) -> pd.DataFrame:
    return build_market_panel(root, Path(raw_dir), periods)


def load_panels(
    roots: list[str],
    raw_dir: Path = RAW_DIR,
    include_holdout: bool = False,
) -> dict[str, pd.DataFrame]:
    """Panels for several markets. ``include_holdout=False`` (the
    default) never reads a 2025+ file — the main-period analyses
    physically cannot see the holdout."""
    periods = (MAIN_PERIOD, HOLDOUT_PERIOD) if include_holdout else (MAIN_PERIOD,)
    panels = {}
    for root in roots:
        panel = _cached_panel(root, str(raw_dir), periods).copy()
        if not include_holdout:
            panel = panel[panel.index <= pd.Timestamp("2024-12-31")]
        panels[root] = panel
    return panels
