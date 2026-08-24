"""Backfill back-adjusted continuous-futures daily bar series into the
local ParquetDataCatalog — the futures counterpart to
``backfill_catalog_databento.py``.

Why this is a separate script, not an extension of the equity one: a
Databento *continuous* contract symbol (e.g. ``CL.v.0``) is NOT a real,
tradable instrument — it's a splice of whichever physical contract was
front-month on each day, un-adjusted. Naively feeding that straight into
a backtest produces real price gaps on roll days that look like market
moves but aren't, which is exactly the kind of thing that makes a
breakout strategy (Donchian, this repo's first trend-following signal)
fire false trades — and because commodity term structure is usually
persistently in contango or backwardation, those false trades aren't
even random noise, they have a systematic direction.

What this script does about it, per instrument:

1. Pull the continuous series from Databento (``stype_in="continuous"``,
   default ``stype_out="instrument_id"`` — ``raw_symbol`` output isn't a
   supported combination for continuous symbols on GLBX.MDP3, confirmed
   by hitting a 422 from the API directly).
2. Detect roll boundaries as every point where ``instrument_id`` changes
   between consecutive daily bars — this IS where the splice happens.
3. Back-adjust with the ratio (multiplicative) method: at each roll,
   take the close-to-close ratio across that boundary and propagate it
   backward through every earlier bar, so the series has no
   discontinuity at any roll. The most recent segment (since the last
   roll) is left untouched, so today's adjusted price still equals
   today's real tradable price. Ratio rather than additive (Panama):
   additive adjustment summed across ~40 rolls of MCL pushed
   early-history prices to roughly -$490 in testing — mathematically
   fine for a breakout signal (which only reads relative moves) but
   poisonous for anything downstream that assumes price is positive
   (this repo's position-sizing math, RiskLimits' notional checks).
4. Write ONE synthetic ``FuturesContract`` instrument (real contract
   specs — see ``FUTURES_SPECS`` below, each cross-checked against the
   product's well-known real tick dollar-value before trusting it) plus
   the *adjusted* bars to the catalog. The back-adjusted series stands
   in for a single perpetually-held position for backtesting purposes;
   it is not a real quote and shouldn't be used to size a real order
   against real margin.
5. Also writes a raw-vs-adjusted CSV per symbol so the adjustment can be
   visually checked (roll-day gaps must disappear) before any strategy
   is built on top of this data.

Usage:
    python runners/backfill_futures_continuous.py --symbols CL NG GC HG 6E 6J ZC ZN
    python runners/backfill_futures_continuous.py --symbols CL --start-date 2010-01-01
"""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pandas as pd
from dotenv import load_dotenv

load_dotenv()

import databento as db
from loguru import logger
from nautilus_trader.model.currencies import USD
from nautilus_trader.model.data import Bar, BarType
from nautilus_trader.model.enums import AssetClass
from nautilus_trader.model.identifiers import InstrumentId, Symbol, Venue
from nautilus_trader.model.instruments import FuturesContract
from nautilus_trader.model.objects import Price, Quantity
from nautilus_trader.persistence.catalog import ParquetDataCatalog

DATASET = "GLBX.MDP3"


@dataclass(frozen=True)
class FuturesSpec:
    multiplier: float  # dollars of P&L per 1.0 move in the *adjusted price series*
    price_precision: int
    exchange: str
    underlying: str


