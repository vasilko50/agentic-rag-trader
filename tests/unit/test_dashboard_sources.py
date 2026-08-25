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


def test_alerts_when_nothing_is_wrong():
    healthy = {
        "written_at": datetime.now(timezone.utc).isoformat(),
        "risk": {"drawdown_pct": 0.1, "drawdown_limit_pct": 15.0,
                 "gross_leverage": 0.0, "gross_leverage_cap": 4.0},
        "watched_bar_types": ["CL.NYMEX-1-DAY-LAST-EXTERNAL"],
        "last_bar": {"CL.NYMEX-1-DAY-LAST-EXTERNAL": datetime.now(timezone.utc).isoformat()},
    }
    assert ds.build_alerts(healthy, {"is_halted": False}) == []


def test_alerts_fire_on_each_condition():
    stale_bar = (datetime.now(timezone.utc) - timedelta(days=14)).isoformat()
    unhealthy = {
        "written_at": datetime.now(timezone.utc).isoformat(),
        "risk": {"drawdown_pct": 12.0, "drawdown_limit_pct": 15.0,
                 "gross_leverage": 3.6, "gross_leverage_cap": 4.0,
                 "margin_utilization": 0.45, "margin_utilization_cap": 0.5},
        "watched_bar_types": ["CL.NYMEX-1-DAY-LAST-EXTERNAL"],
        "last_bar": {"CL.NYMEX-1-DAY-LAST-EXTERNAL": stale_bar},
    }
    messages = [m for _, m in ds.build_alerts(unhealthy, {"is_halted": True})]
    assert any("circuit breaker" in m.lower() for m in messages)
    assert any("Drawdown" in m for m in messages)
    assert any("Gross leverage" in m for m in messages)
    assert any("Margin" in m for m in messages)
    assert any("bar" in m for m in messages)


def test_healthy_daily_bar_lag_is_not_an_alert():
    """Regression: a daily bar is labelled with the session START but
    arrives after the close, so a ~40h-old timestamp on a weekday is
    normal. The first threshold (36h) fired three false 'dead feed'
    alerts on a healthy Tuesday morning."""
    # Tuesday 08:00 UTC, newest bar labelled Monday 00:00 -> 32h.
    now = datetime(2026, 8, 25, 8, 0, tzinfo=timezone.utc)
    seen = datetime(2026, 8, 24, 0, 0, tzinfo=timezone.utc)
    assert ds.bar_gap_hours(seen, now) < ds.BAR_STALE_HOURS

    # Just before Tuesday's bar lands: Monday's bar is ~45h old.
    assert ds.bar_gap_hours(seen, datetime(2026, 8, 25, 20, 30, tzinfo=timezone.utc)) \
        < ds.BAR_STALE_HOURS


def test_weekend_hours_do_not_count_as_staleness():
    """Monday morning: the newest bar is Friday's, ~90 wall-clock hours
    old, but only ~42 trading hours."""
    friday = datetime(2026, 8, 21, 0, 0, tzinfo=timezone.utc)
    monday = datetime(2026, 8, 24, 18, 0, tzinfo=timezone.utc)
    assert (monday - friday).total_seconds() / 3600 >= 90
    assert ds.bar_gap_hours(friday, monday) < ds.BAR_STALE_HOURS


def test_genuinely_dead_feed_still_alerts():
    seen = datetime(2026, 8, 18, 0, 0, tzinfo=timezone.utc)  # a week earlier
    now = datetime(2026, 8, 25, 8, 0, tzinfo=timezone.utc)
    assert ds.bar_gap_hours(seen, now) > ds.BAR_STALE_HOURS


def test_no_node_is_an_error_alert():
    severities = [s for s, _ in ds.build_alerts(None, None)]
    assert "error" in severities


def test_unknown_risk_values_do_not_alert():
    """A None utilization must not be treated as 0 (safe) or as breached."""
    hb = {
        "written_at": datetime.now(timezone.utc).isoformat(),
        "risk": {"gross_leverage": None, "gross_leverage_cap": 4.0,
                 "drawdown_pct": None, "drawdown_limit_pct": 15.0},
        "watched_bar_types": [],
        "last_bar": {},
    }
    assert ds.build_alerts(hb, None) == []


def test_equity_history_skips_torn_and_null_lines(tmp_path):
    path = tmp_path / "hist.jsonl"
    path.write_text(
        '{"ts": "2026-08-25T14:00:00+00:00", "equity": 100.0}\n'
        '{"ts": "2026-08-25T14:00:30+00:00", "equity": null}\n'
        '{"ts": "2026-08-25T14:01:00+00:00", "equity": 101.0}\n'
        '{"ts": "2026-08-25T14:01:3',  # torn final line, as while appending
        encoding="utf-8",
    )
    df = ds.load_equity_history(str(path))
    assert list(df["equity"]) == [100.0, 101.0]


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
