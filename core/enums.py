"""Domain enums shared across the risk, signals, and agentic layers.

Kept independent of NautilusTrader so this layer stays testable without
a broker or engine.
"""

from enum import Enum


class Side(str, Enum):
    """Position/order direction."""

    LONG = "LONG"
    SHORT = "SHORT"


class AgentStatus(str, Enum):
    """Verdict issued by the agentic reviewer (LLM or fallback)."""

    APPROVE = "APPROVE"
    REJECT = "REJECT"
    DOWNGRADE = "DOWNGRADE"


class RejectionReason(str, Enum):
    """Why a TradeIntent never became an order."""

    RISK_LIMIT = "RISK_LIMIT"
    AGENT_REJECT = "AGENT_REJECT"
    CIRCUIT_BREAKER = "CIRCUIT_BREAKER"
    NO_TRADING_PERMISSION = "NO_TRADING_PERMISSION"


class ExitReason(str, Enum):
    """Why a position was closed."""

    STOP_LOSS = "STOP_LOSS"
    TAKE_PROFIT = "TAKE_PROFIT"
    MANUAL = "MANUAL"
    TIME_BASED = "TIME_BASED"
    SIGNAL = "SIGNAL"


class MarketRegime(str, Enum):
    """Market regime classification (see agentic/regime.py)."""

    TRENDING_BULLISH = "trending_bullish"
    TRENDING_BEARISH = "trending_bearish"
    RANGE_BOUND_LOW_VOL = "range_bound_low_vol"
    RANGE_BOUND_HIGH_VOL = "range_bound_high_vol"
    NEWS_DRIVEN = "news_driven"
    ILLIQUID = "illiquid"
