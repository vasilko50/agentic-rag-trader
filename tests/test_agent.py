"""
Unit tests for agent.
"""

import pytest
import asyncio
from datetime import datetime
from unittest.mock import Mock, AsyncMock, patch

from agentic_rag.agent_decision import AgentDecision
from agentic_rag.agent import TradingAgent
from agentic_rag.fallback_rule_engine import FallbackRuleEngine
from agentic_rag.context_builder import ContextBuilder
from agentic_rag.rag_store import RAGStore
from strategy.signal import Signal


class TestAgentDecision:
    """Test AgentDecision data structure."""
    
    def test_agent_decision_creation(self):
        """Test agent decision creation."""
        decision = AgentDecision(
            status="APPROVE",
            size_multiplier=1.0,
            reasoning="All checks passed",
            confidence=0.85,
            warnings=[]
        )
        
        assert decision.status == "APPROVE"
        assert decision.size_multiplier == 1.0
        assert decision.confidence == 0.85
    
    def test_agent_decision_downgrade(self):
        """Test downgrade decision."""
        decision = AgentDecision(
            status="DOWNGRADE",
            size_multiplier=0.5,
            reasoning="Reduce size due to uncertainty",
            confidence=0.7,
            warnings=["High volatility"]
        )
        
        assert decision.status == "DOWNGRADE"
        assert decision.size_multiplier == 0.5
    
    def test_agent_decision_validation(self):
        """Test decision validation."""
        # APPROVE should force size_multiplier to 1.0
        decision = AgentDecision(
            status="APPROVE",
            size_multiplier=0.5,  # Will be corrected
            reasoning="Test",
            confidence=0.8,
            warnings=[]
        )
        
        assert decision.size_multiplier == 1.0
        
        # REJECT should force size_multiplier to 0.0
        decision = AgentDecision(
            status="REJECT",
            size_multiplier=0.5,  # Will be corrected
            reasoning="Test",
            confidence=0.8,
            warnings=[]
        )
        
        assert decision.size_multiplier == 0.0


class TestFallbackRuleEngine:
    """Test Fallback Rule Engine."""
    
    @pytest.fixture
    def fallback_engine(self):
        """Create fallback engine."""
        return FallbackRuleEngine()
    
    @pytest.fixture
    def signal(self):
        """Create test signal."""
        return Signal(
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
    
    def test_fallback_approve(self, fallback_engine, signal):
        """Test fallback approval."""
        context = {
            "account_equity": 100000,
            "daily_pnl": 0,
            "current_positions": {},
            "market_regime": "range_bound_low_vol"
        }
        
        market_state = {"vix": 20}
        
        decision = fallback_engine.decide(signal, context, market_state)
        
        assert decision.status in ["APPROVE", "DOWNGRADE"]
        assert decision.llm_model == "fallback_rule_engine"
    
    def test_fallback_reject_high_vix(self, fallback_engine, signal):
        """Test fallback rejection due to high VIX."""
        context = {
            "account_equity": 100000,
            "daily_pnl": 0,
            "current_positions": {}
        }
        
        market_state = {"vix": 35}  # Above threshold
        
        decision = fallback_engine.decide(signal, context, market_state)
        
        assert decision.status == "REJECT"
        assert "VIX" in decision.reasoning
    
    def test_fallback_reject_low_rr(self, fallback_engine):
        """Test fallback rejection due to low risk-reward."""
        signal = Signal(
            symbol="SPY",
            direction="LONG",
            entry_price=100.0,
            stop_loss=95.0,
            take_profit=108.0,  # 1.6:1 ratio < 2:1
            size=100,
            confidence=0.8,
            reason="Test",
            timestamp=datetime.utcnow(),
            strategy_name="test",
            risk_reward_ratio=0,
            max_loss_dollars=0,
            entry_conditions={}
        )
        
        context = {
            "account_equity": 100000,
            "daily_pnl": 0,
            "current_positions": {}
        }
        
        market_state = {"vix": 20}
        
        decision = fallback_engine.decide(signal, context, market_state)
        
        assert decision.status == "REJECT"
        assert "risk-reward" in decision.reasoning.lower()


class TestTradingAgent:
    """Test Trading Agent."""
    
    @pytest.fixture
    def rag_store(self, tmp_path):
        """Create RAG store."""
        return RAGStore(persist_directory=str(tmp_path / "rag_store"))
    
    @pytest.fixture
    def context_builder(self, rag_store):
        """Create context builder."""
        return ContextBuilder(rag_store=rag_store)
    
    @pytest.fixture
    def agent(self, context_builder):
        """Create agent (without LLM)."""
        return TradingAgent(
            context_builder=context_builder,
            llm_provider="openai",
            api_key=None  # Will use fallback
        )
    
    @pytest.fixture
    def signal(self):
        """Create test signal."""
        return Signal(
            symbol="SPY",
            direction="LONG",
            entry_price=100.0,
            stop_loss=95.0,
            take_profit=110.0,
            size=100,
            confidence=0.8,
            reason="Test signal",
            timestamp=datetime.utcnow(),
            strategy_name="mean_reversion",
            risk_reward_ratio=0,
            max_loss_dollars=0,
            entry_conditions={}
        )
    
    @pytest.mark.asyncio
    async def test_agent_fallback_mode(self, agent, signal):
        """Test agent in fallback mode (no LLM)."""
        context = {
            "account_equity": 100000,
            "daily_pnl": 0,
            "current_positions": {},
            "market_regime": "range_bound_low_vol"
        }
        
        market_state = {"vix": 20}
        
        decision = await agent.decide(signal, context, market_state)
        
        assert decision.status in ["APPROVE", "REJECT", "DOWNGRADE"]
        assert decision.llm_model == "fallback_rule_engine"
    
    @pytest.mark.asyncio
    async def test_agent_caching(self, agent, signal):
        """Test agent response caching."""
        context = {
            "account_equity": 100000,
            "daily_pnl": 0,
            "current_positions": {}
        }
        
        # First call
        decision1 = await agent.decide(signal, context)
        
        # Second call (should use cache)
        decision2 = await agent.decide(signal, context)
        
        # Should be the same decision
        assert decision1.status == decision2.status
    
    def test_agent_rate_limiting(self, agent):
        """Test rate limiting."""
        # Fill up rate limit
        for _ in range(25):  # More than max (20)
            agent._record_call()
        
        # Should be at limit
        assert not agent._check_rate_limit()
    
    def test_agent_cost_stats(self, agent):
        """Test cost statistics."""
        agent.total_calls = 10
        agent.total_tokens_used = 5000
        
        stats = agent.get_cost_stats()
        
        assert stats["total_calls"] == 10
        assert stats["total_tokens"] == 5000
        assert stats["avg_tokens_per_call"] == 500