# Multiplier here is NOT always Databento's raw `unit_of_measure_qty` —
# ZC (corn, quoted in cents/bushel) and ZN (10Y note, quoted in % of par)
# need it scaled down; verified by cross-checking against each product's
# well-known real tick dollar-value (see conversation record / PR
# description): CL $10, NG $10, GC $10, HG $12.50, 6E $6.25, 6J $6.25,
# ZC $12.50, ZN $15.625 — all match with these multipliers.
FUTURES_SPECS: dict[str, FuturesSpec] = {
    "CL": FuturesSpec(multiplier=1_000, price_precision=2, exchange="XNYM", underlying="CL"),
    "NG": FuturesSpec(multiplier=10_000, price_precision=3, exchange="XNYM", underlying="NG"),
    "GC": FuturesSpec(multiplier=100, price_precision=1, exchange="XCEC", underlying="GC"),
    "HG": FuturesSpec(multiplier=25_000, price_precision=4, exchange="XCEC", underlying="HG"),
    "6E": FuturesSpec(multiplier=125_000, price_precision=5, exchange="XCME", underlying="6E"),
    "6J": FuturesSpec(multiplier=12_500_000, price_precision=7, exchange="XCME", underlying="6J"),
    "ZC": FuturesSpec(multiplier=50, price_precision=2, exchange="XCBT", underlying="ZC"),
    "ZN": FuturesSpec(multiplier=1_000, price_precision=6, exchange="XCBT", underlying="ZN"),
    "MCL": FuturesSpec(multiplier=100, price_precision=2, exchange="XNYM", underlying="CL"),
    # --- 25-market expansion (docs/trend_following_25market_preregistration.md) ---
    # All multipliers below cross-checked against each product's known
    # real tick dollar-value (min_price_increment x multiplier should
    # equal that figure) before trusting them — same cents-quoted-grain
    # and percent-of-par-note traps as ZC/ZN caught two of these
    # (ZS/ZW/LE quote in cents/lb or cents/bushel like corn; ZB/ZF/ZT
    # quote in % of par like ZN).
    "RB": FuturesSpec(multiplier=42_000, price_precision=4, exchange="XNYM", underlying="RB"),   # RBOB gasoline, tick $4.20
    "HO": FuturesSpec(multiplier=42_000, price_precision=4, exchange="XNYM", underlying="HO"),   # heating oil, tick $4.20
    "SI": FuturesSpec(multiplier=5_000, price_precision=3, exchange="XCEC", underlying="SI"),    # silver, tick $25.00
    "PL": FuturesSpec(multiplier=50, price_precision=2, exchange="XNYM", underlying="PL"),        # platinum, tick $5.00
    "ZS": FuturesSpec(multiplier=50, price_precision=2, exchange="XCBT", underlying="ZS"),        # soybeans (cents/bu), tick $12.50
    "ZW": FuturesSpec(multiplier=50, price_precision=2, exchange="XCBT", underlying="ZW"),        # wheat (cents/bu), tick $12.50
    "ZM": FuturesSpec(multiplier=100, price_precision=2, exchange="XCBT", underlying="ZM"),       # soybean meal ($/ton), tick $10.00
    "LE": FuturesSpec(multiplier=400, price_precision=3, exchange="XCME", underlying="LE"),       # live cattle (cents/lb), tick $10.00
    "ZB": FuturesSpec(multiplier=1_000, price_precision=5, exchange="XCBT", underlying="ZB"),     # 30Y bond (% of par), tick $31.25
    "ZF": FuturesSpec(multiplier=1_000, price_precision=7, exchange="XCBT", underlying="ZF"),     # 5Y note (% of par), tick $7.8125
    "ZT": FuturesSpec(multiplier=2_000, price_precision=8, exchange="XCBT", underlying="ZT"),     # 2Y note (% of par), tick $7.8125
    "6A": FuturesSpec(multiplier=100_000, price_precision=5, exchange="XCME", underlying="6A"),   # AUD, tick $5.00
    "6B": FuturesSpec(multiplier=62_500, price_precision=4, exchange="XCME", underlying="6B"),    # GBP, tick $6.25
    "6C": FuturesSpec(multiplier=100_000, price_precision=5, exchange="XCME", underlying="6C"),   # CAD, tick $5.00
    "6S": FuturesSpec(multiplier=125_000, price_precision=5, exchange="XCME", underlying="6S"),   # CHF, tick $6.25
    "RTY": FuturesSpec(multiplier=50, price_precision=2, exchange="XCME", underlying="RTY"),      # Russell 2000, tick $5.00
    "YM": FuturesSpec(multiplier=5, price_precision=0, exchange="XCBT", underlying="YM"),         # Dow, tick $5.00
    "NKD": FuturesSpec(multiplier=5, price_precision=0, exchange="XCME", underlying="NKD"),       # Nikkei 225/USD, tick $25.00
}


