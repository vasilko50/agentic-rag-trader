"""Risk limits configuration.
Hard-coded limits that cannot be overridden by the agentic reviewer or by
any RAG-retrieved playbook content.
"""

from dataclasses import dataclass
from typing import List

from orchestrator.config import RiskConfig


@dataclass
class RiskLimits:
    """
    Risk limits configuration class.
    These are hard limits that must never be exceeded.
    """

    # Loss limits
    MAX_DAILY_LOSS_PCT: float = 2.0  # % of account equity
    MAX_WEEKLY_LOSS_PCT: float = 5.0  # % of account equity (cumulative)

    # Position limits
    MAX_POSITION_SIZE_PCT: float = 10.0  # % per symbol
    MAX_OPEN_POSITIONS: int = 5
    MAX_LEVERAGE: float = 2.0
    MIN_ACCOUNT_EQUITY: float = 10000  # USD
    MAX_CORRELATED_POSITIONS: int = 3  # Max positions in correlated assets

    # Trade limits
    MAX_RISK_PER_TRADE_PCT: float = 1.0  # Max risk (stop loss distance) per trade
    MIN_RISK_REWARD_RATIO: float = 2.0  # Minimum reward:risk ratio

    # Trading hours
    TRADING_HOURS_START: str = "09:35"  # Avoid open volatility
    TRADING_HOURS_END: str = "15:55"
    TRADING_HOURS_TIMEZONE: str = "America/New_York"
    # Off for daily-bar systems: their bars are stamped 00:00 UTC, which is
    # the evening before in New York, so Monday's bar looks like a Sunday.
    ENFORCE_TRADING_HOURS: bool = True

    # Blackout days (no trading)
    BLACKOUT_DAYS: List[str] = None  # Will be set from config

    # News event days (reduce size by 50%)
    NEWS_EVENT_DAYS: List[str] = None  # Will be set from config

    # Position sizing
    POSITION_SIZING_METHOD: str = "ATR"  # "ATR" | "FIXED_PCT" | "KELLY"
    ATR_MULTIPLIER: float = 2.0
    FIXED_RISK_PCT: float = 1.0

    def __post_init__(self):
        """Initialize default values for lists."""
        if self.BLACKOUT_DAYS is None:
            self.BLACKOUT_DAYS = []
        if self.NEWS_EVENT_DAYS is None:
            self.NEWS_EVENT_DAYS = []

    @classmethod
    def from_config(cls, config: RiskConfig) -> "RiskLimits":
        """
        Create RiskLimits from configuration.

        Args:
            config: RiskConfig instance

        Returns:
            RiskLimits instance
        """
        return cls(
            MAX_DAILY_LOSS_PCT=config.max_daily_loss_pct,
            MAX_WEEKLY_LOSS_PCT=config.max_weekly_loss_pct,
            MAX_POSITION_SIZE_PCT=config.max_position_size_pct,
            MAX_OPEN_POSITIONS=config.max_open_positions,
            MAX_LEVERAGE=config.max_leverage,
            MIN_ACCOUNT_EQUITY=config.min_account_equity,
            MAX_CORRELATED_POSITIONS=config.max_correlated_positions,
            MAX_RISK_PER_TRADE_PCT=config.max_risk_per_trade_pct,
            MIN_RISK_REWARD_RATIO=config.min_risk_reward_ratio,
            TRADING_HOURS_START=config.trading_hours.start,
            TRADING_HOURS_END=config.trading_hours.end,
            TRADING_HOURS_TIMEZONE=config.trading_hours.timezone,
            BLACKOUT_DAYS=config.blackout_days,
            NEWS_EVENT_DAYS=config.news_event_days,
            POSITION_SIZING_METHOD=config.position_sizing.method,
            ATR_MULTIPLIER=config.position_sizing.atr_multiplier,
            FIXED_RISK_PCT=config.position_sizing.fixed_risk_pct,
        )
