"""The Donchian 55/20 breakout as it was *designed* — the reference the
pre-registered Trend v2 / carry tests are compared against inside the
same harness, same data, same cost model.

"As designed" is not "as the Nautilus strategy executes it", and the
difference is worth stating precisely. ``nautilus_integration/
trend_strategy.py`` submits the breakout entry as a MARKET_IF_TOUCHED
order after the breakout bar closes; in the installed nautilus_trader
(``execution/matching_core.pyx``, ``is_touch_triggered``) a BUY MIT
triggers when ``ask <= trigger`` — i.e. on a pullback TO the level, not
on a break THROUGH it — and the entry branch never checks for already
resting entry orders, so a market grinding to new highs without a
pullback can stack several GTC MITs that all fill on the eventual
decline. The Nautilus backtest numbers therefore describe a
buy-the-pullback variant with possible order stacking, not the
breakout rule its pre-registrations describe.

What this module simulates instead, per market, per weekday:

- Entry: a resting stop at the prior ``entry_period``-day channel
  (high > prior upper -> long at ``max(open, level)``, low < prior
  lower -> short). No same-day re-entry after an exit.
- Exit: whichever is hit first among the ATR stop (2 x ATR(14) from the
  fill, fixed), the trailing ``exit_period``-day channel, and the
  backstop take-profit (12 x ATR: ``atr_stop_mult * backstop_reward``).
  If a stop and the take-profit could both have been hit in one bar,
  the stop is assumed (conservative). A stop may be hit on the entry
  day itself.
- Size: 1% of equity at risk to the ATR stop, capped at 30% notional
  (the DonchianStrategyConfig defaults used for the 26-market run).
- Costs: the harness cost model (commission + one REAL tick per
  contract per side, two sides per roll).

Not replicated: the per-strategy RiskEngine daily/weekly loss gates and
the circuit breaker (disabled in the reference run anyway), and CME's
Sunday-session bars (dropped here, so "55 days" is 55 weekdays rather
than ~46 weekdays + 9 Sundays).
"""

from __future__ import annotations

from dataclasses import dataclass, asdict

import numpy as np
import pandas as pd

from core.futures_specs import TICK_VALUE_USD
from research.data import multiplier_of
from research.engine import PortfolioConfig, SimulationResult


@dataclass(frozen=True)
class LegacyDonchianConfig:
    entry_period: int = 55
    exit_period: int = 20
    atr_period: int = 14
    atr_stop_mult: float = 2.0
    backstop_reward_multiple: float = 6.0
    risk_pct: float = 1.0
    max_position_pct: float = 30.0
    capital: float = 1_000_000.0
    trade_start: str = "2011-07-01"
    trade_end: str | None = None
    commission_per_contract: float = 4.0
    slippage_ticks: float = 1.0
    cost_multiplier: float = 1.0

    def as_portfolio_config(self) -> PortfolioConfig:
        """For code that only reads capital/trade window/cost fields."""
        return PortfolioConfig(
            capital=self.capital, trade_start=self.trade_start, trade_end=self.trade_end,
            commission_per_contract=self.commission_per_contract,
            slippage_ticks=self.slippage_ticks, cost_multiplier=self.cost_multiplier,
        )


