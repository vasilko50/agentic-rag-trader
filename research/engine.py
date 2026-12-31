"""Daily portfolio simulator for the research harness.

Turns a forecast panel (date x market, average |forecast| ~ 1, capped
+-2 — see ``research/rules.py``) into integer futures positions on one
shared, compounding account, and marks the account to market every day.

Timing, which is where backtests usually cheat:

- Everything about day t — forecast, volatility, IDM, equity, the risk
  overlay — is computed from data <= t's close.
- The resulting order executes at day t+1's OPEN (raw price of the
  contract held on t+1). The P&L of t+1 is therefore
  ``old_pos * (open - prev_close) + new_pos * (close - open)``.
- A market with no bar on t+1 (holiday) doesn't trade that day; its
  position just carries over.
- Rolls happen at the previous close: a position held over a roll row
  pays two trades' worth of costs on that row (out of the old contract,
  into the new), and its gap P&L is measured on the incoming contract
  (``prev_close_held``, see ``research/data.py``).

Sizing (the standard volatility-targeting form, nothing fitted):

    contracts_at_forecast_1 = equity * vol_target * weight * IDM
                              / (annualized vol * notional per contract)

then, in order, a portfolio risk overlay (scale everything down if the
ex-ante portfolio vol from a trailing covariance exceeds
``risk_overlay_mult * vol_target``), the same gross / per-cluster
notional caps the live strategy enforces (risk/notional_limits.py:
4x / 2x equity), and a no-trade buffer of ``buffer_frac`` of the
forecast-1 position to stop the integer position churning on noise.
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict

import numpy as np
import pandas as pd

from core.futures_specs import TICK_VALUE_USD
from research.data import multiplier_of
from research.rules import TRADING_DAYS_PER_YEAR
from risk.notional_limits import cluster_of

# Research-only markets mapped into the live clusters, plus one cluster
# the live 26 don't have. Kept here, not in risk/notional_limits.CLUSTERS,
# so the live cap configuration is untouched; the original 26 resolve
# exactly as before.
EXTRA_CLUSTERS: dict[str, str] = {
    "NQ": "Equity Index", "EMD": "Equity Index",
    "UB": "Rates", "TN": "Rates",
    "6N": "FX", "6M": "FX",
    "PA": "Metals",
    "KE": "Ags", "ZL": "Ags", "HE": "Ags",
    "KC": "Softs", "SB": "Softs", "CC": "Softs", "CT": "Softs",
}


def research_cluster_of(root: str) -> str | None:
    return cluster_of(root) or EXTRA_CLUSTERS.get(root)


def cluster_equal_weights(roots: list[str]) -> dict[str, float]:
    """Equal risk budget per cluster, split equally inside each cluster —
    so six FX markets don't get six times the say of the three equity
    indices. Markets outside the known clusters form their own group."""
    groups: dict[str, list[str]] = {}
    for root in roots:
        groups.setdefault(research_cluster_of(root) or f"_solo_{root}", []).append(root)
    n_groups = len(groups)
    return {root: 1.0 / n_groups / len(members) for members in groups.values() for root in members}


@dataclass(frozen=True)
class PortfolioConfig:
    capital: float = 1_000_000.0
    vol_target: float = 0.12
    trade_start: str = "2011-07-01"
    trade_end: str | None = None

    # Volatility estimate: 0.7 * EWMA(span) + 0.3 * its trailing mean
    # (long-run anchor so a calm month doesn't explode position sizes).
    vol_span: int = 35
    vol_long_weight: float = 0.3
    vol_long_window: int = 2520

    # Instrument diversification multiplier from weekly-return correlations.
    idm_cap: float = 2.5
    idm_lookback_weeks: int = 104
    idm_min_weeks: int = 52

    buffer_frac: float = 0.10
    risk_overlay_mult: float = 2.0
    risk_cov_window: int = 125
    gross_leverage_cap: float = 4.0
    cluster_leverage_cap: float = 2.0

    commission_per_contract: float = 4.0
    slippage_ticks: float = 1.0
    cost_multiplier: float = 1.0

    weights: dict[str, float] | None = None

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class SimulationResult:
    daily: pd.DataFrame            # equity, pnl, costs, gross_leverage, idm, overlay_scale, ...
    positions: pd.DataFrame        # contracts held at each close (date x market)
    pnl_by_market: pd.DataFrame    # net of that market's costs
    costs_by_market: pd.DataFrame
    trades: pd.DataFrame           # contracts traded at each open (date x market), incl. rolls
    config: PortfolioConfig
    notes: dict = field(default_factory=dict)

    @property
    def returns(self) -> pd.Series:
        prev_equity = self.daily["equity"].shift(1).fillna(self.config.capital)
        return self.daily["net_pnl"] / prev_equity


def _aligned(panels: dict[str, pd.DataFrame], col: str, index: pd.DatetimeIndex) -> pd.DataFrame:
    return pd.DataFrame({r: p[col] for r, p in panels.items()}).reindex(index)


def annualized_vol(panels: dict[str, pd.DataFrame], cfg: PortfolioConfig) -> pd.DataFrame:
    """Per-market annualized vol on each market's OWN rows (holidays
    don't dilute it), blended with its long-run mean — causal."""
    out = {}
    for root, panel in panels.items():
        sigma = panel["ret"].ewm(span=cfg.vol_span, min_periods=20).std()
        long_run = sigma.rolling(cfg.vol_long_window, min_periods=1).mean()
        out[root] = ((1 - cfg.vol_long_weight) * sigma + cfg.vol_long_weight * long_run) * np.sqrt(TRADING_DAYS_PER_YEAR)
    return pd.DataFrame(out)


