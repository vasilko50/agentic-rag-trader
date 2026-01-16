"""
Signal data structure for trading signals.
"""

from dataclasses import dataclass, asdict
from datetime import datetime
from typing import Literal, Dict, Any, Optional


@dataclass
class Signal:
    """
    Trading signal data structure.
    Represents a complete trading opportunity with entry, exit, and risk parameters.
    """
    symbol: str
    direction: Literal["LONG", "SHORT"]
    entry_price: float
    stop_loss: float
    take_profit: float
    size: int  # contracts/shares
    confidence: float  # 0-1
    reason: str  # human-readable explanation
    timestamp: datetime
    strategy_name: str  # Which strategy generated this
    risk_reward_ratio: float  # (take_profit - entry) / (entry - stop_loss)
    max_loss_dollars: float  # Maximum loss if stop hit
    entry_conditions: Dict[str, Any]  # Technical indicators that triggered entry
    urgency: Literal["LOW", "MEDIUM", "HIGH"] = "MEDIUM"  # How time-sensitive is this signal
    
    def __post_init__(self):
        """Calculate derived fields if not provided."""
        # Calculate risk-reward ratio if not set
        if self.risk_reward_ratio == 0:
            if self.direction == "LONG":
                risk = self.entry_price - self.stop_loss
                reward = self.take_profit - self.entry_price
            else:  # SHORT
                risk = self.stop_loss - self.entry_price
                reward = self.entry_price - self.take_profit
            
            if risk > 0:
                self.risk_reward_ratio = reward / risk
        
        # Calculate max loss if not set
        if self.max_loss_dollars == 0:
            if self.direction == "LONG":
                risk_per_share = self.entry_price - self.stop_loss
            else:  # SHORT
                risk_per_share = self.stop_loss - self.entry_price
            
            self.max_loss_dollars = abs(risk_per_share * self.size)
    
    def to_dict(self) -> Dict[str, Any]:
        """
        Convert signal to dictionary.
        
        Returns:
            Dictionary representation of signal
        """
        data = asdict(self)
        # Convert datetime to ISO string
        if isinstance(data["timestamp"], datetime):
            data["timestamp"] = data["timestamp"].isoformat()
        return data
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Signal":
        """
        Create signal from dictionary.
        
        Args:
            data: Dictionary with signal data
            
        Returns:
            Signal instance
        """
        # Convert ISO string to datetime
        if isinstance(data.get("timestamp"), str):
            data["timestamp"] = datetime.fromisoformat(data["timestamp"])
        
        return cls(**data)
    
    def validate(self) -> bool:
        """
        Validate signal data.
        
        Returns:
            True if signal is valid
        """
        if self.entry_price <= 0:
            return False
        if self.stop_loss <= 0:
            return False
        if self.take_profit <= 0:
            return False
        if self.size <= 0:
            return False
        if not (0 <= self.confidence <= 1):
            return False
        
        # Check stop loss is on correct side
        if self.direction == "LONG":
            if self.stop_loss >= self.entry_price:
                return False
            if self.take_profit <= self.entry_price:
                return False
        else:  # SHORT
            if self.stop_loss <= self.entry_price:
                return False
            if self.take_profit >= self.entry_price:
                return False
        
        return True

