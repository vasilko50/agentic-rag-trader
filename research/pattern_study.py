"""Do the course's chart patterns make money, traded as it teaches?

Specified in a pre-registration of kind ``chart_patterns``. Signals come
from ``research.chart_patterns``; this module only trades them:

- In at the open of the candle after the breakout candle, unless that
  open is already beyond the stop.
- Stop where the course puts it. Target: the pattern's height, measured
  from the entry (or, as a reported variant, from the broken line).
- Out at the open once ``time_limit`` times the pattern's own length has
  passed.
- Everything inside a candle is decided on 1-minute bars. Within one
  minute the stop counts first; a gap through it fills at the open.
- One position at a time over all timeframes. Opposite signals at the
  same moment cancel; of several in one direction the pattern that began
  first is traded (then the lower chapter).
- No trade when the contract is dying: median relative volume of the
  last ``activity_bars`` candles below ``min_activity``.

Costs and account are those of the candle study, plus one round trip for
each contract roll a position is held through.

The placebo moves all signals by the same random number of sessions, to
the same time of day, and scales stop and target to the average range
there. Everything else is the identical code path.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from research.candle_study import CAPITAL_USD, COST_PER_SIDE, NOTIONAL_USD
from research.chart_patterns import PATTERNS, average_range, find_patterns, relative_volume
from research.intraday import SESSION_SHIFT, SESSION_TZ, TIMEFRAMES
from research.metrics import sharpe

STOP, TARGET, TIME = "stop", "target", "time"


@dataclass(frozen=True)
class PatternConfig:
    chapters: tuple[int, ...]
    timeframes: tuple[str, ...]
    time_limit: float = 3.0
    min_activity: float = 0.10
    activity_bars: int = 10
    placebo_runs: int = 1000
    seed: int = 20261231
    cost_multiplier: float = 1.0
    target_from: str = "entry"      # or "line"

    @property
    def side_cost(self) -> float:
        return COST_PER_SIDE * self.cost_multiplier


class Frame:
    """One timeframe's candles, tied to the minutes they are made of."""

    def __init__(self, bars: pd.DataFrame, minutes: pd.DatetimeIndex, sessions: pd.DatetimeIndex,
                 timeframe: str, cfg: PatternConfig) -> None:
        self.bars, self.n = bars, len(bars)
        self.first_minute = minutes.searchsorted(bars.index)
        self.close = bars["close"].to_numpy(float)
        self.range = average_range(bars) / self.close
        activity = relative_volume(bars).rolling(cfg.activity_bars).median().to_numpy()
        self.dying = activity < cfg.min_activity    # unknown (nan) is not dying
        self.session_no = sessions.get_indexer(pd.DatetimeIndex(bars["session"]))
        local = bars.index.tz_convert(SESSION_TZ).tz_localize(None) + SESSION_SHIFT
        opened = local.floor(TIMEFRAMES[timeframe])
        self.slot = np.asarray(opened.hour * 60 + opened.minute) // 15
        self.grid = np.full((len(sessions), 96), -1)
        self.grid[self.session_no, self.slot] = np.arange(self.n)


class Market:
    def __init__(self, minutes: pd.DataFrame, candles: dict[str, pd.DataFrame], cfg: PatternConfig) -> None:
        self.open, self.high, self.low, self.close = (
            minutes[k].to_numpy(float) for k in ("open", "high", "low", "close"))
        ids = minutes["instrument_id"].to_numpy()
        self.rolls = np.r_[0, np.cumsum(ids[1:] != ids[:-1])]
        session = (minutes.index.tz_convert(SESSION_TZ).tz_localize(None) + SESSION_SHIFT).normalize()
        self.sessions = pd.DatetimeIndex(session.unique())
        self.session_no = self.sessions.get_indexer(session)
        self.last_minute = np.r_[np.flatnonzero(np.diff(self.session_no)), len(minutes) - 1]
        self.frames = [Frame(candles[tf], minutes.index, self.sessions, tf, cfg) for tf in cfg.timeframes]


def collect(market: Market, cfg: PatternConfig) -> pd.DataFrame:
    """All signals of the chosen chapters; prices as fractions of the
    breakout candle's close. No outcome in here."""
    rows = []
    for f, frame in enumerate(market.frames):
        for h in find_patterns(frame.bars):
            if PATTERNS[h.pattern].number not in cfg.chapters:
                continue
            line = h.lines[0][-1][1] if h.breakout_atr is not None else h.entry
            rows.append({
                "frame": f, "timeframe": cfg.timeframes[f], "bar": h.end, "side": h.direction,
                "length": h.end - h.start, "chapter": PATTERNS[h.pattern].number, "pattern": h.pattern,
                "risk": abs(h.entry - h.stop) / h.entry, "height": abs(h.target - h.entry) / h.entry,
                "past_line": h.direction * (h.entry - line) / h.entry,
                "passive": h.passive, "gapped": h.gapped, "turned": h.turned, "flat_side": h.flat_side,
                "breakout_atr": h.breakout_atr,
            })
    return pd.DataFrame(rows)


