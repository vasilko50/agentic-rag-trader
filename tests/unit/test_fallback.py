"""Unit tests for the fallback rule engine."""

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from core.enums import AgentStatus, Side
from core.types import TradeIntent
from agentic.fallback import FallbackRuleEngine


def make_intent(take_profit=Decimal("110.0")) -> TradeIntent:
    return TradeIntent(
        instrument_id="SPY",
        side=Side.LONG,
        entry_price=Decimal("100.0"),
        stop_loss=Decimal("95.0"),
        take_profit=take_profit,
        requested_qty=Decimal("100"),
        confidence=0.8,
        strategy_id="test",
        timeframe="5min",
        generated_at=datetime.now(timezone.utc),
    )


class TestFallbackRuleEngine:
    @pytest.fixture
    def engine(self):
        return FallbackRuleEngine()

    def test_approve_or_downgrade_on_clean_signal(self, engine):
        intent = make_intent()
        context = {
            "account_equity": 100000,
            "daily_pnl": 0,
            "current_positions": {},
            "market_regime": "range_bound_low_vol",
        }
        verdict = engine.decide(intent, context, {"vix": 20})
        assert verdict.status in (AgentStatus.APPROVE, AgentStatus.DOWNGRADE)
        assert verdict.model_name == "fallback_rule_engine"

    def test_reject_on_high_vix(self, engine):
        intent = make_intent()
        context = {"account_equity": 100000, "daily_pnl": 0, "current_positions": {}}
        verdict = engine.decide(intent, context, {"vix": 35})
        assert verdict.status is AgentStatus.REJECT
        assert "VIX" in verdict.reasoning

    def test_reject_on_low_risk_reward(self, engine):
        intent = make_intent(take_profit=Decimal("108.0"))  # 1.6:1
        context = {"account_equity": 100000, "daily_pnl": 0, "current_positions": {}}
        verdict = engine.decide(intent, context, {"vix": 20})
        assert verdict.status is AgentStatus.REJECT
        assert "risk-reward" in verdict.reasoning.lower()

    def test_reject_on_existing_position(self, engine):
        intent = make_intent()
        context = {
            "account_equity": 100000,
            "daily_pnl": 0,
            "current_positions": {"SPY": {"qty": 50}},
        }
        verdict = engine.decide(intent, context, {"vix": 20})
        assert verdict.status is AgentStatus.REJECT