def idm_series(returns: pd.DataFrame, weights: np.ndarray, cfg: PortfolioConfig) -> pd.Series:
    """IDM = 1/sqrt(w' C w) from trailing weekly-return correlations
    (weekly, because daily closes are asynchronous across exchanges and
    understate correlation), floored at 0, re-estimated each month end
    and held until the next. Causal: a month-end estimate uses weeks
    ending on or before it."""
    weekly = returns.fillna(0.0).resample("W-FRI").sum()
    month_ends = returns.index.to_series().groupby(returns.index.to_period("M")).max()
    values = {}
    for me in month_ends:
        window = weekly[weekly.index <= me].tail(cfg.idm_lookback_weeks)
        if len(window) < cfg.idm_min_weeks:
            continue
        corr = np.array(window.corr().fillna(0.0).clip(lower=0.0), dtype=float, copy=True)
        np.fill_diagonal(corr, 1.0)
        values[me] = min(cfg.idm_cap, 1.0 / np.sqrt(weights @ corr @ weights))
    s = pd.Series(values, dtype=float)
    return s.reindex(returns.index).ffill()


def simulate(
    panels: dict[str, pd.DataFrame],
    forecasts: pd.DataFrame,
    cfg: PortfolioConfig = PortfolioConfig(),
    event_veto: pd.DataFrame | None = None,
) -> SimulationResult:
    """Run the portfolio simulation. ``event_veto`` (optional, date x
    market, True = veto) blocks any trade at that date's open that would
    INCREASE absolute exposure or flip its sign; reductions still go
    through — a scheduled event is a reason not to add risk, never a
    reason to hold on to it."""
    roots = list(panels)
    index = pd.DatetimeIndex(sorted(set().union(*(p.index for p in panels.values()))))
    if cfg.trade_end:
        index = index[index <= pd.Timestamp(cfg.trade_end)]

    open_ = _aligned(panels, "open", index)
    close = _aligned(panels, "close", index)
    prev_close = _aligned(panels, "prev_close_held", index)
    notional = _aligned(panels, "notional", index).ffill()
    rets = _aligned(panels, "ret", index)
    roll = _aligned(panels, "roll", index).fillna(False).astype(bool)
    tradable = open_.notna() & close.notna()

    gap_chg = (open_ - prev_close).where(tradable).fillna(0.0)     # roll-fallback rows: gap dropped
    intra_chg = (close - open_).where(tradable).fillna(0.0)

    mult = np.array([multiplier_of(r) for r in roots])
    cost_per_contract = cfg.cost_multiplier * np.array(
        [cfg.commission_per_contract + cfg.slippage_ticks * TICK_VALUE_USD[r] for r in roots]
    )

    weights_map = cfg.weights or cluster_equal_weights(roots)
    w = np.array([weights_map.get(r, 0.0) for r in roots])
    vol = annualized_vol(panels, cfg).reindex(index).ffill()
    idm = idm_series(rets, w / w.sum() if w.sum() > 0 else w, cfg)
    # On a day a market is closed (but others trade) its forecast is that of
    # its last own row, so a holiday doesn't read as "no forecast, get out".
    # A forecast missing on a TRADING day stays missing.
    fc = forecasts.reindex(index=index, columns=roots)
    last_row = np.maximum.accumulate(np.where(close.notna(), np.arange(len(index))[:, None], 0), axis=0)
    fc = pd.DataFrame(np.take_along_axis(fc.to_numpy(float), last_row, axis=0), index=index, columns=roots)

    cluster_ids = [research_cluster_of(r) for r in roots]
    cluster_masks = {
        c: np.array([cid == c for cid in cluster_ids]) for c in sorted({cid for cid in cluster_ids if cid})
    }

    veto = None
    if event_veto is not None:
        veto = event_veto.reindex(index=index, columns=roots).fillna(False).astype(bool).to_numpy()

    trade_start = pd.Timestamp(cfg.trade_start)
    n, m = len(index), len(roots)
    O = gap_chg.to_numpy()
    I = intra_chg.to_numpy()
    T = tradable.to_numpy()
    R = roll.to_numpy()
    RET = rets.fillna(0.0).to_numpy()
    NOT = notional.to_numpy()
    VOL = vol.to_numpy()
    FC = fc.to_numpy()
    IDM = idm.to_numpy()

    positions = np.zeros((n, m))
    trades = np.zeros((n, m))
    pnl_mkt = np.zeros((n, m))
    cost_mkt = np.zeros((n, m))
    equity = np.zeros(n)
    gross_lev = np.zeros(n)
    overlay = np.ones(n)
    vetoed_trades = 0

    pos = np.zeros(m)          # held at the last close
    pending = np.zeros(m)      # target decided at the last close
    eq = cfg.capital

    for i in range(n):
        # --- day i: execute pending orders at the open, mark to market ---
        if i > 0:
            new = np.where(T[i], pending, pos)
            if veto is not None and veto[i].any():
                increasing = (np.abs(new) > np.abs(pos)) | (np.sign(new) * np.sign(pos) < 0)
                blocked = veto[i] & increasing & T[i]
                if blocked.any():
                    vetoed_trades += int(blocked.sum())
                    # flips go flat instead; plain increases hold
                    new = np.where(blocked, np.where(np.sign(new) * np.sign(pos) < 0, 0.0, pos), new)
            traded = np.abs(new - pos)
            rolled = np.where(R[i] & T[i], 2.0 * np.abs(pos), 0.0)
            day_pnl = (pos * O[i] + new * I[i]) * mult
            day_cost = (traded + rolled) * cost_per_contract
            pnl_mkt[i] = day_pnl - day_cost
            cost_mkt[i] = day_cost
            trades[i] = traded + rolled
            pos = new
            eq += float(pnl_mkt[i].sum())
        equity[i] = eq
        positions[i] = pos
        exposure = np.abs(pos) * np.nan_to_num(NOT[i])
        gross_lev[i] = exposure.sum() / eq if eq > 0 else np.nan

        # --- decision at day i's close, for day i+1's open ---
        if index[i] < trade_start or eq <= 0:
            pending = np.zeros(m)
            continue

        sigma = VOL[i]
        notional_i = NOT[i]
        f = FC[i]
        valid = np.isfinite(sigma) & (sigma > 0) & np.isfinite(notional_i) & (notional_i > 0) & np.isfinite(f)
        if not np.isfinite(IDM[i]):
            pending = np.zeros(m)
            continue
        base = np.zeros(m)
        base[valid] = eq * cfg.vol_target * w[valid] * IDM[i] / (sigma[valid] * notional_i[valid])
        target = np.where(valid, np.nan_to_num(f) * base, 0.0)

        # Portfolio risk overlay from a trailing covariance of daily returns.
        lo = max(0, i - cfg.risk_cov_window + 1)
        if i - lo + 1 >= 20:
            cov = np.atleast_2d(np.cov(RET[lo:i + 1], rowvar=False))
            dollar = target * np.nan_to_num(notional_i)
            port_vol = np.sqrt(max(dollar @ cov @ dollar, 0.0)) * np.sqrt(TRADING_DAYS_PER_YEAR) / eq
            limit = cfg.risk_overlay_mult * cfg.vol_target
            if port_vol > limit:
                overlay[i] = limit / port_vol
                target *= overlay[i]
                base *= overlay[i]

        # Gross and per-cluster notional caps (same multiples as live).
        dollar_abs = np.abs(target) * np.nan_to_num(notional_i)
        gross = dollar_abs.sum()
        if gross > cfg.gross_leverage_cap * eq:
            s = cfg.gross_leverage_cap * eq / gross
            target *= s
            base *= s
            dollar_abs *= s
        for mask in cluster_masks.values():
            cl = dollar_abs[mask].sum()
            if cl > cfg.cluster_leverage_cap * eq:
                s = cfg.cluster_leverage_cap * eq / cl
                target[mask] *= s
                base[mask] *= s

        # No-trade buffer around the target, then whole contracts.
        width = cfg.buffer_frac * np.abs(base)
        new_pending = pos.copy()
        below = pos < target - width
        above = pos > target + width
        new_pending[below] = np.round(target[below] - width[below])
        new_pending[above] = np.round(target[above] + width[above])
        pending = new_pending

    daily = pd.DataFrame(
        {
            "equity": equity,
            "net_pnl": pnl_mkt.sum(axis=1),
            "costs": cost_mkt.sum(axis=1),
            "gross_leverage": gross_lev,
            "idm": IDM,
            "overlay_scale": overlay,
            "n_positions": (positions != 0).sum(axis=1),
        },
        index=index,
    )
    frame = lambda a: pd.DataFrame(a, index=index, columns=roots)  # noqa: E731
    notes = {
        "roll_fallback_rows": {r: int(p["roll_fallback"].sum()) for r, p in panels.items()},
        "vetoed_trades": vetoed_trades,
        "weights": weights_map,
    }
    return SimulationResult(
        daily=daily,
        positions=frame(positions),
        pnl_by_market=frame(pnl_mkt),
        costs_by_market=frame(cost_mkt),
        trades=frame(trades),
        config=cfg,
        notes=notes,
    )
