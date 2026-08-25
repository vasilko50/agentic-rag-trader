"""Configuration for ``DonchianTrendStrategy`` — deliberately minimal
(no agent review, no regime filter) per
``docs/trend_following_mcl_preregistration.md``: this is a smallest-step
go/no-go test of the raw signal against the existing hard risk engine,
not a production strategy config."""

from __future__ import annotations

from nautilus_trader.model.data import BarType
from nautilus_trader.model.identifiers import InstrumentId
from nautilus_trader.trading.config import StrategyConfig


class DonchianStrategyConfig(StrategyConfig, frozen=True):
    """Configuration for ``DonchianTrendStrategy``."""

    instrument_id: InstrumentId
    bar_type: BarType

    # --- Donchian breakout signal params (mirrors signals.trend_following.DonchianParams) ---
    strategy_label: str = "donchian_breakout"
    timeframe: str = "1day"
    entry_period: int = 20
    exit_period: int = 10
    atr_period: int = 14
    atr_stop_multiplier: float = 2.0
    backstop_reward_multiple: float = 6.0
    risk_pct: float = 1.0
    # 10% was too tight for a multi-market futures portfolio: on a $1M
    # account, a single GC or 6E contract already has ~$160-180k
    # notional, so a 10% ($100k) cap rounded position size to 0 and
    # silently killed every signal on those markets (found via
    # runners/diagnose_trend_signals.py — no trades ever recorded for
    # GC/6E despite ~180 gated entry opportunities each). Backtest-only
    # setting for adequate sample size, not a live risk recommendation —
    # 8 markets simultaneously at 30% would be 240% notional if all sized
    # up at once, which isn't realistic and isn't the point here.
    max_position_size_pct: float = 30.0
    contract_multiplier: float = 100.0  # MCL: 100 barrels/contract

    # --- Portfolio-level notional/leverage caps (risk/notional_limits.py) ---
    # Ex-ante, checked against ALL open positions across the whole
    # portfolio (self.cache.positions_open(), no filter) before this
    # strategy submits a new entry — not a per-instrument limit. See
    # risk/notional_limits.py's module docstring for why (the
    # 2023-10-06 diagnostic finding: 20/26 markets concurrently open,
    # ~6.4x gross leverage, one correlated macro episode collapsing a
    # nominally-diversified basket into one bet).
    gross_leverage_cap: float = 4.0
    cluster_leverage_cap: float = 2.0

    # --- Real margin-utilization gate ---
    # The notional cap above is a structural, ex-ante bound decided
    # independent of any margin-rate estimate (see risk/notional_limits.py)
    # — deliberately NOT re-tuned against the margin-constraint
    # diagnostic's stressed-rate results (12%/15% proxy rates still
    # showed 68-85% implied utilization at the worst historical point,
    # runners/diagnose_margin_constraint.py), because those rates are
    # themselves a static approximation of CME SPAN, which is dynamic,
    # volatility-based, and portfolio-netted — not something worth
    # chasing with a tighter cap tuned to one historical path (that's
    # leverage-parameter overfitting, the same failure mode already
    # avoided on the signal side). This gate closes that gap a
    # different way: instead of estimating the rate, it reads the
    # REAL, broker-reported margin utilization
    # (account.balance_locked / account.balance_total — IB's actual
    # AccountState, the real dynamic SPAN figure, not a proxy) and
    # refuses a new entry above this fraction, regardless of whether
    # the notional cap would still allow it. Inert in backtests (every
    # catalog instrument has margin_init=margin_maint=0, so
    # balance_locked stays 0 — see diagnose_margin_constraint.py's
    # module docstring), by design a live-only last line of defense
    # that automatically tightens exactly when real SPAN rises, e.g.
    # during a 2023-10-style correlated macro episode.
    margin_utilization_cap: float = 0.5

    # --- Hard risk limits (mirrors risk.limits.RiskLimits) ---
    max_daily_loss_pct: float = 2.0
    max_weekly_loss_pct: float = 5.0
    max_open_positions: int = 5
    max_leverage: float = 2.0
    min_account_equity: float = 10000.0
    max_risk_per_trade_pct: float = 1.0
    min_risk_reward_ratio: float = 2.0
    # Futures trade nearly around the clock (CME Globex) and this is a
    # daily-bar system — no intraday trading-hours restriction makes sense.
    trading_hours_start: str = "00:00"
    trading_hours_end: str = "23:59"
    trading_hours_timezone: str = "America/New_York"

    # --- Circuit breaker ---
    # CircuitBreaker.should_halt() latches permanently once tripped —
    # correct for live trading (halt and wait for human review), but
    # fatal for a backtest: nobody calls .reset(), so the first losing
    # streak silently ends the strategy for the rest of the run. Found
    # via runners/diagnose_trend_signals.py: every market that traded at
    # all had is_halted=true in its final state file. Set
    # circuit_breaker_enabled=False for research backtests where full-
    # sample statistics matter more than the live safety behavior;
    # leave True (default) for anything meant to reflect live/paper
    # trading.
    circuit_breaker_enabled: bool = True
    circuit_breaker_state_path: str = "./data/circuit_breaker_state.json"
    max_consecutive_losses: int = 3
    max_losses_in_10: int = 5

    # --- Audit ---
    audit_db_path: str = "./data/audit.db"