def fetch_continuous_bars(
    symbol: str, start_date: str, end_date: str, cache_dir: Path
) -> pd.DataFrame:
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / f"{symbol}_{start_date}_{end_date}.parquet"
    if cache_file.exists():
        logger.info(f"Reusing cached raw pull: {cache_file}")
        return pd.read_parquet(cache_file)

    client = db.Historical(os.environ["DATABENTO_API_KEY"])
    df = client.timeseries.get_range(
        dataset=DATASET,
        symbols=[symbol],
        schema="ohlcv-1d",
        start=start_date,
        end=end_date,
        stype_in="continuous",
        # stype_out left at its default (instrument_id): "raw_symbol" is
        # not a supported output for continuous symbols on this dataset
        # (confirmed via a 422 symbology_invalid_request from the API).
    ).to_df()
    df = df.sort_values("ts_event") if "ts_event" in df.columns else df.sort_index()
    df.to_parquet(cache_file)
    return df


def back_adjust(df: pd.DataFrame) -> pd.DataFrame:
    """Ratio (multiplicative) back-adjustment using instrument_id changes
    as roll markers — see module docstring."""
    df = df.reset_index(drop=False).rename(columns={df.index.name or "index": "ts_event"})
    is_roll = df["instrument_id"] != df["instrument_id"].shift(1)
    is_roll.iloc[0] = False
    roll_indices = df.index[is_roll].tolist()

    for col in ("open", "high", "low", "close"):
        df[f"adj_{col}"] = df[col].astype(float)

    # Processing most-recent-roll-first, each iteration multiplies every
    # row before that boundary by this boundary's local ratio. Rows that
    # sit before several roll boundaries get hit once per boundary,
    # which is exactly the correct compounding — no separate running
    # total needs to be tracked.
    for idx in reversed(roll_indices):
        ratio = float(df.loc[idx, "close"]) / float(df.loc[idx - 1, "close"])
        df.loc[: idx - 1, ["adj_open", "adj_high", "adj_low", "adj_close"]] *= ratio

    df["is_roll"] = is_roll
    return df


def build_instrument(symbol_root: str, spec: FuturesSpec, first_ts_ns: int) -> FuturesContract:
    instrument_id = InstrumentId(Symbol(symbol_root), Venue("GLBX"))
    return FuturesContract(
        instrument_id=instrument_id,
        raw_symbol=Symbol(symbol_root),
        asset_class=AssetClass.COMMODITY if symbol_root not in ("6E", "6J") else AssetClass.FX,
        currency=USD,
        price_precision=spec.price_precision,
        price_increment=Price(10 ** (-spec.price_precision), precision=spec.price_precision),
        multiplier=Quantity(spec.multiplier, precision=0),
        lot_size=Quantity(1, precision=0),
        underlying=spec.underlying,
        activation_ns=first_ts_ns,
        # Synthetic continuous instrument, not a real expiring contract —
        # push expiration far out so no expiry logic engages.
        expiration_ns=pd.Timestamp("2099-01-01", tz="UTC").value,
        ts_event=first_ts_ns,
        ts_init=first_ts_ns,
        exchange=spec.exchange,
    )


def build_bars(df: pd.DataFrame, instrument: FuturesContract, price_precision: int) -> list[Bar]:
    bar_type = BarType.from_str(f"{instrument.id}-1-DAY-LAST-EXTERNAL")
    bars = []
    for row in df.itertuples():
        ts_ns = int(pd.Timestamp(row.ts_event).value)
        open_, close = row.adj_open, row.adj_close
        # Same defensive envelope as the equity aggregation script: fold
        # open/close into high/low so a degraded-quality source day can't
        # produce an internally-inconsistent bar.
        high = max(row.adj_high, open_, close)
        low = min(row.adj_low, open_, close)
        bars.append(
            Bar(
                bar_type=bar_type,
                open=Price(round(open_, price_precision), precision=price_precision),
                high=Price(round(high, price_precision), precision=price_precision),
                low=Price(round(low, price_precision), precision=price_precision),
                close=Price(round(close, price_precision), precision=price_precision),
                volume=Quantity(int(row.volume), precision=0),
                ts_event=ts_ns,
                ts_init=ts_ns,
            )
        )
    return bars


