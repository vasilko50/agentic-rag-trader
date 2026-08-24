"""Configuration for ``AgenticStrategy``.

Includes ``AgentMode``, which encodes the staged agent rollout from
migration plan §5 Phase 5 ("Bekapcsolási sorrend"):

    1. OFF            - signal + hard risk only, agent never runs
    2. FALLBACK_ONLY   - rule-based fallback only, no LLM call at all
    3. REVIEW_ONLY     - full agent runs and is logged, but never
                         changes size or blocks execution
    4. DOWNGRADE_ENABLED - a DOWNGRADE verdict reduces size; REJECT is
                         still only logged, not enforced
    5. FULL            - full pipeline: REJECT blocks execution too

Each step is a config change, not a code change — exactly the point of
staging a rollout this way.
"""

from __future__ import annotations

from enum import Enum
from typing import Optional

from nautilus_trader.model.data import BarType
from nautilus_trader.model.identifiers import InstrumentId
from nautilus_trader.trading.config import StrategyConfig


class AgentMode(str, Enum):
    OFF = "off"
    FALLBACK_ONLY = "fallback_only"
    REVIEW_ONLY = "review_only"
    DOWNGRADE_ENABLED = "downgrade_enabled"
    FULL = "full"


class AgenticStrategyConfig(StrategyConfig, frozen=True):
    """Configuration for ``AgenticStrategy``."""

    instrument_id: InstrumentId
    bar_type: BarType

    # --- Mean reversion signal params (mirrors signals.mean_reversion.MeanReversionParams) ---
    strategy_label: str = "mean_reversion"
    timeframe: str = "5min"
    rsi_period: int = 14
    rsi_oversold: float = 30.0
    rsi_overbought: float = 70.0
    bb_period: int = 20
    bb_std: float = 2.0
    atr_period: int = 14
    atr_stop_multiplier: float = 2.0
    risk_reward_ratio: float = 2.0
    risk_pct: float = 1.0
    max_position_size_pct: float = 10.0
    bb_touch_tolerance_pct: float = 1.0

    # --- Hard risk limits (mirrors risk.limits.RiskLimits) ---
    max_daily_loss_pct: float = 2.0
    max_weekly_loss_pct: float = 5.0
    max_open_positions: int = 5
    max_leverage: float = 2.0
    min_account_equity: float = 10000.0
    max_risk_per_trade_pct: float = 1.0
    min_risk_reward_ratio: float = 2.0
    trading_hours_start: str = "00:00"
    trading_hours_end: str = "23:59"
    trading_hours_timezone: str = "America/New_York"

    # --- Circuit breaker ---
    # CircuitBreaker.should_halt() latches permanently once tripped —
    # correct for live trading (halt and wait for human review), but
    # fatal for a backtest: nobody calls .reset(), so the first losing
    # streak silently ends the strategy for the rest of the run. Set
    # circuit_breaker_enabled=False for research backtests where full-
    # sample statistics matter more than the live safety behavior;
    # leave True (default) for anything meant to reflect live/paper
    # trading.
    circuit_breaker_enabled: bool = True
    circuit_breaker_state_path: str = "./data/circuit_breaker_state.json"
    max_consecutive_losses: int = 3
    max_losses_in_10: int = 5

    # --- Agentic reviewer ---
    agent_mode: AgentMode = AgentMode.OFF
    llm_provider: str = "openai"
    llm_model: str = "gpt-4-turbo-preview"
    llm_temperature: float = 0.1
    llm_max_tokens: int = 1000
    llm_timeout_seconds: float = 10.0
    # A little above llm_timeout_seconds: the reviewer already times out
    # internally, this is just the SyncBridge's outer safety net.
    review_bridge_timeout_seconds: float = 15.0
    api_base_url: Optional[str] = None
    rag_persist_directory: str = "./data/rag_store"
    rag_embedding_model: str = "text-embedding-3-small"

    # --- Audit ---
    audit_db_path: str = "./data/audit.db"
