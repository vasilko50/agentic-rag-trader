"""
Unit tests for strategy engine.
"""

import pytest
from datetime import datetime, timedelta

from strategy.signal import Signal
from strategy.base_strategy import BaseStrategy
from strategy.mean_reversion_strategy import MeanReversionStrategy
from strategy.indicators import calculate_rsi, calculate_bollinger_bands


class TestSignal:
    """Test Signal data structure."""
    
    def test_signal_creation(self):
        """Test signal creation."""
        signal = Signal(
            symbol="SPY",
            direction="LONG",
            entry_price=100.0,
            stop_loss=95.0,
            take_profit=110.0,
            size=100,
            confidence=0.8,
            reason="Test signal",
            timestamp=datetime.utcnow(),
            strategy_name="test",
            risk_reward_ratio=0,
            max_loss_dollars=0,
            entry_conditions={}
        )
        
        assert signal.symbol == "SPY"
        assert signal.direction == "LONG"
        assert signal.risk_reward_ratio == 2.0  # (110-100)/(100-95) = 2.0
        assert signal.max_loss_dollars == 500.0  # (100-95) * 100
    
    def test_signal_validation_pass(self):
        """Test signal validation - pass."""
        signal = Signal(
            symbol="SPY",
            direction="LONG",
            entry_price=100.0,
            stop_loss=95.0,
            take_profit=110.0,
            size=100,
            confidence=0.8,
            reason="Test",
            timestamp=datetime.utcnow(),
            strategy_name="test",
            risk_reward_ratio=0,
            max_loss_dollars=0,
            entry_conditions={}
        )
        
        assert signal.validate() is True
    
    def test_signal_validation_fail_invalid_prices(self):
        """Test signal validation - fail (invalid prices)."""
        signal = Signal(
            symbol="SPY",
            direction="LONG",
            entry_price=100.0,
            stop_loss=105.0,  # Stop loss above entry (invalid for LONG)
            take_profit=110.0,
            size=100,
            confidence=0.8,
            reason="Test",
            timestamp=datetime.utcnow(),
            strategy_name="test",
            risk_reward_ratio=0,
            max_loss_dollars=0,
            entry_conditions={}
        )
        
        assert signal.validate() is False
    
    def test_signal_to_dict(self):
        """Test signal to dictionary conversion."""
        signal = Signal(
            symbol="SPY",
            direction="LONG",
            entry_price=100.0,
            stop_loss=95.0,
            take_profit=110.0,
            size=100,
            confidence=0.8,
            reason="Test",
            timestamp=datetime.utcnow(),
            strategy_name="test",
            risk_reward_ratio=0,
            max_loss_dollars=0,
            entry_conditions={}
        )
        
        data = signal.to_dict()
        assert isinstance(data, dict)
        assert data["symbol"] == "SPY"
        assert isinstance(data["timestamp"], str)  # ISO string


class TestIndicators:
    """Test technical indicators."""
    
    def test_rsi_calculation(self):
        """Test RSI calculation."""
        # Create test data: declining prices (should give low RSI)
        prices = [100 - i for i in range(20)]
        rsi = calculate_rsi(prices, period=14)
        
        assert rsi is not None
        assert 0 <= rsi <= 100
        assert rsi < 50  # Declining prices should give low RSI
    
    def test_rsi_insufficient_data(self):
        """Test RSI with insufficient data."""
        prices = [100, 101, 102]  # Only 3 prices, need 15 for period=14
        rsi = calculate_rsi(prices, period=14)
        
        assert rsi is None
    
    def test_bollinger_bands(self):
        """Test Bollinger Bands calculation."""
        prices = [100 + (i % 10) - 5 for i in range(30)]  # Oscillating prices
        bb = calculate_bollinger_bands(prices, period=20)
        
        assert bb is not None
        upper, middle, lower = bb
        assert upper > middle > lower
        assert middle > 0
    
    def test_bollinger_bands_insufficient_data(self):
        """Test Bollinger Bands with insufficient data."""
        prices = [100, 101, 102]
        bb = calculate_bollinger_bands(prices, period=20)
        
        assert bb is None


class TestMeanReversionStrategy:
    """Test Mean Reversion Strategy."""
    
    @pytest.fixture
    def strategy(self):
        """Create strategy instance."""
        return MeanReversionStrategy(
            symbols=["SPY"],
            rsi_period=14,
            bb_period=20,
            atr_period=14
        )
    
    @pytest.fixture
    def historical_data(self):
        """Create sample historical data."""
        data = []
        base_price = 100.0
        
        for i in range(50):
            # Create declining prices (oversold scenario)
            price = base_price - (i * 0.5)
            data.append({
                "timestamp": datetime.utcnow() - timedelta(days=50-i),
                "open": price,
                "high": price + 0.5,
                "low": price - 0.5,
                "close": price,
                "volume": 1000000
            })
        
        return data
    
    def test_strategy_initialization(self, strategy):
        """Test strategy initialization."""
        assert strategy.name == "mean_reversion"
        assert "SPY" in strategy.symbols
        assert strategy.rsi_period == 14
    
    def test_generate_signal_insufficient_data(self, strategy):
        """Test signal generation with insufficient data."""
        market_data = {"price": 100.0, "volume": 1000000}
        account_state = {"equity": 100000, "positions": {}}
        
        signal = strategy.generate_signal(
            symbol="SPY",
            market_data=market_data,
            account_state=account_state,
            historical_data=[]  # No data
        )
        
        assert signal is None
    
    def test_get_position_size(self, strategy):
        """Test position sizing."""
        size = strategy.get_position_size(
            symbol="SPY",
            entry_price=100.0,
            stop_loss=95.0,
            account_equity=100000,
            risk_pct=1.0
        )
        
        # Risk per share = $5, risk amount = $1000 (1% of $100k)
        # Size by risk = 1000 / 5 = 200 shares
        # Max position value = $10k (10% of $100k default)
        # Size by max = 10000 / 100 = 100 shares
        # Size = min(200, 100) = 100 shares
        # margin_safety_multiplier = 0.5 in base_strategy.py
        # Final size = 100 * 0.5 = 50 shares
        assert size > 0
        assert size == 50
    
    def test_get_required_historical_bars(self, strategy):
        """Test required historical bars."""
        bars = strategy.get_required_historical_bars()
        assert bars >= max(strategy.rsi_period, strategy.bb_period, strategy.atr_period)

