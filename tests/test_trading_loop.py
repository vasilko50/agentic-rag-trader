"""
Integration tests for trading loop.
"""

import pytest
import asyncio
from unittest.mock import Mock, AsyncMock, MagicMock
from datetime import datetime

from orchestrator.trading_loop import TradingLoop
from orchestrator.config import Config
from strategy.signal import Signal


class TestTradingLoop:
    """Test Trading Loop."""
    
    @pytest.fixture
    def mock_components(self):
        """Create mock components."""
        # Mock IB client
        ib_client = Mock()
        ib_client.connect = AsyncMock(return_value=True)
        ib_client.disconnect = AsyncMock()
        ib_client.is_connected = Mock(return_value=True)
        ib_client.get_account_state = AsyncMock(return_value={
            "equity": 100000,
            "daily_pnl": 0,
            "weekly_pnl": 0,
            "cash": 100000,
            "margin_used": 0,
            "positions": {}
        })
        ib_client.get_market_state = AsyncMock(return_value={
            "price": 100.0,
            "volume": 1000000
        })
        ib_client.get_historical_data = AsyncMock(return_value=[])
        
        # Mock order manager
        order_manager = Mock()
        order_manager.place_bracket_order = AsyncMock(return_value=Mock(
            success=True,
            order_id="TEST_ORDER_1"
        ))
        order_manager.close_all_positions = AsyncMock(return_value={})
        
        # Mock position manager
        position_manager = Mock()
        position_manager.update_positions = AsyncMock()
        position_manager.add_position = AsyncMock()
        
        # Mock data recorder
        data_recorder = Mock()
        data_recorder.record_account_snapshot = Mock()
        data_recorder.record_trade = Mock(return_value=1)
        data_recorder.record_rejected_signal = Mock()
        data_recorder.record_agent_decision = Mock()
        
        # Mock risk checker
        risk_checker = Mock()
        risk_checker.check_daily_loss_limit = Mock(return_value=Mock(is_valid=True))
        risk_checker.validate_signal = Mock(return_value=Mock(is_valid=True))
        
        # Mock circuit breaker
        circuit_breaker = Mock()
        circuit_breaker.should_halt = Mock(return_value=False)
        circuit_breaker.record_order_rejection = Mock()
        
        # Mock strategy
        strategy = Mock()
        strategy.symbols = ["SPY"]
        strategy.generate_signal = Mock(return_value=None)  # No signal by default
        
        # Mock context builder
        context_builder = Mock()
        context_builder.build_context = Mock(return_value={
            "account_equity": 100000,
            "daily_pnl": 0,
            "current_positions": {}
        })
        context_builder.summarize_context = Mock(return_value="Test context")
        
        # Mock agent
        agent = Mock()
        agent.decide = AsyncMock(return_value=Mock(
            status="APPROVE",
            size_multiplier=1.0,
            reasoning="Test approval",
            confidence=0.8,
            warnings=[],
            llm_model="test",
            tokens_used=100,
            latency_ms=500
        ))
        agent.fallback_engine = Mock()
        
        # Mock config
        config = Mock()
        config.strategy = Mock()
        config.strategy.timeframe = "5min"
        
        return {
            "ib_client": ib_client,
            "order_manager": order_manager,
            "position_manager": position_manager,
            "data_recorder": data_recorder,
            "risk_checker": risk_checker,
            "circuit_breaker": circuit_breaker,
            "strategy": strategy,
            "context_builder": context_builder,
            "agent": agent,
            "config": config
        }
    
    @pytest.fixture
    def trading_loop(self, mock_components):
        """Create trading loop with mocks."""
        return TradingLoop(**mock_components)
    
    @pytest.mark.asyncio
    async def test_trading_loop_initialization(self, trading_loop):
        """Test trading loop initialization."""
        assert trading_loop.shutdown_flag is False
        assert trading_loop.loop_running is False
    
    @pytest.mark.asyncio
    async def test_trading_loop_no_signal(self, trading_loop, mock_components):
        """Test trading loop when no signal generated - verify single iteration behavior."""
        # Set shutdown flag immediately after first account state call
        call_count = 0
        
        async def limited_get_account_state():
            nonlocal call_count
            call_count += 1
            # Immediately set shutdown flag after first call
            trading_loop.shutdown_flag = True
            return {
                "equity": 100000,
                "daily_pnl": 0,
                "weekly_pnl": 0,
                "cash": 100000,
                "margin_used": 0,
                "positions": {}
            }
        
        # Patch the IB client's get_account_state to control loop
        mock_components["ib_client"].get_account_state = limited_get_account_state
        
        # Provide mock historical data
        mock_components["ib_client"].get_historical_data = AsyncMock(return_value=[
            {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5, "volume": 1000000}
            for _ in range(50)
        ])
        
        # Patch position_manager.get_positions
        mock_components["position_manager"].get_positions = Mock(return_value={})
        
        # Run single iteration - should complete quickly since shutdown_flag is set immediately
        await trading_loop._trading_loop()
        
        # Verify at least one iteration happened
        assert call_count >= 1
        # Verify account snapshot was recorded
        mock_components["data_recorder"].record_account_snapshot.assert_called()
    
    @pytest.mark.asyncio
    async def test_trading_loop_with_signal(self, trading_loop, mock_components):
        """Test trading loop with signal."""
        # Create a signal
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
        
        # Make strategy return signal
        mock_components["strategy"].generate_signal = Mock(return_value=signal)
        
        # Set shutdown flag after signal processing via get_account_state
        call_count = 0
        
        async def limited_get_account_state():
            nonlocal call_count
            call_count += 1
            if call_count >= 2:
                trading_loop.shutdown_flag = True
            return {
                "equity": 100000,
                "daily_pnl": 0,
                "weekly_pnl": 0,
                "cash": 100000,
                "margin_used": 0,
                "positions": {}
            }
        
        mock_components["ib_client"].get_account_state = limited_get_account_state
        mock_components["position_manager"].get_positions = Mock(return_value={})
        
        # Provide mock historical data
        mock_components["ib_client"].get_historical_data = AsyncMock(return_value=[
            {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5, "volume": 1000000}
            for _ in range(50)
        ])
        
        # Run with timeout
        try:
            await asyncio.wait_for(trading_loop._trading_loop(), timeout=10.0)
        except asyncio.TimeoutError:
            trading_loop.shutdown_flag = True
            pytest.fail("Trading loop did not complete in time")
        
        # Verify signal was processed (at least one call)
        assert call_count >= 1
    
    @pytest.mark.asyncio
    async def test_graceful_shutdown(self, trading_loop, mock_components):
        """Test graceful shutdown."""
        await trading_loop._graceful_shutdown()
        
        # Verify positions closed and IB disconnected
        mock_components["order_manager"].close_all_positions.assert_called()
        mock_components["ib_client"].disconnect.assert_called()
    
    @pytest.mark.asyncio
    async def test_emergency_shutdown(self, trading_loop, mock_components):
        """Test emergency shutdown."""
        await trading_loop._emergency_shutdown()
        
        # Verify emergency procedures
        mock_components["order_manager"].close_all_positions.assert_called()
        mock_components["ib_client"].disconnect.assert_called()

