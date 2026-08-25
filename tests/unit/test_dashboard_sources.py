"""Dashboard data layer + smoke render.

The dashboard used to display a hardcoded $100,000 equity whenever it
had no data, so the "missing data stays missing" assertions here are the
point of the file, not incidental.
"""

import json
from pathlib import Path
from datetime import datetime, timedelta, timezone

import pytest

from monitoring import data_sources as ds

# AppTest resolves relative paths against the calling file, not the CWD.
DASHBOARD = Path(__file__).resolve().parents[2] / "monitoring" / "dashboard.py"


def test_missing_sources_return_empty_not_fabricated(tmp_path):
    missing_db = str(tmp_path / "nope.db")
    assert ds.load_agent_decisions(missing_db).empty
    assert ds.load_risk_verdicts(missing_db).empty
    assert ds.load_fallback_events(missing_db).empty
    assert ds.load_llm_telemetry(missing_db).empty
    assert ds.load_heartbeat(str(tmp_path / "nope.json")) is None
    assert ds.load_circuit_breaker(str(tmp_path / "nope.json")) is None


def test_node_status_from_heartbeat_age(tmp_path):
    assert ds.node_status(None) == ("down", None)

    fresh = {"written_at": datetime.now(timezone.utc).isoformat()}
    status, age = ds.node_status(fresh)
    assert status == "running" and age < 5

    old = {
        "written_at": (
            datetime.now(timezone.utc) - timedelta(seconds=ds.HEARTBEAT_STALE_SECS + 30)
        ).isoformat()
    }
    status, age = ds.node_status(old)
    assert status == "stale" and age > ds.HEARTBEAT_STALE_SECS


def test_corrupt_heartbeat_is_not_a_crash(tmp_path):
    path = tmp_path / "hb.json"
    path.write_text("{ not json", encoding="utf-8")
    assert ds.load_heartbeat(str(path)) is None


def test_reads_real_audit_schema(tmp_path):
    """A DB created by DatabaseManager must be readable by the loaders —
    guards against the loaders drifting from database/schema.py."""
    from database.db_manager import DatabaseManager

    db_path = str(tmp_path / "audit.db")
    DatabaseManager(db_path=db_path)  # creates the schema
    for loader in (
        ds.load_agent_decisions,
        ds.load_risk_verdicts,
        ds.load_fallback_events,
        ds.load_regime_snapshots,
        ds.load_llm_telemetry,
    ):
        assert loader(db_path).empty


def test_dashboard_renders_with_no_data(tmp_path, monkeypatch):
    """Smoke test: the page must render (no exception) when every source
    is missing, and must not print a fabricated equity figure."""
    at = pytest.importorskip("streamlit.testing.v1")
    monkeypatch.setenv("PAPER_AUDIT_DB", str(tmp_path / "nope.db"))
    monkeypatch.setenv("PAPER_HEARTBEAT", str(tmp_path / "nope.json"))

    app = at.AppTest.from_file(str(DASHBOARD), default_timeout=60).run()
    assert not app.exception
    rendered = " ".join(str(m.value) for m in app.markdown) + " ".join(
        str(m.value) for m in app.info
    )
    assert "100,000" not in rendered


def test_dashboard_renders_heartbeat(tmp_path, monkeypatch):
    hb = tmp_path / "hb.json"
    hb.write_text(json.dumps({
        "written_at": datetime.now(timezone.utc).isoformat(),
        "stage": 2,
        "quote_currency": "USD",
        "account_id": "IB-DUP126126",
        "balances": {"EUR": 345310.67},
        "equity": 402934.39,
        "margin_used": {"EUR": 1234.5},
        "positions": [],
    }), encoding="utf-8")

    at = pytest.importorskip("streamlit.testing.v1")
    monkeypatch.setenv("PAPER_AUDIT_DB", str(tmp_path / "nope.db"))
    monkeypatch.setenv("PAPER_HEARTBEAT", str(hb))

    app = at.AppTest.from_file(str(DASHBOARD), default_timeout=60).run()
    assert not app.exception
