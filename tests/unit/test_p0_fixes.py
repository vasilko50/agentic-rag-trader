"""One regression test per bug found by the P0 audit (fix ids as in
docs/research/audit). Each of them failed before its fix."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal as D

import numpy as np
import pandas as pd
import pytest

from research.engine import PortfolioConfig, simulate


def _panel(index, close, seed=0):
    close = np.asarray(close, float)
    prev = np.r_[np.nan, close[:-1]]
    df = pd.DataFrame({"open": np.r_[close[0], close[:-1]], "close": close, "prev_close_held": prev}, index=index)
    df["high"], df["low"] = df[["open", "close"]].max(axis=1) * 1.002, df[["open", "close"]].min(axis=1) * 0.998
    df["ret"], df["roll"], df["roll_fallback"] = df["close"] / df["prev_close_held"] - 1, False, False
    df["notional"] = df["close"] * 100
    return df


def test_fix01_position_survives_the_markets_own_holiday():
    """GC is closed on one day on which CL trades: the GC position must
    simply carry over, with no trade at GC's next open."""
    rng = np.random.default_rng(3)
    days = pd.bdate_range("2010-01-04", periods=700)
    gc = _panel(days, 1500 * np.exp(np.cumsum(rng.normal(0, .01, 700))))
    cl = _panel(days, 70 * np.exp(np.cumsum(rng.normal(0, .02, 700))))
    cl["notional"] = cl["close"] * 1000
    holiday = days[600]
    gc = gc.drop(holiday)
    forecasts = pd.DataFrame({"GC": pd.Series(1.0, gc.index), "CL": pd.Series(1.0, cl.index)})
    res = simulate({"GC": gc, "CL": cl}, forecasts, PortfolioConfig(trade_start="2011-07-01", buffer_frac=0.5))
    before, after = res.positions["GC"].loc[days[599]], res.positions["GC"].loc[days[601]]
    assert before > 0
    assert after > 0 and abs(after - before) <= 0.6 * before


def test_fix01_a_missing_forecast_on_a_trading_day_still_means_no_position():
    days = pd.bdate_range("2010-01-04", periods=700)
    rng = np.random.default_rng(4)
    gc = _panel(days, 1500 * np.exp(np.cumsum(rng.normal(0, .01, 700))))
    fc = pd.Series(1.0, days)
    fc.iloc[650:] = np.nan
    res = simulate({"GC": gc}, pd.DataFrame({"GC": fc}), PortfolioConfig(trade_start="2011-07-01"))
    assert res.positions["GC"].iloc[650] > 0 and (res.positions["GC"].iloc[651:] == 0).all()
