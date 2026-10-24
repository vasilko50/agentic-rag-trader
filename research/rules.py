"""Forecast rules for the research harness.

Every rule maps a market panel (``research/data.py``) to a raw daily
forecast series; ``scale_forecasts`` then puts raw forecasts on a common
scale (average absolute value 1, capped at +-2) and ``combine_forecasts``
blends several of them. Two invariants hold for all of it:

1. **Causal.** The value on date t uses only rows <= t. Positions are
   traded at the NEXT day's open (``research/engine.py``), so a forecast
   built from day t's close is never acted on at day t's prices.
2. **No fitted parameters.** Lookbacks/spans are fixed in the
   pre-registration documents; the only data-derived quantities are the
   forecast scalar and the forecast-diversification multiplier, and both
   are expanding-window estimates (each date sees only its past) pooled
   across markets.

``RULES`` is the closed vocabulary the LLM research assistant may
compose hypotheses from (``agentic/research_assistant.py``) — anything
outside it can't be expressed, so it can't be run.
"""

from __future__ import annotations

from typing import Callable

import numpy as np
import pandas as pd

TRADING_DAYS_PER_YEAR = 256


def price_vol(panel: pd.DataFrame, span: int = 35) -> pd.Series:
    """Daily volatility of the held contract's close-to-close return
    (EWMA std, fraction per day). Shared by sizing and carry."""
    return panel["ret"].ewm(span=span, min_periods=10).std()


