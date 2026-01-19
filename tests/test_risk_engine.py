"""
Unit tests for risk engine.
"""

import pytest
from datetime import datetime, time
import pytz

from risk_engine.risk_limits import RiskLimits
from risk_engine.risk_checker import RiskChecker, RiskCheckResult
from risk_engine.circuit_breaker import CircuitBreaker


class TestRiskLimits:
    """Test RiskLimits configuration."""
    
    def test_default_limits(self):
        """Test default risk limits."""
        limits = RiskLimits()
        assert limits.MAX_DAILY_LOSS_PCT == 2.0
        assert limits.MAX_POSITION_SIZE_PCT == 10.0
        assert limits.MAX_OPEN_POSITIONS == 5
    
    def test_from_config(self):
        """Test creating limits from config."""
        from orchestrator.config import RiskConfig, PositionSizingConfig, TradingHoursConfig
        
        config = RiskConfig(
            max_daily_loss_pct=3.0,
            max_position_size_pct=15.0,
            position_sizing=PositionSizingConfig(method="FIXED_PCT")
        )
        
        limits = RiskLimits.from_config(config)
        assert limits.MAX_DAILY_LOSS_PCT == 3.0
        assert limits.MAX_POSITION_SIZE_PCT == 15.0
        assert limits.POSITION_SIZING_METHOD == "FIXED_PCT"


