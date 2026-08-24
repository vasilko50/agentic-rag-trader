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
