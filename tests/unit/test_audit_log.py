"""Unit tests for the audit log writer API (narrowed database schema)."""

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from core.enums import AgentStatus, Side
from core.types import AgentVerdict, RiskVerdict, TradeIntent
from database.db_manager import DatabaseManager
from database.schema import AgentDecisionRecord, FallbackEvent, RiskVerdictRecord
from observability.audit_log import AuditLog


@pytest.fixture
def db_manager(tmp_path):
    return DatabaseManager(db_path=str(tmp_path / "audit_test.db"), db_type="sqlite")


@pytest.fixture
def audit_log(db_manager):
    return AuditLog(db_manager)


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
    )


class TestAuditLog:
    def test_record_agent_decision_persists(self, audit_log, db_manager, intent):
        verdict = AgentVerdict(
            status=AgentStatus.APPROVE,
            size_multiplier=1.0,
            reasoning="All checks passed",
            confidence=0.9,
            warnings=[],
            model_name="gpt-test",
        )

        audit_log.record_agent_decision(intent, verdict, cache_hit=True)

        with db_manager.get_session() as session:
            rows = session.query(AgentDecisionRecord).all()
            assert len(rows) == 1
            assert rows[0].instrument_id == "SPY"
            assert rows[0].status == "APPROVE"
            assert rows[0].cache_hit is True

    def test_record_risk_verdict_requires_valid_stage(self, audit_log, intent):
        verdict = RiskVerdict(approved=True, approved_qty=Decimal("100"))
        with pytest.raises(ValueError):
            audit_log.record_risk_verdict(intent, verdict, stage="SIDEWAYS")

    def test_record_risk_verdict_persists_both_stages(self, audit_log, db_manager, intent):
        pre = RiskVerdict(approved=True, approved_qty=Decimal("100"))
        post = RiskVerdict(approved=False, reason="daily loss limit hit after downgrade")

        audit_log.record_risk_verdict(intent, pre, stage="PRE")
        audit_log.record_risk_verdict(intent, post, stage="POST")

        with db_manager.get_session() as session:
            rows = session.query(RiskVerdictRecord).order_by(RiskVerdictRecord.id).all()
            assert [r.stage for r in rows] == ["PRE", "POST"]
            assert rows[1].approved is False

    def test_record_fallback_event_persists(self, audit_log, db_manager):
        audit_log.record_fallback_event(reason="timeout", detail="LLM timeout after 10s", instrument_id="SPY")

        with db_manager.get_session() as session:
            rows = session.query(FallbackEvent).all()
            assert len(rows) == 1
            assert rows[0].reason == "timeout"

    def test_recording_failure_does_not_raise(self, intent):
        """Audit logging must fail open: a broken DB must not take down
        the caller (the trading pipeline)."""

        class BrokenDbManager:
            def get_session(self):
                raise RuntimeError("db is down")

        audit_log = AuditLog(BrokenDbManager())
        verdict = AgentVerdict(
            status=AgentStatus.REJECT,
            size_multiplier=0.0,
            reasoning="test",
            confidence=0.5,
            warnings=[],
        )

        audit_log.record_agent_decision(intent, verdict)  # must not raise
