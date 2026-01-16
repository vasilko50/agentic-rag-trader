"""
Base strategy abstract class.
All trading strategies must inherit from this.
"""

from abc import ABC, abstractmethod
from typing import Optional, Dict, Any
from datetime import datetime

from strategy.signal import Signal


class BaseStrategy(ABC):
    """
    Abstract base class for all trading strategies.
    
    Strategies must be:
    - Deterministic (same input = same output)
    - Backtestable (pure functions where possible)
    - No LLM calls in this layer
    """
    
    def __init__(self, name: str, symbols: list[str], config: Optional[Dict[str, Any]] = None):
        """
        Initialize strategy.
        
        Args:
            name: Strategy name
            symbols: List of symbols to trade
            config: Strategy-specific configuration
        """
        self.name = name
        self.symbols = symbols
        self.config = config or {}
        self.last_signals: Dict[str, Optional[Signal]] = {}  # Track last signal per symbol
    
    @abstractmethod
    def generate_signal(
        self,
        symbol: str,
        market_data: Dict[str, Any],
        account_state: Dict[str, Any],
        historical_data: Optional[list] = None
    ) -> Optional[Signal]:
        """
        Generate a trading signal for a symbol.
        
        Args:
            symbol: Trading symbol
            market_data: Current market data (price, volume, etc.)
            account_state: Current account state (equity, positions, etc.)
            historical_data: Historical price data (list of bars)
            
        Returns:
            Signal object if signal generated, None otherwise
        """
        pass
    
    def should_exit_position(
        self,
        symbol: str,
        position: Dict[str, Any],
        market_data: Dict[str, Any],
        historical_data: Optional[list] = None
    ) -> bool:
        """
        Check if a position should be exited.
        Default implementation: positions are managed by stop loss/take profit.
        Override for time-based or indicator-based exits.
        
        Args:
            symbol: Trading symbol
            position: Current position info
            market_data: Current market data
            historical_data: Historical price data
            
        Returns:
            True if position should be exited
        """
        return False  # Default: let stop loss/take profit handle exits
    
    def get_position_size(
        self,
        symbol: str,
        entry_price: float,
        stop_loss: float,
        account_equity: float,
        risk_pct: float = 1.0,
        max_position_size_pct: float = 10.0
    ) -> int:
        """
        Calculate position size based on risk.
        
        Args:
            symbol: Trading symbol
            entry_price: Entry price
            stop_loss: Stop loss price
            account_equity: Account equity
            risk_pct: Risk percentage (default 1%)
            max_position_size_pct: Maximum position size as % of equity (default 10%)
            
        Returns:
            Position size in shares/contracts
        """
        if entry_price <= 0 or stop_loss <= 0 or account_equity <= 0:
            return 0
        
        # Calculate risk per share
        risk_per_share = abs(entry_price - stop_loss)
        
        if risk_per_share == 0:
            return 0
        
        # Calculate position size based on risk
        risk_amount = account_equity * (risk_pct / 100)
        size_by_risk = int(risk_amount / risk_per_share)
        
        # Calculate max position size based on % of equity
        max_position_value = account_equity * (max_position_size_pct / 100)
        size_by_max = int(max_position_value / entry_price)
        
        # Use the smaller of the two
        size = min(size_by_risk, size_by_max)
        
        # Apply margin safety multiplier (0.5 = use only 50% of calculated size to account for IB margin requirements)
        # IB paper trading may require 50%+ margin for volatile stocks like TSLA
        margin_safety_multiplier = 0.5
        size = int(size * margin_safety_multiplier)
        
        return max(1, size)  # At least 1 share
    
    def get_required_historical_bars(self) -> int:
        """
        Get number of historical bars required for strategy.
        
        Returns:
            Number of bars needed
        """
        return 50  # Default: 50 bars
    
    def __repr__(self) -> str:
        """String representation."""
        return f"{self.__class__.__name__}(name={self.name}, symbols={self.symbols})"