def _wilder_atr(panel: pd.DataFrame, period: int) -> pd.Series:
    prev_close = panel["adj_close"].shift(1)
    tr = pd.concat(
        [
            panel["adj_high"] - panel["adj_low"],
            (panel["adj_high"] - prev_close).abs(),
            (panel["adj_low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean()


def simulate_legacy_donchian(panels: dict[str, pd.DataFrame], cfg: LegacyDonchianConfig = LegacyDonchianConfig()) -> SimulationResult:
    roots = list(panels)
    index = pd.DatetimeIndex(sorted(set().union(*(p.index for p in panels.values()))))
    if cfg.trade_end:
        index = index[index <= pd.Timestamp(cfg.trade_end)]
    n, m = len(index), len(roots)

    # Per-market inputs on the market's own rows, then aligned. Every
    # level is the value known BEFORE the day opens (shift(1)).
    cols = {}
    for root, p in panels.items():
        factor = p["adj_close"] / p["close"]  # adjusted units per raw unit, constant within a day
        cols[root] = pd.DataFrame({
            "open": p["open"], "high": p["high"], "low": p["low"], "close": p["close"],
            "prev_close": p["prev_close_held"], "roll": p["roll"], "factor": factor,
            "up": p["adj_high"].rolling(cfg.entry_period).max().shift(1),
            "dn": p["adj_low"].rolling(cfg.entry_period).min().shift(1),
            "x_up": p["adj_high"].rolling(cfg.exit_period).max().shift(1),
            "x_dn": p["adj_low"].rolling(cfg.exit_period).min().shift(1),
            "atr": _wilder_atr(p, cfg.atr_period).shift(1),
        }).reindex(index)

    def arr(name: str) -> np.ndarray:
        return np.column_stack([cols[r][name].to_numpy(dtype=float) for r in roots])

    OPEN, HIGH, LOW, CLOSE = arr("open"), arr("high"), arr("low"), arr("close")
    PREV, FACTOR = arr("prev_close"), arr("factor")
    UP, DN, XUP, XDN, ATR = arr("up"), arr("dn"), arr("x_up"), arr("x_dn"), arr("atr")
    ROLL = np.column_stack([cols[r]["roll"].fillna(False).to_numpy(dtype=bool) for r in roots])

    mult = np.array([multiplier_of(r) for r in roots])
    cpc = cfg.cost_multiplier * np.array([cfg.commission_per_contract + cfg.slippage_ticks * TICK_VALUE_USD[r] for r in roots])

    qty = np.zeros(m)            # signed contracts
    stop_adj = np.full(m, np.nan)
    tp_adj = np.full(m, np.nan)
    entry_info: list[dict | None] = [None] * m

    positions = np.zeros((n, m))
    traded = np.zeros((n, m))
    pnl_mkt = np.zeros((n, m))
    cost_mkt = np.zeros((n, m))
    equity = np.zeros(n)
    trade_log: list[dict] = []
    zero_size = 0
    eq = cfg.capital
    trade_start = pd.Timestamp(cfg.trade_start)

    for i in range(n):
        date = index[i]
        eq_prev = eq
        for j in range(m):
            if np.isnan(OPEN[i, j]):
                continue  # market closed today
            o, h, lo_, c, f = OPEN[i, j], HIGH[i, j], LOW[i, j], CLOSE[i, j], FACTOR[i, j]
            pnl = 0.0
            cost = 0.0

            if qty[j] != 0:
                if ROLL[i, j]:
                    cost += 2 * abs(qty[j]) * cpc[j]
                    traded[i, j] += 2 * abs(qty[j])
                if not np.isnan(PREV[i, j]):
                    pnl += qty[j] * (o - PREV[i, j]) * mult[j]
                long = qty[j] > 0
                trail = XDN[i, j] if long else XUP[i, j]
                stop_level = stop_adj[j]
                if not np.isnan(trail):
                    stop_level = max(stop_level, trail) if long else min(stop_level, trail)
                stop_raw = stop_level / f
                tp_raw = tp_adj[j] / f
                exit_px, reason = None, None
                if long and lo_ <= stop_raw:
                    exit_px = min(o, stop_raw)
                    reason = "ATR_STOP" if stop_level == stop_adj[j] else "CHANNEL"
                elif not long and h >= stop_raw:
                    exit_px = max(o, stop_raw)
                    reason = "ATR_STOP" if stop_level == stop_adj[j] else "CHANNEL"
                elif long and h >= tp_raw:
                    exit_px, reason = max(o, tp_raw), "TAKE_PROFIT"
                elif not long and lo_ <= tp_raw:
                    exit_px, reason = min(o, tp_raw), "TAKE_PROFIT"

                if exit_px is not None:
                    pnl += qty[j] * (exit_px - o) * mult[j]
                    cost += abs(qty[j]) * cpc[j]
                    traded[i, j] += abs(qty[j])
                    info = entry_info[j]
                    info.update(exit_date=date, exit_px=exit_px, reason=reason)
                    info["pnl"] += pnl - cost
                    trade_log.append(info)
                    qty[j] = 0.0
                    entry_info[j] = None
                    pnl_mkt[i, j] += pnl - cost
                    cost_mkt[i, j] += cost
                    continue  # no same-day re-entry
                pnl += qty[j] * (c - o) * mult[j]
                entry_info[j]["pnl"] += pnl - cost
                pnl_mkt[i, j] += pnl - cost
                cost_mkt[i, j] += cost
                continue

            # Flat: resting entry stops at the prior channel.
            if date < trade_start or np.isnan(UP[i, j]) or np.isnan(ATR[i, j]) or eq_prev <= 0:
                continue
            up_raw, dn_raw = UP[i, j] / f, DN[i, j] / f
            # Beyond the level by more than float rounding: equal is no break.
            hit_up, hit_dn = h > up_raw * (1 + 1e-9), lo_ < dn_raw * (1 - 1e-9)
            if not (hit_up or hit_dn):
                continue
            if hit_up and hit_dn:
                hit_up = o >= up_raw or (o > dn_raw and (up_raw - o) <= (o - dn_raw))
                hit_dn = not hit_up
            side = 1.0 if hit_up else -1.0
            fill = max(o, up_raw) if hit_up else min(o, dn_raw)
            atr_raw = ATR[i, j] / f
            stop_dist = cfg.atr_stop_mult * atr_raw
            if fill - side * stop_dist <= 0:
                continue  # invalid stop geometry, as in signals/trend_following.py
            by_risk = eq_prev * cfg.risk_pct / 100 / (stop_dist * mult[j])
            by_notional = eq_prev * cfg.max_position_pct / 100 / (fill * mult[j])
            size = float(np.floor(min(by_risk, by_notional)))
            if size <= 0:
                zero_size += 1
                continue
            qty[j] = side * size
            fill_adj = fill * f
            stop_adj[j] = fill_adj - side * cfg.atr_stop_mult * ATR[i, j]
            tp_adj[j] = fill_adj + side * cfg.atr_stop_mult * cfg.backstop_reward_multiple * ATR[i, j]
            cost = size * cpc[j]
            traded[i, j] += size
            entry_info[j] = {"market": roots[j], "side": "LONG" if side > 0 else "SHORT",
                             "entry_date": date, "entry_px": fill, "qty": size, "pnl": 0.0}
            # Conservative: the initial stop can be hit the same day.
            stop_raw = stop_adj[j] / f
            if (side > 0 and lo_ <= stop_raw) or (side < 0 and h >= stop_raw):
                pnl = qty[j] * (stop_raw - fill) * mult[j]
                cost += size * cpc[j]
                traded[i, j] += size
                info = entry_info[j]
                info.update(exit_date=date, exit_px=stop_raw, reason="ATR_STOP_SAME_DAY", pnl=pnl - cost)
                trade_log.append(info)
                qty[j] = 0.0
                entry_info[j] = None
            else:
                pnl = qty[j] * (c - fill) * mult[j]
                entry_info[j]["pnl"] += pnl - cost
            pnl_mkt[i, j] += pnl - cost
            cost_mkt[i, j] += cost

        eq = eq_prev + pnl_mkt[i].sum()
        equity[i] = eq
        positions[i] = qty

    for j, info in enumerate(entry_info):
        if info is not None:
            info.update(exit_date=None, exit_px=None, reason="OPEN_AT_END")
            trade_log.append(info)

    daily = pd.DataFrame({
        "equity": equity,
        "net_pnl": pnl_mkt.sum(axis=1),
        "costs": cost_mkt.sum(axis=1),
        "n_positions": (positions != 0).sum(axis=1),
    }, index=index)
    frame = lambda a: pd.DataFrame(a, index=index, columns=roots)  # noqa: E731
    return SimulationResult(
        daily=daily,
        positions=frame(positions),
        pnl_by_market=frame(pnl_mkt),
        costs_by_market=frame(cost_mkt),
        trades=frame(traded),
        config=cfg.as_portfolio_config(),
        notes={"trade_log": pd.DataFrame(trade_log), "zero_size_rejections": zero_size,
               "legacy_config": asdict(cfg)},
    )
