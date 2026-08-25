"""Audit log — the writer API on top of the narrowed ``database/schema.py``.

Every decision the risk/agentic layer makes is written here, regardless
of whether the run is a backtest, sandbox, or live session. Nothing in
``risk/`` or ``agentic/`` talks to the database directly — this is the
one seam where that happens, called by ``nautilus_integration/strategy.py``
(Phase 3).

Recording never raises into the caller: an audit-log failure must not
take down the trading pipeline. This mirrors the split used everywhere
else in this system — fail *closed* for trading decisions, fail *open*
(log and continue) for observability.
"""

import json
from datetime import datetime
from typing import Any, Mapping, Optional

from loguru import logger

from core.types import AgentVerdict, RiskVerdict, TradeIntent
from database.db_manager import DatabaseManager
from database.schema import (
    AgentDecisionRecord,
    FallbackEvent,
    LlmTelemetry,
    RagContextLog,
    RegimeSnapshot,
    RiskVerdictRecord,
)


class AuditLog:
    """Records every risk/agentic decision to the narrowed audit DB."""

    def __init__(self, db_manager: DatabaseManager):
        self.db = db_manager

    def record_agent_decision(
        self,
        intent: TradeIntent,
        verdict: AgentVerdict,
        cache_hit: bool = False,
        timestamp: Optional[datetime] = None,
    ) -> None:
        record = AgentDecisionRecord(
            timestamp=timestamp or datetime.utcnow(),
            instrument_id=intent.instrument_id,
            side=intent.side.value,
            strategy_id=intent.strategy_id,
            status=verdict.status.value,
            size_multiplier=verdict.size_multiplier,
            reasoning=verdict.reasoning,
            confidence=verdict.confidence,
            warnings=json.dumps(verdict.warnings),
            model_name=verdict.model_name,
            tokens_used=verdict.tokens_used,
            latency_ms=verdict.latency_ms,
            cache_hit=cache_hit,
        )
        self._save(record, "agent decision")

    def record_rag_context(
        self,
        intent: TradeIntent,
        context: Mapping[str, Any],
        timestamp: Optional[datetime] = None,
    ) -> None:
        playbook_rules = context.get("playbook_rules", [])
        similar_trades = context.get("similar_past_trades", [])
        record = RagContextLog(
            timestamp=timestamp or datetime.utcnow(),
            instrument_id=intent.instrument_id,
            strategy_id=intent.strategy_id,
            playbook_doc_ids=json.dumps(
                [r["source"] for r in playbook_rules if r.get("source")]
            ),
            playbook_versions=json.dumps(sorted({
                str(r.get("playbook_version"))
                for r in playbook_rules
                if r.get("playbook_version")
            })),
            similar_trade_ids=json.dumps(
                [
                    r["metadata"]["id"]
                    for r in similar_trades
                    if r.get("metadata", {}).get("id")
                ]
            ),
            market_regime=context.get("market_regime"),
            context_summary=context.get("summary"),
        )
        self._save(record, "RAG context")

    def record_risk_verdict(
        self,
        intent: TradeIntent,
        verdict: RiskVerdict,
        stage: str,
        timestamp: Optional[datetime] = None,
    ) -> None:
        """``stage`` is ``"PRE"`` (before the agentic reviewer) or
        ``"POST"`` (the mandatory re-check after any DOWNGRADE — see
        migration plan §4.8). Always log both; a missing POST row for a
        DOWNGRADE'd trade is exactly the kind of regression this table
        exists to catch."""
        if stage not in ("PRE", "POST"):
            raise ValueError(f"stage must be 'PRE' or 'POST', got {stage!r}")

        record = RiskVerdictRecord(
            timestamp=timestamp or datetime.utcnow(),
            instrument_id=intent.instrument_id,
            side=intent.side.value,
            stage=stage,
            approved=verdict.approved,
            approved_qty=float(verdict.approved_qty) if verdict.approved_qty is not None else None,
            reason=verdict.reason,
            warnings=json.dumps(verdict.warnings),
        )
        self._save(record, f"{stage} risk verdict")

    def record_regime_snapshot(
        self,
        regime: str,
        confidence: float,
        reasoning: str,
        source: str,
        instrument_id: Optional[str] = None,
        timestamp: Optional[datetime] = None,
    ) -> None:
        record = RegimeSnapshot(
            timestamp=timestamp or datetime.utcnow(),
            instrument_id=instrument_id,
            regime=regime,
            confidence=confidence,
            reasoning=reasoning,
            source=source,
        )
        self._save(record, "regime snapshot")

    def record_fallback_event(
        self,
        reason: str,
        detail: str = "",
        instrument_id: Optional[str] = None,
        timestamp: Optional[datetime] = None,
    ) -> None:
        record = FallbackEvent(
            timestamp=timestamp or datetime.utcnow(),
            instrument_id=instrument_id,
            reason=reason,
            detail=detail,
        )
        self._save(record, "fallback event")

    def record_llm_telemetry(
        self,
        model_name: Optional[str],
        success: bool,
        latency_ms: Optional[int] = None,
        tokens_used: Optional[int] = None,
        error: Optional[str] = None,
        timestamp: Optional[datetime] = None,
    ) -> None:
        record = LlmTelemetry(
            timestamp=timestamp or datetime.utcnow(),
            model_name=model_name,
            latency_ms=latency_ms,
            tokens_used=tokens_used,
            success=success,
            error=error,
        )
        self._save(record, "LLM telemetry")

    def _save(self, record: Any, label: str) -> None:
        try:
            with self.db.get_session() as session:
                session.add(record)
        except Exception as e:
            logger.error(f"Failed to record {label}: {e}")