class TestRiskChecker:
    """Test RiskChecker validation logic."""
    
    @pytest.fixture
    def risk_checker(self):
        """Create a RiskChecker instance."""
        limits = RiskLimits()
        return RiskChecker(limits)
    
    def test_check_daily_loss_limit_pass(self, risk_checker):
        """Test daily loss limit check - pass."""
        result = risk_checker.check_daily_loss_limit(
            account_equity=100000,
            daily_pnl=-1000  # 1% loss
        )
        assert result.is_valid is True
    
    def test_check_daily_loss_limit_fail(self, risk_checker):
        """Test daily loss limit check - fail."""
        result = risk_checker.check_daily_loss_limit(
            account_equity=100000,
            daily_pnl=-2500  # 2.5% loss > 2% limit
        )
        assert result.is_valid is False
        assert "Daily loss limit exceeded" in result.reason
    
    def test_check_daily_loss_limit_warning(self, risk_checker):
        """Test daily loss limit check - warning at 75%."""
        result = risk_checker.check_daily_loss_limit(
            account_equity=100000,
            daily_pnl=-1500  # 1.5% loss = 75% of 2% limit
        )
        assert result.is_valid is True
        assert len(result.warnings) > 0
    
    def test_check_position_size_pass(self, risk_checker):
        """Test position size check - pass."""
        result = risk_checker.check_position_size(
            symbol="SPY",
            size=100,
            price=100.0,
            account_equity=100000,
            current_positions={}
        )
        assert result.is_valid is True
    
    def test_check_position_size_fail_too_large(self, risk_checker):
        """Test position size check - fail (too large)."""
        result = risk_checker.check_position_size(
            symbol="SPY",
            size=2000,  # $200k position > 10% of $100k equity
            price=100.0,
            account_equity=100000,
            current_positions={}
        )
        assert result.is_valid is False
        assert "Position size too large" in result.reason
    
    def test_check_position_size_fail_existing(self, risk_checker):
        """Test position size check - fail (existing position)."""
        result = risk_checker.check_position_size(
            symbol="SPY",
            size=100,
            price=100.0,
            account_equity=100000,
            current_positions={"SPY": {"size": 50}}
        )
        assert result.is_valid is False
        assert "Already have position" in result.reason
    
    def test_check_leverage_pass(self, risk_checker):
        """Test leverage check - pass."""
        result = risk_checker.check_leverage(
            account_equity=100000,
            total_position_value=150000  # 1.5x leverage < 2.0
        )
        assert result.is_valid is True
    
    def test_check_leverage_fail(self, risk_checker):
        """Test leverage check - fail."""
        result = risk_checker.check_leverage(
            account_equity=100000,
            total_position_value=250000  # 2.5x leverage > 2.0
        )
        assert result.is_valid is False
        assert "Leverage too high" in result.reason
    
    def test_check_open_positions_count_pass(self, risk_checker):
        """Test open positions count - pass."""
        result = risk_checker.check_open_positions_count(
            open_positions={"SPY": {"size": 100}, "QQQ": {"size": 50}}
        )
        assert result.is_valid is True
    
    def test_check_open_positions_count_fail(self, risk_checker):
        """Test open positions count - fail."""
        positions = {f"SYM{i}": {"size": 100} for i in range(5)}
        result = risk_checker.check_open_positions_count(
            open_positions=positions
        )
        assert result.is_valid is False
        assert "Too many open positions" in result.reason
    
    def test_check_trading_hours_pass(self, risk_checker):
        """Test trading hours check - pass."""
        # Create a time during trading hours (10:00 AM ET)
        tz = pytz.timezone("America/New_York")
        test_time = datetime(2024, 1, 15, 10, 0, 0)  # Monday 10 AM
        test_time = tz.localize(test_time)
        
        result = risk_checker.check_trading_hours(test_time)
        assert result.is_valid is True
    
    def test_check_trading_hours_fail_weekend(self, risk_checker):
        """Test trading hours check - fail (weekend)."""
        tz = pytz.timezone("America/New_York")
        test_time = datetime(2024, 1, 13, 10, 0, 0)  # Saturday
        test_time = tz.localize(test_time)
        
        result = risk_checker.check_trading_hours(test_time)
        assert result.is_valid is False
        assert "weekends" in result.reason.lower()
    
    def test_check_trading_hours_fail_outside_hours(self, risk_checker):
        """Test trading hours check - fail (outside hours)."""
        tz = pytz.timezone("America/New_York")
        test_time = datetime(2024, 1, 15, 8, 0, 0)  # Monday 8 AM (before 9:35)
        test_time = tz.localize(test_time)
        
        result = risk_checker.check_trading_hours(test_time)
        assert result.is_valid is False
        assert "Outside trading hours" in result.reason
    
    def test_check_blackout_days_pass(self, risk_checker):
        """Test blackout days check - pass."""
        tz = pytz.timezone("America/New_York")
        test_date = datetime(2024, 1, 16, 10, 0, 0)  # Regular day
        test_date = tz.localize(test_date)
        
        result = risk_checker.check_blackout_days(test_date)
        assert result.is_valid is True
    
    def test_check_blackout_days_fail(self, risk_checker):
        """Test blackout days check - fail."""
        risk_checker.limits.BLACKOUT_DAYS = ["2024-12-25"]
        tz = pytz.timezone("America/New_York")
        test_date = datetime(2024, 12, 25, 10, 0, 0)
        test_date = tz.localize(test_date)
        
        result = risk_checker.check_blackout_days(test_date)
        assert result.is_valid is False
        assert "Blackout day" in result.reason
    
    def test_check_account_health_pass(self, risk_checker):
        """Test account health check - pass."""
        result = risk_checker.check_account_health(
            account_equity=100000,
            margin_used=20000,
            cash=80000
        )
        assert result.is_valid is True
    
    def test_check_account_health_fail_low_equity(self, risk_checker):
        """Test account health check - fail (low equity)."""
        result = risk_checker.check_account_health(
            account_equity=5000,  # < 10000 minimum
            margin_used=0,
            cash=5000
        )
        assert result.is_valid is False
        assert "Account equity too low" in result.reason
    
    def test_check_risk_reward_ratio_pass(self, risk_checker):
        """Test risk-reward ratio check - pass."""
        result = risk_checker.check_risk_reward_ratio(
            entry_price=100.0,
            stop_loss=95.0,  # $5 risk
            take_profit=110.0,  # $10 reward = 2:1 ratio
            direction="LONG"
        )
        assert result.is_valid is True
    
    def test_check_risk_reward_ratio_fail(self, risk_checker):
        """Test risk-reward ratio check - fail."""
        result = risk_checker.check_risk_reward_ratio(
            entry_price=100.0,
            stop_loss=95.0,  # $5 risk
            take_profit=108.0,  # $8 reward = 1.6:1 ratio < 2:1
            direction="LONG"
        )
        assert result.is_valid is False
        assert "Risk-reward ratio too low" in result.reason
    
    def test_validate_signal_complete_pass(self, risk_checker):
        """Test complete signal validation - pass."""
        import unittest.mock as mock
        
        signal = {
            "symbol": "SPY",
            "direction": "LONG",
            "entry_price": 100.0,
            "stop_loss": 95.0,
            "take_profit": 110.0,
            "size": 100
        }
        
        account_state = {
            "equity": 100000,
            "daily_pnl": 0,
            "weekly_pnl": 0,
            "cash": 100000,
            "margin_used": 0,
            "positions": {}
        }
        
        # Mock trading hours and blackout days checks to always pass
        # (since these depend on current time which varies)
        with mock.patch.object(risk_checker, 'check_trading_hours', return_value=RiskCheckResult(is_valid=True)):
            with mock.patch.object(risk_checker, 'check_blackout_days', return_value=RiskCheckResult(is_valid=True)):
                result = risk_checker.validate_signal(signal, account_state)
                assert result.is_valid is True
    
    def test_validate_signal_complete_fail(self, risk_checker):
        """Test complete signal validation - fail."""
        signal = {
            "symbol": "SPY",
            "direction": "LONG",
            "entry_price": 100.0,
            "stop_loss": 95.0,
            "take_profit": 108.0,  # Low risk-reward
            "size": 100
        }
        
        account_state = {
            "equity": 100000,
            "daily_pnl": -2000,  # Already at daily limit
            "weekly_pnl": 0,
            "cash": 100000,
            "margin_used": 0,
            "positions": {}
        }
        
        result = risk_checker.validate_signal(signal, account_state)
        assert result.is_valid is False