def place(market: Market, signals: pd.DataFrame, cfg: PatternConfig, shift: int = 0) -> dict[str, np.ndarray]:
    """Orders for the signals, moved ``shift`` sessions later (wrapping
    around, dropped where that candle doesn't exist), in trading order."""
    parts = []
    for f, frame in enumerate(market.frames):
        s = signals[signals["frame"] == f]
        old = s["bar"].to_numpy()
        bar = old
        if shift:
            bar = frame.grid[(frame.session_no[old] + shift) % len(frame.grid), frame.slot[old]]
        length = s["length"].to_numpy()
        limit = bar + 1 + np.ceil(cfg.time_limit * length).astype(int)
        ok = (bar >= length) & (limit < frame.n)
        ok &= ~frame.dying[bar] & np.isfinite(frame.range[bar])
        row, old, bar, length, limit = np.flatnonzero(ok), old[ok], bar[ok], length[ok], limit[ok]
        s = s.iloc[row]
        scale, side = frame.range[bar] / frame.range[old], s["side"].to_numpy()
        entry_at = frame.first_minute[bar + 1]
        price = market.open[entry_at]
        stop = frame.close[bar] * (1 - side * s["risk"].to_numpy() * scale)
        height = s["height"].to_numpy() * scale
        if cfg.target_from == "line":
            line = frame.close[bar] * (1 - side * s["past_line"].to_numpy() * scale)
            target = line + side * height * frame.close[bar]
        else:
            target = price * (1 + side * height)
        live = (side * (price - stop) > 0) & (side * (target - price) > 0)
        parts.append(pd.DataFrame({
            "signal": s.index.to_numpy(), "at": entry_at, "limit": frame.first_minute[limit], "side": side,
            "price": price, "stop": stop, "target": target,
            "began": frame.first_minute[bar - length], "chapter": s["chapter"].to_numpy(),
        })[live])
    orders = pd.concat(parts).sort_values(["at", "began", "chapter", "signal"], kind="stable")
    return {k: orders[k].to_numpy() for k in orders}


def fill(market: Market, at: int, limit: int, side: int, stop: float, target: float) -> tuple[int, float, str]:
    """(minute, price, reason) at which the position is closed."""
    start, step = at, 256
    while start < limit:
        end = min(start + step, limit)
        against, towards = (market.low, market.high) if side > 0 else (market.high, market.low)
        stopped = side * (against[start:end] - stop) <= 0
        reached = side * (towards[start:end] - target) >= 0
        event = stopped | reached
        i = int(event.argmax())
        if event[i]:
            m = start + i
            if stopped[i]:
                gap = side * (market.open[m] - stop) < 0
                return m, float(market.open[m] if gap else stop), STOP
            return m, float(target), TARGET
        start, step = end, step * 2
    return limit, float(market.open[limit]), TIME


def trade(market: Market, orders: dict[str, np.ndarray], one_at_a_time: bool = True) -> pd.DataFrame:
    """Orders that became trades. ``one_at_a_time=False`` judges every
    order on its own (for the descriptive tables)."""
    at, side = orders["at"], orders["side"]
    rows, free_from, n, i = [], 0, len(at), 0
    while i < n:
        j = i + 1
        if one_at_a_time:
            while j < n and at[j] == at[i]:
                j += 1
            if at[i] < free_from or (side[i:j] != side[i]).any():
                i = j
                continue
        out, price, reason = fill(market, int(at[i]), int(orders["limit"][i]), int(side[i]),
                                  orders["stop"][i], orders["target"][i])
        # A stop or target is hit during that minute, the time limit at its open.
        free_from = out if reason == TIME else out + 1
        rows.append((orders["signal"][i], at[i], out, side[i], orders["price"][i], price, orders["stop"][i], reason))
        i = j
    return pd.DataFrame(rows, columns=["signal", "at", "out", "side", "entry", "exit", "stop", "reason"])


def add_results(market: Market, trades: pd.DataFrame, cfg: PatternConfig) -> pd.DataFrame:
    """Net result as a fraction of notional and in units of the risk."""
    gross = trades["side"] * (trades["exit"] / trades["entry"] - 1)
    rolls = market.rolls[trades["out"].to_numpy(int)] - market.rolls[trades["at"].to_numpy(int)]
    net = gross - 2 * cfg.side_cost * (1 + rolls)
    risk = trades["side"] * (1 - trades["stop"] / trades["entry"])
    return trades.assign(rolls=rolls, net=net, r=net / risk)


