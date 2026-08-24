"""Database schema — audit trail only.

Migration plan §4.4: order/position/market-data persistence moved to
Nautilus's own ``Cache`` (live) and ``ParquetDataCatalog`` (historical
bars/ticks) — see ``runners/backfill_catalog.py``. The only thing that
survives in a hand-rolled SQL schema is the audit trail Nautilus has no
concept of: what the agentic layer decided, why, and what it was shown
when it decided.

These six tables are written through ``observability/audit_log.py``,
never directly.
"""

from sqlalchemy import (
    create_engine, Column, Integer, String, Float, Boolean, DateTime, Text, Index
)
from sqlalchemy.ext.declarative import declarative_base
from datetime import datetime

Base = declarative_base()


class AgentDecisionRecord(Base):
    """Every APPROVE/REJECT/DOWNGRADE verdict issued by the agentic
    reviewer (LLM or fallback), for a given TradeIntent."""
    __tablename__ = "agent_decisions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    timestamp = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    instrument_id = Column(String(50), nullable=False, index=True)
    side = Column(String(10), nullable=False)  # LONG or SHORT
    strategy_id = Column(String(50))
    status = Column(String(20), nullable=False)  # APPROVE, REJECT, DOWNGRADE
    size_multiplier = Column(Float)
    reasoning = Column(Text)
    confidence = Column(Float)
    warnings = Column(Text)  # JSON-encoded list[str]
    model_name = Column(String(50))
    tokens_used = Column(Integer)
    latency_ms = Column(Integer)
    cache_hit = Column(Boolean, default=False)

    __table_args__ = (
        Index("idx_agent_decisions_instrument_time", "instrument_id", "timestamp"),
    )


class RagContextLog(Base):
    """What the agentic reviewer was actually shown when it decided —
    the RAG retrieval provenance for a given decision, for audit and for
    debugging a bad verdict after the fact."""
    __tablename__ = "rag_context_log"

    id = Column(Integer, primary_key=True, autoincrement=True)
    timestamp = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    instrument_id = Column(String(50), nullable=False, index=True)
    strategy_id = Column(String(50))
    playbook_doc_ids = Column(Text)  # JSON-encoded list[str]
    playbook_versions = Column(Text)  # JSON-encoded list[str]
    similar_trade_ids = Column(Text)  # JSON-encoded list[str]
    market_regime = Column(String(30))
    context_summary = Column(Text)


class RiskVerdictRecord(Base):
    """Every hard-risk-engine check, pre- and post-review (migration
    plan §4.8 — the post-check is mandatory and always logged, since a
    silently-skipped post-check would be exactly the kind of regression
    this table exists to catch)."""
    __tablename__ = "risk_verdicts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    timestamp = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    instrument_id = Column(String(50), nullable=False, index=True)
    side = Column(String(10), nullable=False)
    stage = Column(String(10), nullable=False)  # "PRE" | "POST"
    approved = Column(Boolean, nullable=False)
    approved_qty = Column(Float)
    reason = Column(Text)
    warnings = Column(Text)  # JSON-encoded list[str]


class RegimeSnapshot(Base):
    """Detected market regime at a point in time."""
    __tablename__ = "regime_snapshots"

    id = Column(Integer, primary_key=True, autoincrement=True)
    timestamp = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    instrument_id = Column(String(50), index=True)
    regime = Column(String(30), nullable=False)
    confidence = Column(Float)
    reasoning = Column(Text)
    source = Column(String(20))  # "llm" | "heuristic"


class FallbackEvent(Base):
    """Every time the fallback rule engine was used instead of the LLM
    reviewer, and why — feeds the "fallback entry rate" metric called
    out in migration plan §4 (Phase 4 sandbox monitoring)."""
    __tablename__ = "fallback_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    timestamp = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    instrument_id = Column(String(50), index=True)
    reason = Column(String(30), nullable=False)  # timeout | llm_error | invalid_response | rate_limit | llm_unavailable
    detail = Column(Text)


class LlmTelemetry(Base):
    """Raw LLM call telemetry: latency, tokens, success/failure —
    independent of the resulting AgentDecisionRecord, so cost/latency/
    error-rate can be tracked even for calls that never produced a
    usable verdict."""
    __tablename__ = "llm_telemetry"

    id = Column(Integer, primary_key=True, autoincrement=True)
    timestamp = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    model_name = Column(String(50))
    latency_ms = Column(Integer)
    tokens_used = Column(Integer)
    success = Column(Boolean, nullable=False)
    error = Column(Text)


def create_tables(engine):
    """
    Create all database tables.

    Args:
        engine: SQLAlchemy engine
    """
    Base.metadata.create_all(engine)


def drop_tables(engine):
    """
    Drop all database tables (use with caution!).

    Args:
        engine: SQLAlchemy engine
    """
    Base.metadata.drop_all(engine)