class TestCircuitBreaker:
    """Test CircuitBreaker."""
    
    @pytest.fixture
    def circuit_breaker_factory(self, tmp_path):
        """Factory to create CircuitBreaker instances with temp state file."""
        def _create(**kwargs):
            state_file = tmp_path / "circuit_breaker_state.json"
            return CircuitBreaker(state_file=state_file, **kwargs)
        return _create
    
    def test_consecutive_losses_trigger(self, circuit_breaker_factory):
        """Test circuit breaker triggers on consecutive losses."""
        cb = circuit_breaker_factory(max_consecutive_losses=3)
        
        # Record 3 losses
        cb.record_trade(-100)
        cb.record_trade(-200)
        cb.record_trade(-150)
        
        assert cb.should_halt() is True
        assert cb.state.is_halted is True
        assert "consecutive losses" in cb.state.halt_reason
    
    def test_losses_in_10_trigger(self, circuit_breaker_factory):
        """Test circuit breaker triggers on 5 losses in last 10."""
        cb = circuit_breaker_factory(max_losses_in_10=5)
        
        # Record 5 losses and 5 wins
        for _ in range(5):
            cb.record_trade(-100)
        for _ in range(5):
            cb.record_trade(100)
        
        # Record one more loss (now 6 losses in last 10)
        cb.record_trade(-100)
        
        assert cb.should_halt() is True
    
    def test_manual_override(self, circuit_breaker_factory):
        """Test manual override."""
        cb = circuit_breaker_factory()
        
        cb.set_manual_override(True, "Manual shutdown")
        assert cb.should_halt() is True
        assert cb.state.manual_override is True
        
        cb.set_manual_override(False)
        # After manual override is cleared, state should be reset
        assert cb.state.manual_override is False
        assert cb.state.is_halted is False
        assert cb.should_halt() is False
    
    def test_reset(self, circuit_breaker_factory):
        """Test circuit breaker reset."""
        cb = circuit_breaker_factory()
        
        cb.record_trade(-100)
        cb.record_trade(-200)
        cb.record_trade(-150)
        
        assert cb.should_halt() is True
        
        cb.reset()
        assert cb.state.is_halted is False
        assert cb.state.manual_override is False