def daily_returns(market: Market, trades: pd.DataFrame, cfg: PatternConfig) -> pd.Series:
    """Per-session P&L as a fraction of the entry notional, marked at
    each session's last price; sessions without a position are zeros."""
    pnl = np.zeros(len(market.sessions))
    marks = market.close[market.last_minute]
    day_in = market.session_no[trades["at"].to_numpy(int)]
    day_out = market.session_no[trades["out"].to_numpy(int)]
    rolls = market.rolls[trades["out"].to_numpy(int)] - market.rolls[trades["at"].to_numpy(int)]
    for a, b, side, entry, exit_, r in zip(day_in, day_out, trades["side"], trades["entry"], trades["exit"], rolls):
        path = np.r_[entry, marks[a:b], exit_]
        pnl[a:b + 1] += side * np.diff(path) / entry
        pnl[a] -= cfg.side_cost
        pnl[b] -= cfg.side_cost * (1 + 2 * r)
    return pd.Series(pnl, index=market.sessions)


def on_account(returns: pd.Series) -> pd.Series:
    """One 1-ounce contract on the user's account, never compounded up."""
    return returns * NOTIONAL_USD / CAPITAL_USD


def placebo(market: Market, signals: pd.DataFrame, cfg: PatternConfig) -> tuple[np.ndarray, np.ndarray]:
    """(Sharpe ratio, mean result per trade in R) of each shifted run."""
    rng = np.random.default_rng(cfg.seed)
    ratios, means = np.zeros(cfg.placebo_runs), np.zeros(cfg.placebo_runs)
    for i, k in enumerate(rng.integers(20, len(market.sessions) - 20, cfg.placebo_runs)):
        trades = trade(market, place(market, signals, cfg, int(k)))
        if trades.empty:
            continue
        s = sharpe(on_account(daily_returns(market, trades, cfg)))
        ratios[i] = 0.0 if np.isnan(s) else s
        means[i] = add_results(market, trades, cfg)["r"].mean()
    return ratios, means


def run_study(minutes: pd.DataFrame, candles: dict[str, pd.DataFrame], cfg: PatternConfig,
              with_placebo: bool = True) -> dict[str, Any]:
    market = Market(minutes, candles, cfg)
    signals = collect(market, cfg)
    trades = add_results(market, trade(market, place(market, signals, cfg)), cfg)
    returns = on_account(daily_returns(market, trades, cfg))
    result = {"signals": signals, "returns": returns, "equity": 1.0 + returns.cumsum(),
              "trades": trades.join(signals[["timeframe", "pattern"]], on="signal"), "market": market}
    if with_placebo:
        real = sharpe(returns)
        ratios, means = placebo(market, signals, cfg)
        result.update(placebo_sharpes=ratios, placebo_means=means,
                      placebo_p=float((1 + (ratios >= real).sum()) / (1 + len(ratios))) if np.isfinite(real) else 1.0)
    return result


def groups(market: Market, signals: pd.DataFrame, cfg: PatternConfig) -> pd.DataFrame:
    """Every signal traded on its own, averaged per group. Descriptive:
    overlapping signals are not independent."""
    each = add_results(market, trade(market, place(market, signals, cfg), one_at_a_time=False), cfg)
    each = each.join(signals.drop(columns="side"), on="signal")
    is_true, is_false = (lambda c: each[c].eq(True)), (lambda c: each[c].eq(False))
    masks = {"all signals": np.ones(len(each), dtype=bool)}
    masks |= {f"timeframe {tf}": each["timeframe"] == tf for tf in cfg.timeframes}
    masks |= {f"{p.number}. {p.name_hu} (`{name}`)": each["pattern"] == name for name, p in PATTERNS.items()
              if p.number in cfg.chapters}
    masks |= {
        "breakout: active": is_false("passive"), "breakout: passive": is_true("passive"),
        "breakout: minimal, < 0.1 average range": each["breakout_atr"].astype(float) < 0.1,
        "breakout: deeper": each["breakout_atr"].astype(float) >= 0.1, "breakout: gapped": is_true("gapped"),
        "arc: turned over": is_true("turned"), "arc: not yet": is_false("turned"),
        "wedge: one side nearly flat": is_true("flat_side"), "wedge: both sides slope": is_false("flat_side"),
        "buy": each["side"] > 0, "sell": each["side"] < 0,
    }
    rows = {}
    for name, mask in masks.items():
        g = each[np.asarray(mask)]
        if len(g):
            sd = g["r"].std()
            rows[name] = {"n": len(g), "won": (g["net"] > 0).mean(), "target": (g["reason"] == TARGET).mean(),
                          "stop": (g["reason"] == STOP).mean(), "mean_r": g["r"].mean(),
                          "t": g["r"].mean() / sd * np.sqrt(len(g)) if len(g) > 1 and sd > 0 else np.nan}
    return pd.DataFrame(rows).T