def donchian_position(panel: pd.DataFrame, lookback: int) -> pd.Series:
    """Continuous Donchian: where the close sits inside the
    ``lookback``-day high/low channel, in [-0.5, +0.5], EWMA-smoothed
    over ``lookback / 4`` days. The channel includes today's bar — fine,
    since today's forecast is only traded tomorrow. +0.5 means "closed at
    the channel top", the continuous analogue of a long breakout."""
    hi = panel["adj_high"].rolling(lookback, min_periods=lookback).max()
    lo = panel["adj_low"].rolling(lookback, min_periods=lookback).min()
    width = (hi - lo).replace(0.0, np.nan)
    raw = (panel["adj_close"] - (hi + lo) / 2.0) / width
    return raw.ewm(span=max(2, lookback // 4), min_periods=1).mean()


def ewmac(panel: pd.DataFrame, fast: int, slow: int) -> pd.Series:
    """EWMA crossover in units of daily price volatility (adjusted-index
    units, so rolls don't create false crossings)."""
    if fast >= slow:
        raise ValueError(f"ewmac requires fast < slow, got {fast}/{slow}")
    close = panel["adj_close"]
    diff = close.ewm(span=fast, min_periods=slow).mean() - close.ewm(span=slow, min_periods=slow).mean()
    daily_price_vol = close * price_vol(panel)
    return diff / daily_price_vol.replace(0.0, np.nan)


def carry(panel: pd.DataFrame, smooth_span: int = 90) -> pd.Series:
    """Annualized roll yield between the held and the next contract,
    divided by annualized volatility (a Sharpe-like carry), smoothed.

    ``ln(front / next) * 12 / months_apart``: positive when the curve is
    in backwardation (a long position rolls up the curve), negative in
    contango. Days without a usable second contract (just after a roll,
    or a missing bar) carry the last reading forward for up to 5 rows
    before going NaN, rather than inventing one.
    """
    months_apart = panel["next_month_idx"] - panel["month_idx"]
    roll_yield = np.log(panel["close"] / panel["next_close"]) * 12.0 / months_apart
    ann_vol = price_vol(panel) * np.sqrt(TRADING_DAYS_PER_YEAR)
    raw = (roll_yield / ann_vol.replace(0.0, np.nan)).ffill(limit=5)
    return raw.ewm(span=smooth_span, min_periods=20, ignore_na=True).mean().where(raw.notna())


RuleFn = Callable[..., pd.Series]

# Closed vocabulary: rule type -> (function, allowed parameter ranges).
# The research assistant's hypothesis validator enforces these ranges.
RULES: dict[str, tuple[RuleFn, dict[str, tuple[int, int]]]] = {
    "donchian_position": (donchian_position, {"lookback": (10, 300)}),
    "ewmac": (ewmac, {"fast": (2, 128), "slow": (8, 512)}),
    "carry": (carry, {"smooth_span": (20, 250)}),
}


def raw_forecast(panels: dict[str, pd.DataFrame], rule: str, **params) -> pd.DataFrame:
    """One rule applied to every market -> DataFrame (date x market)."""
    if rule not in RULES:
        raise KeyError(f"Unknown rule {rule!r}; allowed: {sorted(RULES)}")
    fn, _ = RULES[rule]
    return pd.DataFrame({root: fn(panel, **params) for root, panel in panels.items()})


def scale_forecasts(
    raw: pd.DataFrame,
    target_abs: float = 1.0,
    cap: float = 2.0,
    min_obs: int = 26 * 125,
) -> pd.DataFrame:
    """Scale so the average |forecast| is ``target_abs``, using a scalar
    estimated on an expanding window pooled across all markets (date t
    sees only dates <= t). NaN until ``min_obs`` pooled observations
    exist (default: ~half a year across 26 markets) — no position is
    ever sized off a scalar estimated from a handful of points."""
    abs_vals = raw.abs()
    cum_sum = abs_vals.sum(axis=1, min_count=1).fillna(0.0).cumsum()
    cum_cnt = abs_vals.notna().sum(axis=1).cumsum()
    scalar = (target_abs / (cum_sum / cum_cnt)).where(cum_cnt >= min_obs)
    return raw.mul(scalar, axis=0).clip(-cap, cap)


def _expanding_pooled_corr(a: pd.DataFrame, b: pd.DataFrame) -> pd.Series:
    """Expanding correlation between two forecast panels, pooled over
    markets (each (date, market) pair where both exist is one sample)."""
    both = a.notna() & b.notna()
    x = a.where(both)
    y = b.where(both)
    n = both.sum(axis=1).cumsum()
    sx = x.sum(axis=1).cumsum()
    sy = y.sum(axis=1).cumsum()
    sxx = (x * x).sum(axis=1).cumsum()
    syy = (y * y).sum(axis=1).cumsum()
    sxy = (x * y).sum(axis=1).cumsum()
    cov = sxy / n - (sx / n) * (sy / n)
    var_x = sxx / n - (sx / n) ** 2
    var_y = syy / n - (sy / n) ** 2
    return cov / np.sqrt(var_x * var_y)


def combine_forecasts(
    scaled: list[pd.DataFrame],
    weights: list[float],
    cap: float = 2.0,
    fdm_cap: float = 2.5,
) -> tuple[pd.DataFrame, pd.Series]:
    """Weighted blend of already-scaled forecasts, times a forecast
    diversification multiplier ``1 / sqrt(w' C w)`` (C: expanding pooled
    correlation between the rules, floored at 0, so averaging imperfectly
    correlated rules doesn't shrink the blend's average size). Where a
    rule is NaN for a market/date, the remaining weights are renormalized
    rather than treating the missing rule as a zero forecast.

    Returns ``(combined, fdm)``.
    """
    if len(scaled) != len(weights):
        raise ValueError("one weight per forecast")
    w = np.asarray(weights, dtype=float)
    if np.any(w < 0) or not np.isclose(w.sum(), 1.0):
        raise ValueError(f"weights must be non-negative and sum to 1, got {weights}")

    index = scaled[0].index
    for f in scaled[1:]:
        index = index.union(f.index)
    columns = scaled[0].columns
    aligned = [f.reindex(index=index, columns=columns) for f in scaled]

    k = len(aligned)
    if k == 1:
        fdm = pd.Series(1.0, index=index)
    else:
        corr = {}
        for i in range(k):
            for j in range(i + 1, k):
                corr[(i, j)] = _expanding_pooled_corr(aligned[i], aligned[j]).clip(lower=0.0)
        quad = pd.Series(0.0, index=index)
        for i in range(k):
            quad += w[i] ** 2
            for j in range(i + 1, k):
                quad += 2 * w[i] * w[j] * corr[(i, j)].fillna(1.0)
        fdm = (1.0 / np.sqrt(quad)).clip(upper=fdm_cap)

    num = pd.DataFrame(0.0, index=index, columns=columns)
    den = pd.DataFrame(0.0, index=index, columns=columns)
    for wi, f in zip(w, aligned):
        present = f.notna()
        num += f.fillna(0.0) * wi
        den += present * wi
    blended = (num / den.where(den > 0)).mul(fdm, axis=0)
    return blended.clip(-cap, cap), fdm
