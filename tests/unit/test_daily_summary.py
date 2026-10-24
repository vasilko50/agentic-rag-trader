"""Daily summary (monitoring/daily_summary.py): deterministic facts,
rule-based anomalies, and an LLM layer that can only explain them."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from agentic.llm_client import LLMError
from monitoring import daily_summary as DS

END = datetime(2026, 8, 26, tzinfo=timezone.utc)


class FakeLLM:
    model = "fake"

    def __init__(self, response=None, error=None):
        self.response, self.error = response, error

    def complete_json(self, system, user, *, max_tokens=2000, temperature=0.2):
        assert "<<<FACTS>>>" in user and "<<<END_FACTS>>>" in user
        if self.error:
            raise self.error
        return self.response


def _log(ts: str, level: str, component: str, msg: str) -> str:
    return f"\x1b[1m{ts}.123456789Z\x1b[0m [{level}] PAPER-001.{component}: {msg}\n"


@pytest.fixture
def env(tmp_path):
    log = tmp_path / "paper_run.log"
    err = tmp_path / "paper_run.err"
    log.write_text(
        _log("2026-08-24T23:00:00", "INFO", "DonchianTrendStrategy", "Submitted breakout bracket: LONG 1 CL.NYMEX @ 70 (SL 68, backstop TP 82)")  # outside window
        + _log("2026-08-25T21:00:01", "INFO", "DonchianTrendStrategy", "Submitted breakout bracket: LONG 2 ZN.CBOT @ 110.5 (SL 109, backstop TP 119)")
        + _log("2026-08-25T21:00:02", "WARN", "DonchianTrendStrategy", "Signal rejected: REJECTED_ZERO_SIZE [GC.COMEX]")
        + _log("2026-08-25T21:00:03", "INFO", "DonchianTrendStrategy", "Exit-channel breach — closing SHORT CL.NYMEX position")
        + "".join(_log(f"2026-08-25T20:2{i}:00", "WARN", "InteractiveBrokersClient-011", "Connection timeout") for i in range(3))
        + "garbage line without a timestamp\n",
        encoding="utf-8",
    )
    err.write_text(_log("2026-08-25T20:22:32", "ERROR", "InteractiveBrokersClient-011", "Connection watchdog detects connection lost"),
                   encoding="utf-8")
    hb = tmp_path / "hb.json"
    hb.write_text(json.dumps({
        "written_at": "2026-08-25T20:22:27+00:00", "stage": 2, "account_id": "IB-DU1", "equity": 403149.4,
        "balances": {"EUR": 345261.18}, "positions": [],
        "watched_bar_types": ["CL.NYMEX-1-DAY-LAST-EXTERNAL", "ZN.CBOT-1-DAY-LAST-EXTERNAL"],
        "last_bar": {"CL.NYMEX-1-DAY-LAST-EXTERNAL": "2026-08-24T00:00:00+00:00"},
        "risk": {"gross_leverage": 3.5, "gross_leverage_cap": 4.0},
        "circuit_breaker_state_path": str(tmp_path / "cb.json"),
    }), encoding="utf-8")
    (tmp_path / "cb.json").write_text(json.dumps({"is_halted": False}), encoding="utf-8")
    eq = tmp_path / "eq.jsonl"
    t0 = datetime(2026, 8, 25, 14, tzinfo=timezone.utc)
    eq.write_text("".join(json.dumps({"ts": (t0 + timedelta(minutes=m)).isoformat(), "equity": 400000 + m * 100}) + "\n"
                          for m in list(range(0, 30)) + list(range(60, 70))), encoding="utf-8")
    return dict(heartbeat_path=str(hb), equity_path=str(eq), audit_db=str(tmp_path / "missing.db"),
                log_paths=[str(log), str(err)])


def test_facts_and_rule_based_anomalies(env):
    facts = DS.collect_facts(END, **env)
    log = facts["log"]
    kinds = [d["kind"] for d in log["decisions"]]
    assert kinds == ["ENTRY_SUBMITTED", "SIGNAL_REJECTED", "EXIT"]          # 23:00 the day before is outside
    assert "ZN.CBOT" in log["decisions"][0]["text"]
    assert log["connectivity"]["CONNECTION_TIMEOUT"] == 3
    codes = {a["code"] for a in facts["anomalies"]}
    assert {"NODE_NOT_RUNNING", "NODE_DIED_AFTER_DISCONNECT", "CONNECTIVITY", "ERROR_LOGGED",
            "NO_BAR_RECEIVED", "RISK_CAP_NEAR", "HEARTBEAT_GAP"} <= codes
    assert facts["equity"]["change"] == pytest.approx(6900)
    assert facts["audit"] == {"available": False}
    assert facts["markets"] == ["CL.NYMEX", "ZN.CBOT"]


def test_upcoming_events_come_from_the_calendar(env):
    facts = DS.collect_facts(datetime(2026, 10, 26, tzinfo=timezone.utc), **env)
    assert any(e["market"] == "ZN" and "FOMC decision 2026-10-28" in e["event"] for e in facts["upcoming_events"])
    assert not any(e["market"] == "CL" for e in facts["upcoming_events"])


GOOD = {
    "headline": "A node 20:22-kor leállt a TWS-kapcsolat elvesztése után.",
    "narrative": "Egy ZN long belépés indult, egy GC jelet nulla méret miatt elutasított a rendszer.",
    "position_changes": [
        {"market": "ZN.CBOT", "what": "nyitás", "why": "csatornakitörés", "evidence": "ENTRY_SUBMITTED 21:00:01"},
        {"market": "BTC", "what": "nyitás", "why": "kitalált", "evidence": "semmi"},
    ],
    "anomalies": [{"title": "Kapcsolatvesztés", "evidence": "CONNECTION_LOST", "question": "Fut-e a TWS?"}],
    "upcoming_events": [],
    "checks_for_human": ["Indítsd újra a node-ot a TWS ellenőrzése után."],
}


def test_llm_explanation_is_validated_and_unknown_markets_dropped(env):
    facts = DS.collect_facts(END, **env)
    explanation, error = DS.explain(FakeLLM(GOOD), facts)
    assert error is None
    assert [p["market"] for p in explanation["position_changes"]] == ["ZN.CBOT"]
    assert explanation["dropped_items"] == 1
    report = DS.render(facts, explanation, "fake", None)
    assert "Kapcsolatvesztés" in report and "## Tények (determinisztikus)" in report
    assert "BTC" not in report


def test_dashboard_loads_latest_summary_by_date(tmp_path):
    from monitoring import data_sources as ds

    assert ds.load_latest_summary(str(tmp_path / "nope")) is None
    (tmp_path / "daily_summary_2026-08-25.md").write_text("old", encoding="utf-8")
    (tmp_path / "daily_summary_2026-10-24.md").write_text("new", encoding="utf-8")
    (tmp_path / "daily_summary_2026-10-24_facts.json").write_text("{}", encoding="utf-8")
    assert ds.load_latest_summary(str(tmp_path)) == ("daily_summary_2026-10-24.md", "new")


@pytest.mark.parametrize("llm", [
    FakeLLM(error=LLMError("timeout")),
    FakeLLM({"headline": "", "narrative": "x"}),
    FakeLLM({"headline": "h", "narrative": "n", "anomalies": ["not an object"]}),
])
def test_llm_failure_falls_back_to_deterministic_report(env, llm):
    facts = DS.collect_facts(END, **env)
    explanation, error = DS.explain(llm, facts)
    assert explanation is None and error
    report = DS.render(facts, None, None, error)
    assert "automatikus összefoglaló" in report
    assert "NODE_DIED_AFTER_DISCONNECT" in report
