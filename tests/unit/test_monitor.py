"""Unit tests for the agent self-monitor.

Covers the fix for the original ``self_monitor.py``, whose SQL join
(``Trade.id == AgentDecision.signal_id``) could never match and silently
made ``approved_pnl`` always zero. This version tracks outcomes purely
in-memory via ``update_trade_outcome()``.
"""

from datetime import datetime, timezone
from decimal import Decimal

from core.enums import AgentStatus, Side
from core.types import AgentVerdict, TradeIntent
from agentic.monitor import AgentSelfMonitor


def make_intent() -> TradeIntent:
    return TradeIntent(
        instrument_id="SPY",
        side=Side.LONG,
        entry_price=Decimal("100.0"),
        stop_loss=Decimal("95.0"),
        take_profit=Decimal("110.0"),
        requested_qty=Decimal("100"),
        confidence=0.8,
        strategy_id="test",
        timeframe="5min",
        generated_at=datetime.now(timezone.utc),
    )


def make_verdict(status: AgentStatus, size_multiplier: float) -> AgentVerdict:
    return AgentVerdict(
        status=status,
        size_multiplier=size_multiplier,
        reasoning="test",
        confidence=0.8,
        warnings=[],
    )


class TestAgentSelfMonitor:
    def test_approved_pnl_accumulates_from_recorded_outcomes(self):
        monitor = AgentSelfMonitor()
        monitor.record_decision(make_intent(), make_verdict(AgentStatus.APPROVE, 1.0), trade_id="t1")
        monitor.record_decision(make_intent(), make_verdict(AgentStatus.APPROVE, 1.0), trade_id="t2")
        monitor.update_trade_outcome("t1", 150.0)
        monitor.update_trade_outcome("t2", -50.0)

        metrics = monitor.calculate_metrics(
            start_date=datetime(2000, 1, 1),
            end_date=datetime(2100, 1, 1),
        )

        assert metrics.approved_trades == 2
        assert metrics.approved_pnl == 100.0
        assert metrics.avg_approved_pnl == 50.0

    def test_metrics_without_outcomes_are_zero_not_crashing(self):
        monitor = AgentSelfMonitor()
        monitor.record_decision(make_intent(), make_verdict(AgentStatus.REJECT, 0.0))

        metrics = monitor.calculate_metrics(
            start_date=datetime(2000, 1, 1),
            end_date=datetime(2100, 1, 1),
        )

        assert metrics.rejected_trades == 1
        assert metrics.approved_pnl == 0.0

    def test_should_flag_for_review_requires_minimum_sample(self):
        monitor = AgentSelfMonitor()
        for _ in range(5):
            monitor.record_decision(make_intent(), make_verdict(AgentStatus.REJECT, 0.0))
        assert monitor.should_flag_for_review() is False