def backfill_symbol(
    symbol_root: str,
    start_date: str,
    end_date: str,
    catalog_path: str,
    report_dir: Path,
    raw_cache_dir: Path,
) -> dict:
    spec = FUTURES_SPECS[symbol_root]
    continuous_symbol = f"{symbol_root}.v.0"

    logger.info(f"[{symbol_root}] Fetching continuous daily bars {start_date} to {end_date}")
    raw_df = fetch_continuous_bars(continuous_symbol, start_date, end_date, raw_cache_dir)
    if raw_df.empty:
        logger.warning(f"[{symbol_root}] No data returned — skipping")
        return {"symbol": symbol_root, "ok": False, "error": "no data"}

    logger.info(f"[{symbol_root}] Fetched {len(raw_df)} bars, {raw_df['instrument_id'].nunique()} contract segments")

    adjusted_df = back_adjust(raw_df)
    n_rolls = int(adjusted_df["is_roll"].sum())

    report_cols = ["ts_event", "instrument_id", "is_roll", "open", "close", "adj_open", "adj_close"]
    report_path = report_dir / f"{symbol_root}_roll_adjustment.csv"
    report_dir.mkdir(parents=True, exist_ok=True)
    adjusted_df[report_cols].to_csv(report_path, index=False)

    first_ts_ns = int(pd.Timestamp(adjusted_df.iloc[0]["ts_event"]).value)
    instrument = build_instrument(symbol_root, spec, first_ts_ns)
    bars = build_bars(adjusted_df, instrument, spec.price_precision)

    catalog = ParquetDataCatalog(catalog_path)
    catalog.write_data([instrument])
    catalog.write_data(bars)

    first_date = adjusted_df.iloc[0]["ts_event"]
    last_date = adjusted_df.iloc[-1]["ts_event"]
    logger.info(
        f"[{symbol_root}] Wrote {instrument.id}: {len(bars)} bars, {n_rolls} rolls, "
        f"{first_date} to {last_date}"
    )
    return {
        "symbol": symbol_root,
        "ok": True,
        "bars": len(bars),
        "rolls": n_rolls,
        "first_date": str(first_date),
        "last_date": str(last_date),
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Backfill back-adjusted continuous futures series")
    parser.add_argument("--symbols", nargs="+", default=list(FUTURES_SPECS.keys()))
    # GLBX.MDP3's available history starts 2010-06-06 (confirmed via a
    # 422 data_start_before_available_start hitting an earlier date).
    parser.add_argument("--start-date", default="2010-06-06")
    parser.add_argument("--end-date", default="2024-12-31")
    parser.add_argument("--catalog-path", default="./data/catalog")
    parser.add_argument("--report-dir", default="./data/futures_roll_reports")
    parser.add_argument("--raw-cache-dir", default="./data/databento_futures_raw")
    return parser.parse_args()


def main() -> int:
    args = parse_args()

    results = []
    for symbol_root in args.symbols:
        if symbol_root not in FUTURES_SPECS:
            logger.error(f"No FuturesSpec for {symbol_root} — skipping")
            results.append({"symbol": symbol_root, "ok": False, "error": "no spec"})
            continue
        try:
            result = backfill_symbol(
                symbol_root, args.start_date, args.end_date,
                args.catalog_path, Path(args.report_dir), Path(args.raw_cache_dir),
            )
        except Exception as e:
            logger.error(f"[{symbol_root}] Failed: {e}")
            result = {"symbol": symbol_root, "ok": False, "error": str(e)}
        results.append(result)

    print("\n" + "=" * 70)
    print("FUTURES BACKFILL SUMMARY")
    print("=" * 70)
    for r in results:
        if r["ok"]:
            print(f"{r['symbol']}: OK — {r['bars']} bars, {r['rolls']} rolls, {r['first_date']} to {r['last_date']}")
        else:
            print(f"{r['symbol']}: FAILED — {r.get('error')}")

    failed = [r for r in results if not r["ok"]]
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
