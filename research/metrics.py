"""Performance metrics for the research harness, plus the pass/fail
evaluation every pre-registered test reads off.

Two definitions differ deliberately from earlier work in this repo:

- **Walk-forward window P&L is mark-to-market equity change inside the
  window**, not the sum of trades by *open* date. The open-date version
  produced the "-140% of capital" 2022-2024 figure that commit 83c48f3
  had to retract; a window's P&L here is exactly what the account
  gained or lost between the window's first and last day.
- **Concentration is per-market net P&L over the period** (positive
  markets only in the denominator), because a continuous-position
  system has no discrete "trades" to sum winners over. It answers the
  same question as the 25-market pre-registration's criterion 2: does
  one market carry the result?
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import NormalDist

import numpy as np
import pandas as pd

# The same five non-overlapping windows used by
# runners/run_25market_walkforward.py — kept identical so results are
# comparable with that pre-registered test.
WALK_FORWARD_WINDOWS: list[tuple[str, str]] = [
    ("2010-06-07", "2013-06-07"),
    ("2013-06-07", "2016-06-07"),
    ("2016-06-07", "2019-06-07"),
    ("2019-06-07", "2022-06-07"),
    ("2022-06-07", "2024-12-30"),
]


def periods_per_year(returns: pd.Series) -> float:
    span_years = (returns.index[-1] - returns.index[0]).days / 365.25
    return len(returns) / span_years if span_years > 0 else float("nan")


def sharpe(returns: pd.Series) -> float:
    r = returns.dropna()
    if len(r) < 2 or r.std() == 0:
        return float("nan")
    return float(r.mean() / r.std() * math.sqrt(periods_per_year(r)))


def annual_vol(returns: pd.Series) -> float:
    r = returns.dropna()
    return float(r.std() * math.sqrt(periods_per_year(r)))


def cagr(equity: pd.Series) -> float:
    years = (equity.index[-1] - equity.index[0]).days / 365.25
    if years <= 0 or equity.iloc[0] <= 0 or equity.iloc[-1] <= 0:
        return float("nan")
    return float((equity.iloc[-1] / equity.iloc[0]) ** (1 / years) - 1)


def max_drawdown(equity: pd.Series) -> float:
    """Most negative peak-to-trough decline, as a fraction (e.g. -0.52)."""
    return float((equity / equity.cummax() - 1.0).min())


def window_pnl(equity: pd.Series, windows: list[tuple[str, str]] = WALK_FORWARD_WINDOWS) -> list[dict]:
    """Mark-to-market equity change inside each window: equity at the
    last row on or before the window END minus equity at the last row on
    or before its START (or the first row, if the series starts later).
    Consecutive windows share a boundary date; that day belongs to the
    earlier one only, so the windows add up to the whole."""
    out = []
    for start, end in windows:
        s, e = pd.Timestamp(start), pd.Timestamp(end)
        before = equity[equity.index <= s]
        inside = equity[(equity.index > s) & (equity.index <= e)]
        if inside.empty:
            out.append({"start": start, "end": end, "pnl": float("nan"), "return": float("nan")})
            continue
        base = before.iloc[-1] if not before.empty else inside.iloc[0]
        pnl = float(inside.iloc[-1] - base)
        out.append({"start": start, "end": end, "pnl": pnl, "return": pnl / base if base else float("nan")})
    return out


def fills_mark_to_market(fills: pd.DataFrame, closes: dict[str, pd.Series], multipliers: dict[str, float]) -> pd.Series:
    """Cumulative P&L of a list of fills, open positions valued at each
    day's close. ``fills``: symbol, time, qty (signed), price, fee."""
    parts = []
    for symbol, g in fills.groupby("symbol"):
        close, m = closes[symbol].sort_index(), multipliers[symbol]
        cash = (-g["qty"] * g["price"] * m - g["fee"]).groupby(g["time"]).sum()
        held = g["qty"].groupby(g["time"]).sum()
        assert cash.index.isin(close.index).all(), f"{symbol}: a fill on a day without a close"
        parts.append(cash.reindex(close.index, fill_value=0.0).cumsum()
                     + held.reindex(close.index, fill_value=0.0).cumsum() * close * m)
    return pd.concat(parts, axis=1).sort_index().ffill().fillna(0.0).sum(axis=1)


def concentration(pnl_by_market: pd.DataFrame) -> dict:
    totals = pnl_by_market.sum()
    positive = totals[totals > 0]
    if positive.empty:
        return {"max_share": float("nan"), "max_market": None, "totals": totals.to_dict()}
    shares = positive / positive.sum()
    return {
        "max_share": float(shares.max()),
        "max_market": str(shares.idxmax()),
        "totals": {k: float(v) for k, v in totals.items()},
    }


