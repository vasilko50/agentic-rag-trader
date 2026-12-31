"""Intraday candles for the candlestick study, built from 1-minute bars.

- **Session-anchored.** CME metals trade 18:00-17:00 New York time, so
  bars are counted from 18:00 ET (DST-aware): the 4-hour candles start
  at 18, 22, 02, 06, 10 and 14 ET (the last one is 3 hours long). A
  Sunday-evening bar belongs to Monday's session, as on any chart.
- **Roll-adjusted before resampling.** The continuous front contract
  changes at 00:00 UTC, in the middle of a session. Each segment is
  scaled by outgoing/incoming close of the day before (the incoming
  contract's from the cached daily ``v.1`` pull), so a roll doesn't
  draw a fake gap. The adjustment is forward-built: later rolls never
  change earlier rows. If the incoming close is unknown, the roll gap is
  dropped (last outgoing close vs first incoming open) and counted in
  ``attrs["roll_fallbacks"]``.
- Bars are labelled by their START in UTC; ``end`` is the last minute's
  close time, i.e. the earliest moment the candle is known.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from research.data import MAIN_PERIOD, RAW_DIR

INTRADAY_DIR = Path("./data/databento_intraday_raw")
TIMEFRAMES = {"15m": "15min", "1h": "1h", "4h": "4h"}
SESSION_TZ = "America/New_York"
# 18:00 ET + 6h = 00:00 of the trading date.
SESSION_SHIFT = pd.Timedelta(hours=6)


def minute_path(root: str, period: tuple[str, str] = MAIN_PERIOD) -> Path:
    return INTRADAY_DIR / f"{root}.v.0_ohlcv-1m_{period[0]}_{period[1]}.parquet"


def roll_adjust(minutes: pd.DataFrame, second_daily: pd.DataFrame) -> pd.DataFrame:
    """Scale prices so contract changes leave no artificial gap.
    ``second_daily``: daily bars of ``v.1`` (instrument_id, close)."""
    ids = minutes["instrument_id"].to_numpy()
    starts = np.flatnonzero(ids[1:] != ids[:-1]) + 1
    factor = np.ones(len(minutes))
    level, fallbacks = 1.0, 0
    close, open_ = minutes["close"].to_numpy(), minutes["open"].to_numpy()
    for i, pos in enumerate(starts):
        day = minutes.index[pos].normalize()
        prior = second_daily[(second_daily.index < day) & (second_daily.index >= day - pd.Timedelta(days=5))]
        prior = prior[prior["instrument_id"] == ids[pos]]
        # Only comparable if v.1 printed on the outgoing contract's last day.
        if len(prior) and prior.index[-1].normalize() == minutes.index[pos - 1].normalize():
            incoming = float(prior["close"].iloc[-1])
        else:
            incoming = open_[pos]
            fallbacks += 1
        level *= close[pos - 1] / incoming
        end = starts[i + 1] if i + 1 < len(starts) else len(minutes)
        factor[pos:end] = level
    out = minutes.copy()
    for col in ("open", "high", "low", "close"):
        out[col] = out[col] * factor
    out.attrs.update(rolls=len(starts), roll_fallbacks=fallbacks)
    return out


def resample(minutes: pd.DataFrame, timeframe: str) -> pd.DataFrame:
    """Session-anchored OHLCV candles; empty intervals produce no bar."""
    session_time = minutes.index.tz_convert(SESSION_TZ).tz_localize(None) + SESSION_SHIFT
    keys = session_time.floor(TIMEFRAMES[timeframe])
    stamps = minutes.index.to_series()
    frame = minutes.assign(_start=stamps, _end=stamps + pd.Timedelta(minutes=1))
    bars = frame.groupby(np.asarray(keys)).agg(
        start=("_start", "first"), end=("_end", "last"),
        open=("open", "first"), high=("high", "max"), low=("low", "min"),
        close=("close", "last"), volume=("volume", "sum"),
    )
    bars["session"] = bars.index.normalize()
    return bars.set_index("start").sort_index()


def load_minutes(root: str, raw_dir: Path = RAW_DIR) -> pd.DataFrame:
    """Main-period (2010-2024) roll-adjusted minutes; has no way to read
    the holdout."""
    minutes = pd.read_parquet(minute_path(root)).sort_index()
    second = pd.read_parquet(raw_dir / f"{root}.v.1_{MAIN_PERIOD[0]}_{MAIN_PERIOD[1]}.parquet").sort_index()
    return roll_adjust(minutes, second)


def load_candles(root: str, timeframe: str, raw_dir: Path = RAW_DIR) -> pd.DataFrame:
    """Candles made of :func:`load_minutes`."""
    adjusted = load_minutes(root, raw_dir)
    bars = resample(adjusted, timeframe)
    bars.attrs.update(adjusted.attrs)
    return bars
