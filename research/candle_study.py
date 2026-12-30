"""Does "use whichever candlestick pattern is working" make money?

Two parts, both specified in a pre-registration (kind ``candles``):

1. **Event study** - what follows each pattern, on average, compared
   with what gold did anyway in the same calendar year. Descriptive.
2. **Walk-forward selector** - the tradable version of the idea and the
   part that passes or fails. On 1 January each pattern is switched on
   for the year if its OWN past trades, all closed before that date,
   were profitable on average after costs. Nothing from the year being
   traded is used to choose.

Execution: a pattern is known at its last candle's close; the trade is
entered at the next candle's open and closed ``hold_bars`` candles later
at the open. One position at a time, one contract; signals while in a
position are ignored; opposite signals on one candle cancel out.

Costs are constants on purpose - a spec can't assume cheaper trading.
They are those of the 1-ounce contract (COMEX 1OZ), the size a ~$1,000
account can hold, expressed as a fraction of a $4,000 notional: per side
$0.15 IBKR commission + $0.50 exchange + $0.01 regulatory fee + one
$0.25 tick of slippage. The signals come from GC, the liquid contract.
"""

from __future__ import annotations

from dataclasses import dataclass
from statistics import NormalDist
from typing import Any

import numpy as np
import pandas as pd

from research.candles import PATTERNS, detect
from research.intraday import SESSION_SHIFT, SESSION_TZ
from research.metrics import sharpe

NOTIONAL_USD = 4_000.0
CAPITAL_USD = 1_000.0
COST_PER_SIDE = (0.15 + 0.50 + 0.01 + 0.25) / NOTIONAL_USD


@dataclass(frozen=True)
class StudyConfig:
    patterns: tuple[str, ...]
    hold_bars: int = 4
    min_history: int = 30
    first_year: int = 2013
    placebo_runs: int = 1000
    seed: int = 20261230
    cost_multiplier: float = 1.0

    @property
    def side_cost(self) -> float:
        return COST_PER_SIDE * self.cost_multiplier


class Market:
    """Bars reduced to the arrays the study needs."""

    def __init__(self, bars: pd.DataFrame, hold_bars: int) -> None:
        self.n = len(bars)
        self.open = bars["open"].to_numpy(float)
        # Move from this bar's open to the next one's; the last bar has
        # no next open and is marked to its close.
        nxt = np.r_[self.open[1:], bars["close"].iloc[-1]]
        self.bar_return = nxt / self.open - 1.0
        self.sessions = pd.DatetimeIndex(bars["session"])
        self.year = self.sessions.year.to_numpy()
        # Signal at i -> in at open i+1, out at open i+1+hold.
        self.entry = np.arange(self.n) + 1
        self.exit = self.entry + hold_bars
        self.tradable = self.exit < self.n
        self.forward = np.full(self.n, np.nan)
        ok = np.flatnonzero(self.tradable)
        self.forward[ok] = self.open[self.exit[ok]] / self.open[self.entry[ok]] - 1.0
        self.exit_year = np.full(self.n, 9999)
        self.exit_year[ok] = self.year[self.exit[ok]]
        # (session number, hour slot) grid, for the placebo.
        self.session_no = pd.factorize(self.sessions)[0]
        local = bars.index.tz_convert(SESSION_TZ).tz_localize(None) + SESSION_SHIFT
        self.slot = np.asarray(local.hour * 60 + local.minute) // 15
        self.grid = np.full((self.session_no[-1] + 1, 96), -1)
        self.grid[self.session_no, self.slot] = np.arange(self.n)

    def shifted(self, idx: np.ndarray, k: int) -> np.ndarray:
        """The same signals ``k`` sessions later (wrapping around), at
        the same time of day; dropped where no such bar exists."""
        sessions = (self.session_no[idx] + k) % len(self.grid)
        moved = self.grid[sessions, self.slot[idx]]
        return np.sort(moved[moved >= 0])


def signal_index(bars: pd.DataFrame, patterns: tuple[str, ...]) -> dict[str, np.ndarray]:
    hits = detect(bars)
    return {p: np.flatnonzero(hits[p].to_numpy()) for p in patterns}


def event_study(bars: pd.DataFrame, cfg: StudyConfig) -> pd.DataFrame:
    """Per pattern: mean move in the pattern's direction, that move minus
    the year's average move, and a one-sided p-value for the latter
    being positive (week-clustered, then Holm-corrected)."""
    market = Market(bars, cfg.hold_bars)
    signals = signal_index(bars, cfg.patterns)
    drift = pd.Series(market.forward).groupby(market.year).transform("mean").to_numpy()
    monday = market.sessions - pd.to_timedelta(market.sessions.dayofweek, unit="D")
    week = pd.factorize(monday)[0]
    rows = {}
    for name, idx in signals.items():
        idx = idx[market.tradable[idx]]
        sign = PATTERNS[name].direction
        gross = sign * market.forward[idx]
        excess = gross - sign * drift[idx]
        sums = pd.Series(excess - excess.mean()).groupby(week[idx]).sum()
        g = len(sums)
        se = np.sqrt((sums ** 2).sum() * g / (g - 1)) / len(idx) if g > 1 else np.nan
        t = excess.mean() / se if se and se > 0 else np.nan
        rows[name] = {
            "n": len(idx), "gross": gross.mean(), "net": gross.mean() - 2 * cfg.side_cost,
            "excess": excess.mean(), "t": t, "hit_rate": (gross > 0).mean(),
            "p": 1 - NormalDist().cdf(t) if np.isfinite(t) else 1.0,
        }
    table = pd.DataFrame(rows).T
    order = table["p"].sort_values().index
    stepped = [(len(order) - i) * table.at[name, "p"] for i, name in enumerate(order)]
    table["p_holm"] = pd.Series(np.minimum(np.maximum.accumulate(stepped), 1.0), index=order)
    return table