def deflated_sharpe(
    returns: pd.Series,
    n_trials: int,
    trial_sharpe_std_annual: float,
) -> float:
    """Deflated Sharpe ratio (Bailey & Lopez de Prado, 2014): the
    probability that the true Sharpe is above zero AFTER accounting for
    having picked the best of ``n_trials`` attempts, plus the return
    series' skew and fat tails. Computed in per-period units.

    ``trial_sharpe_std_annual``: standard deviation of the annualized
    Sharpe ratios across all trials run on this data (the research
    ledger keeps them). With one trial the expected-max term vanishes
    and this reduces to the probabilistic Sharpe ratio vs. zero.
    """
    r = returns.dropna()
    t = len(r)
    if t < 30 or r.std() == 0:
        return float("nan")
    ppy = periods_per_year(r)
    sr = r.mean() / r.std()
    skew = float(r.skew())
    kurt = float(r.kurt()) + 3.0  # pandas reports excess kurtosis
    nd = NormalDist()
    if n_trials > 1:
        gamma = 0.5772156649
        sd = trial_sharpe_std_annual / math.sqrt(ppy)
        sr0 = sd * ((1 - gamma) * nd.inv_cdf(1 - 1 / n_trials) + gamma * nd.inv_cdf(1 - 1 / (n_trials * math.e)))
    else:
        sr0 = 0.0
    denom = math.sqrt(max(1e-12, 1 - skew * sr + (kurt - 1) / 4 * sr ** 2))
    return float(nd.cdf((sr - sr0) * math.sqrt(t - 1) / denom))


def summarize(equity: pd.Series, returns: pd.Series, pnl_by_market: pd.DataFrame | None = None,
              start: str | None = None, end: str | None = None, base: float | None = None) -> dict:
    """Headline numbers over [start, end] (inclusive). ``base``: equity
    before the first row; without it the first day's P&L is missing from
    the total return and CAGR."""
    s = pd.Timestamp(start) if start else equity.index[0]
    e = pd.Timestamp(end) if end else equity.index[-1]
    eq = equity[(equity.index >= s) & (equity.index <= e)]
    rt = returns[(returns.index >= s) & (returns.index <= e)]
    out = {
        "start": str(eq.index[0].date()),
        "end": str(eq.index[-1].date()),
        "sharpe": sharpe(rt),
        "cagr": cagr(eq if base is None else pd.concat([pd.Series([base], eq.index[:1]), eq.iloc[1:]])),
        "annual_vol": annual_vol(rt),
        "max_drawdown": max_drawdown(eq),
        "total_return": float(eq.iloc[-1] / (base or eq.iloc[0]) - 1.0),
        "skew": float(rt.skew()),
        "worst_day": float(rt.min()),
    }
    if pnl_by_market is not None:
        pm = pnl_by_market[(pnl_by_market.index >= s) & (pnl_by_market.index <= e)]
        out["concentration"] = concentration(pm)
    return out


@dataclass(frozen=True)
class Criterion:
    metric: str        # sharpe | max_drawdown | windows_positive | max_market_share | ...
    op: str            # ">", ">=", "<", "<="
    value: float
    label: str = ""

    def check(self, actual: float) -> bool:
        if actual is None or (isinstance(actual, float) and math.isnan(actual)):
            return False
        return {
            ">": actual > self.value,
            ">=": actual >= self.value,
            "<": actual < self.value,
            "<=": actual <= self.value,
        }[self.op]


def criterion_values(summary: dict, windows: list[dict]) -> dict[str, float]:
    """The flat metric namespace criteria are written against."""
    return {
        "sharpe": summary["sharpe"],
        "cagr": summary["cagr"],
        "annual_vol": summary["annual_vol"],
        "max_drawdown": summary["max_drawdown"],
        "max_drawdown_abs": abs(summary["max_drawdown"]),
        "windows_positive": float(sum(1 for w in windows if w["pnl"] > 0)),
        "max_market_share": summary.get("concentration", {}).get("max_share", float("nan")),
    }


def evaluate(criteria: list[Criterion], summary: dict, windows: list[dict],
             extra: dict[str, float] | None = None) -> tuple[bool, list[dict]]:
    values = {**criterion_values(summary, windows), **(extra or {})}
    rows = []
    for c in criteria:
        actual = values.get(c.metric, float("nan"))
        rows.append({"criterion": c.label or f"{c.metric} {c.op} {c.value}", "actual": actual, "passed": c.check(actual)})
    return all(r["passed"] for r in rows), rows


def correlation(a: pd.Series, b: pd.Series) -> float:
    joined = pd.concat([a, b], axis=1).dropna()
    return float(joined.corr().iloc[0, 1]) if len(joined) > 2 else float("nan")


def monthly_returns(returns: pd.Series) -> pd.Series:
    return (1 + returns.fillna(0.0)).groupby(returns.index.to_period("M")).prod() - 1


def yearly_returns(returns: pd.Series) -> pd.Series:
    return (1 + returns.fillna(0.0)).groupby(returns.index.year).prod() - 1


def format_pct(x: float) -> str:
    return "n/a" if x is None or (isinstance(x, float) and np.isnan(x)) else f"{x * 100:.1f}%"
