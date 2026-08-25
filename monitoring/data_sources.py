"""Dashboard data access — kept out of monitoring/dashboard.py so the
loaders are testable without a Streamlit runtime, and so no Streamlit
call (st.error, st.cache) leaks into the data layer.

Three sources, because the system genuinely has three (see the audit in
this repo's history):

* the shared audit SQLite DB (agent decisions, risk verdicts, fallback
  events) — the *decision* record;
* the portfolio heartbeat JSON written by monitoring/heartbeat.py — the
  live account/position state, which lives only in Nautilus's Cache;
* the circuit breaker state JSON — halt status.

Every loader returns empty/None on missing data rather than inventing a
value. The dashboard renders "N/A" from that; it must never show a
plausible-looking placeholder number for an account it cannot read.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import pandas as pd
from sqlalchemy import create_engine

DEFAULT_AUDIT_DB = "./data/paper_audit/paper.db"
DEFAULT_HEARTBEAT = "./data/paper_heartbeat.json"
DEFAULT_CB_STATE = "./data/circuit_breaker_state.json"

# How stale the heartbeat may be before the node counts as down. The
# heartbeat interval is 30s by default, so 3 missed writes.
HEARTBEAT_STALE_SECS = 100


def audit_db_path() -> str:
    return os.environ.get("PAPER_AUDIT_DB", DEFAULT_AUDIT_DB)


def heartbeat_path() -> str:
    return os.environ.get("PAPER_HEARTBEAT", DEFAULT_HEARTBEAT)


def _read_sql(db_path: str, table: str, days: int) -> pd.DataFrame:
    """Read one audit table, newest first, restricted to the last N days.

    Read-only URI so a dashboard bug can never write to the DB the live
    node is writing, and no table creation is attempted (unlike
    DatabaseManager, which creates the schema on connect).
    """
    path = Path(db_path)
    if not path.exists():
        return pd.DataFrame()
    uri = f"sqlite:///file:{path.resolve().as_posix()}?mode=ro&uri=true"
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(sep=" ")
    try:
        engine = create_engine(uri)
        with engine.connect() as conn:
            df = pd.read_sql(
                f"SELECT * FROM {table} WHERE timestamp >= :cutoff ORDER BY timestamp DESC",
                conn,
                params={"cutoff": cutoff},
            )
        engine.dispose()
    except Exception:
        # Table absent (older DB) or locked — an empty frame is the
        # honest answer; the caller shows "no data".
        return pd.DataFrame()
    if "timestamp" in df.columns and not df.empty:
        df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True, errors="coerce")
    return df


def load_agent_decisions(db_path: str, days: int = 7) -> pd.DataFrame:
    return _read_sql(db_path, "agent_decisions", days)


def load_risk_verdicts(db_path: str, days: int = 7) -> pd.DataFrame:
    return _read_sql(db_path, "risk_verdicts", days)


def load_fallback_events(db_path: str, days: int = 7) -> pd.DataFrame:
    return _read_sql(db_path, "fallback_events", days)


def load_regime_snapshots(db_path: str, days: int = 7) -> pd.DataFrame:
    return _read_sql(db_path, "regime_snapshots", days)


def load_llm_telemetry(db_path: str, days: int = 7) -> pd.DataFrame:
    return _read_sql(db_path, "llm_telemetry", days)


def load_heartbeat(path: str) -> Optional[dict[str, Any]]:
    """Latest portfolio snapshot, or None if the file is missing/unreadable."""
    p = Path(path)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def heartbeat_age_secs(heartbeat: Optional[dict[str, Any]]) -> Optional[float]:
    if not heartbeat or not heartbeat.get("written_at"):
        return None
    try:
        written = datetime.fromisoformat(heartbeat["written_at"])
    except ValueError:
        return None
    if written.tzinfo is None:
        written = written.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - written).total_seconds()


def node_status(heartbeat: Optional[dict[str, Any]]) -> tuple[str, Optional[float]]:
    """('running' | 'stale' | 'down', age_secs)."""
    age = heartbeat_age_secs(heartbeat)
    if age is None:
        return "down", None
    return ("running" if age <= HEARTBEAT_STALE_SECS else "stale"), age


def load_circuit_breaker(path: str) -> Optional[dict[str, Any]]:
    p = Path(path)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
