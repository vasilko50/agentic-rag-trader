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
DEFAULT_EQUITY_HISTORY = "./data/paper_equity_history.jsonl"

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


def load_equity_history(path: str, max_points: int = 5000) -> pd.DataFrame:
    """Append-only equity log written by the heartbeat actor (JSON lines).

    Reads only the tail: this file grows by one line per heartbeat
    (2,880/day at 30s), and the chart never needs more than the recent
    window.
    """
    p = Path(path)
    if not p.exists():
        return pd.DataFrame()
    try:
        lines = p.read_text(encoding="utf-8").splitlines()[-max_points:]
    except OSError:
        return pd.DataFrame()
    rows = []
    for line in lines:
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue  # a torn final line is normal while appending
        if row.get("equity") is not None:
            rows.append(row)
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows)
    df["ts"] = pd.to_datetime(df["ts"], utc=True, errors="coerce")
    return df.dropna(subset=["ts"]).sort_values("ts")


def equity_history_path() -> str:
    return os.environ.get("PAPER_EQUITY_HISTORY", DEFAULT_EQUITY_HISTORY)


# Staleness threshold for a DAILY bar, in trading hours (weekend hours
# excluded — see bar_gap_hours).
#
# It is deliberately this loose. A daily bar is labelled with the START
# of its session (Monday's bar is ts_event 00:00 Monday) but only
# *arrives* after that session closes, ~21:00 UTC. So the newest bar's
# own timestamp is legitimately ~45h old just before the next one lands,
# and an earlier 36h threshold fired three false "dead feed" alerts on a
# perfectly healthy Tuesday morning. 50h leaves headroom for a late
# close without hiding a feed that actually died.
BAR_STALE_HOURS = 50


def bar_gap_hours(seen: datetime, now: datetime) -> float:
    """Hours between a bar's timestamp and now, EXCLUDING weekend hours.

    Futures do not print daily bars over the weekend, so raw elapsed
    time would flag every Monday morning as a dead feed. Approximate but
    honest: whole Saturdays/Sundays in the interval are subtracted.
    """
    if now <= seen:
        return 0.0
    total = (now - seen).total_seconds() / 3600
    weekend = 0.0
    cursor = seen
    while cursor < now:
        day_end = min(
            now,
            cursor.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1),
        )
        if cursor.weekday() >= 5:  # Saturday / Sunday
            weekend += (day_end - cursor).total_seconds() / 3600
        cursor = day_end
    return max(0.0, total - weekend)


def build_alerts(heartbeat: Optional[dict[str, Any]],
                 cb_state: Optional[dict[str, Any]]) -> list[tuple[str, str]]:
    """Derive active alerts as (severity, message) pairs.

    Severity is 'error' or 'warning'. Computed on read rather than
    pushed by the node: nothing here needs to survive a dashboard
    restart, and a missing alert channel must never block trading.
    """
    alerts: list[tuple[str, str]] = []

    status, age = node_status(heartbeat)
    if status == "down":
        alerts.append(("error", "A trading node nem fut (nincs heartbeat)."))
    elif status == "stale":
        alerts.append(("error", f"A heartbeat {age:.0f}s óta nem frissült — a node elakadt."))

    if cb_state and cb_state.get("is_halted"):
        alerts.append(("error", "A circuit breaker LEÁLLÍTOTTA a kereskedést."))

    if heartbeat:
        risk = heartbeat.get("risk") or {}
        limit = risk.get("drawdown_limit_pct")
        drawdown = risk.get("drawdown_pct")
        if limit and drawdown is not None and drawdown >= limit * 0.7:
            alerts.append((
                "error" if drawdown >= limit else "warning",
                f"Drawdown {drawdown:.1f}% a {limit:.0f}%-os limitből.",
            ))

        for name, value, cap in (
            ("Gross leverage", risk.get("gross_leverage"), risk.get("gross_leverage_cap")),
            ("Margin kihasználtság", risk.get("margin_utilization"),
             risk.get("margin_utilization_cap")),
        ):
            if value is not None and cap and value >= cap * 0.8:
                alerts.append((
                    "error" if value >= cap else "warning",
                    f"{name} {value:.2f} a {cap:.2f}-es cap-ből.",
                ))

        now = datetime.now(timezone.utc)
        last_bar = heartbeat.get("last_bar") or {}
        for bar_type in heartbeat.get("watched_bar_types") or []:
            stamp = last_bar.get(bar_type)
            if not stamp:
                continue  # never received one yet — covered by the panel
            try:
                seen = datetime.fromisoformat(stamp)
            except ValueError:
                continue
            if seen.tzinfo is None:
                seen = seen.replace(tzinfo=timezone.utc)
            gap = bar_gap_hours(seen, now)
            if gap > BAR_STALE_HOURS:
                alerts.append((
                    "warning",
                    f"{bar_type.split('-')[0]}: {gap:.0f} kereskedési óra óta nem jött bar.",
                ))

    return alerts


DEFAULT_SUMMARY_DIR = "./data/reports"


def summary_dir() -> str:
    return os.environ.get("DAILY_SUMMARY_DIR", DEFAULT_SUMMARY_DIR)


def load_latest_summary(directory: str) -> Optional[tuple[str, str]]:
    """(file name, markdown) of the newest monitoring/daily_summary.py
    report, or None. Picked by the date in the file name, not mtime, so
    regenerating an old day doesn't make it look like the latest."""
    d = Path(directory)
    if not d.exists():
        return None
    files = sorted(f for f in d.glob("daily_summary_*.md"))
    if not files:
        return None
    try:
        return files[-1].name, files[-1].read_text(encoding="utf-8")
    except OSError:
        return None


def load_circuit_breaker(path: str) -> Optional[dict[str, Any]]:
    p = Path(path)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
