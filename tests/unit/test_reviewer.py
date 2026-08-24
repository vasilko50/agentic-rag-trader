"""Unit tests for the agentic reviewer (LLM client absent -> fallback path)."""

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from core.enums import AgentStatus, Side
from core.types import TradeIntent
from agentic.context import ContextBuilder
from agentic.rag_store import RAGStore
from agentic.reviewer import AgenticReviewer, _account_risk_bucket, _volatility_bucket


@pytest.fixture
def rag_store(tmp_path):
    return RAGStore(persist_directory=str(tmp_path / "rag_store"))


@pytest.fixture
def context_builder(rag_store):
    return ContextBuilder(rag_store=rag_store)


@pytest.fixture
def reviewer(context_builder):
    # api_key=None with no OPENAI_API_KEY in the environment -> falls
    # back to the rule engine deterministically for these tests.
    return AgenticReviewer(context_builder=context_builder, llm_provider="openai", api_key=None)


@pytest.fixture
def intent():
    return TradeIntent(
        instrument_id="SPY",
        side=Side.LONG,
        entry_price=Decimal("100.0"),
        stop_loss=Decimal("95.0"),
        take_profit=Decimal("110.0"),
        requested_qty=Decimal("100"),
        confidence=0.8,
        strategy_id="mean_reversion",
        timeframe="5min",
        generated_at=datetime.now(timezone.utc),
        features={"atr": Decimal("2.0")},
    )


class TestBucketing:
    def test_volatility_buckets(self):
        assert _volatility_bucket(0.5) == "low"
        assert _volatility_bucket(2.0) == "medium"
        assert _volatility_bucket(5.0) == "high"

    def test_account_risk_buckets(self):
        assert _account_risk_bucket(0.1) == "green"
        assert _account_risk_bucket(1.0) == "yellow"
        assert _account_risk_bucket(2.0) == "red"


class TestAgenticReviewer:
    @pytest.mark.asyncio
    async def test_review_falls_back_without_llm(self, reviewer, intent):
        context = {
            "account_equity": 100000,
            "daily_pnl": 0,
            "current_positions": {},
            "market_regime": "range_bound_low_vol",
        }
        verdict = await reviewer.review(intent, context, {"vix": 20})
        assert verdict.status in (AgentStatus.APPROVE, AgentStatus.REJECT, AgentStatus.DOWNGRADE)
        assert verdict.model_name == "fallback_rule_engine"

    def test_cache_key_changes_with_regime(self, reviewer, intent):
        ctx_a = {"account_equity": 100000, "daily_pnl": 0, "market_regime": "range_bound_low_vol", "playbook_rules": []}
        ctx_b = {"account_equity": 100000, "daily_pnl": 0, "market_regime": "news_driven", "playbook_rules": []}
        assert reviewer._cache_key(intent, ctx_a) != reviewer._cache_key(intent, ctx_b)

    def test_cache_key_changes_with_account_risk_bucket(self, reviewer, intent):
        ctx_safe = {"account_equity": 100000, "daily_pnl": 0, "market_regime": "x", "playbook_rules": []}
        ctx_risky = {"account_equity": 100000, "daily_pnl": -3000, "market_regime": "x", "playbook_rules": []}
        assert reviewer._cache_key(intent, ctx_safe) != reviewer._cache_key(intent, ctx_risky)

    def test_rate_limiting(self, reviewer):
        for _ in range(25):  # more than the default max (20)
            reviewer._record_call()
        assert not reviewer._check_rate_limit()

    def test_cost_stats(self, reviewer):
        reviewer.total_calls = 10
        reviewer.total_tokens_used = 5000
        stats = reviewer.get_cost_stats()
        assert stats["total_calls"] == 10
        assert stats["avg_tokens_per_call"] == 500