def select(market: Market, signals: dict[str, np.ndarray], cfg: StudyConfig) -> dict[int, list[str]]:
    """year -> patterns switched on, judged on trades closed before it."""
    last_year = int(market.year[-1])
    active: dict[int, list[str]] = {}
    for year in range(cfg.first_year, last_year + 1):
        active[year] = []
        for name, idx in signals.items():
            past = idx[market.exit_year[idx] < year]
            if len(past) < cfg.min_history:
                continue
            net = PATTERNS[name].direction * market.forward[past].mean() - 2 * cfg.side_cost
            if net > 0:
                active[year].append(name)
    return active


def trade(market: Market, signals: dict[str, np.ndarray], active: dict[int, list[str]],
          cfg: StudyConfig) -> tuple[np.ndarray, np.ndarray]:
    """(signal bars that became trades, their directions)."""
    bullish = np.zeros(market.n, dtype=bool)
    bearish = np.zeros(market.n, dtype=bool)
    for name, idx in signals.items():
        years_on = [y for y, names in active.items() if name in names]
        if years_on:
            on = idx[np.isin(market.year[idx], years_on)]
            (bullish if PATTERNS[name].direction > 0 else bearish)[on] = True
    candidates = np.flatnonzero((bullish ^ bearish) & market.tradable)
    taken, free_from = [], 0
    for i in candidates.tolist():
        # The close of bar i is the open of bar i+1: a position leaving
        # at that open is already out of the way.
        if i + 1 >= free_from:
            taken.append(i)
            free_from = i + 1 + cfg.hold_bars
    at = np.asarray(taken, dtype=int)
    return at, np.where(bullish[at], 1, -1) if len(at) else np.empty(0, dtype=int)


def daily_returns(market: Market, at: np.ndarray, side: np.ndarray, cfg: StudyConfig) -> pd.Series:
    """Per-session P&L of one contract as a fraction of its notional,
    marked bar by bar, costs booked when paid. Sessions without a
    position are zeros."""
    position = np.zeros(market.n)
    for k in range(cfg.hold_bars):
        position[market.entry[at] + k] = side
    pnl = position * market.bar_return
    np.subtract.at(pnl, market.entry[at], cfg.side_cost)
    # Out at the open of the exit bar = the end of the bar before it.
    np.subtract.at(pnl, market.exit[at] - 1, cfg.side_cost)
    daily = pd.Series(pnl).groupby(market.session_no).sum()
    daily.index = market.sessions.unique()
    return daily[daily.index.year >= cfg.first_year]


def placebo_sharpes(market: Market, signals: dict[str, np.ndarray], cfg: StudyConfig) -> np.ndarray:
    """The whole procedure - yearly selection included - on signals moved
    by a random number of sessions. Keeps how often, at what hour and in
    what clusters the patterns fire; destroys only their link to what
    price did next."""
    rng = np.random.default_rng(cfg.seed)
    out = np.empty(cfg.placebo_runs)
    for i, k in enumerate(rng.integers(20, len(market.grid) - 20, cfg.placebo_runs)):
        fake = {name: market.shifted(idx, int(k)) for name, idx in signals.items()}
        at, side = trade(market, fake, select(market, fake, cfg), cfg)
        s = sharpe(daily_returns(market, at, side, cfg))
        out[i] = 0.0 if np.isnan(s) else s
    return out


def run_study(bars: pd.DataFrame, cfg: StudyConfig, placebo: bool = True) -> dict[str, Any]:
    market = Market(bars, cfg.hold_bars)
    signals = signal_index(bars, cfg.patterns)
    active = select(market, signals, cfg)
    at, side = trade(market, signals, active, cfg)
    unlevered = daily_returns(market, at, side, cfg)
    # One contract on the user's account, never compounded up.
    returns = unlevered * NOTIONAL_USD / CAPITAL_USD
    result = {
        "returns": returns,
        "equity": 1.0 + returns.cumsum(),
        "active": active,
        "trades": pd.DataFrame({
            "signal_bar": bars.index[at], "side": side,
            "net": side * market.forward[at] - 2 * cfg.side_cost,
        }),
    }
    if placebo:
        real = sharpe(returns)
        fakes = placebo_sharpes(market, signals, cfg)
        result["placebo_sharpes"] = fakes
        result["placebo_p"] = float((1 + (fakes >= real).sum()) / (1 + len(fakes))) if np.isfinite(real) else 1.0
    return result
