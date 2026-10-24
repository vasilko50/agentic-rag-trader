"""Deterministic event-risk calendar (risk/event_calendar.py) and how
the reviewer prompt presents its flags."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

import pandas as pd
import pytest

from risk import event_calendar as EC


def test_fomc_dates_are_sane():
    years = pd.Series([d.year for d in EC.FOMC_DECISION_DATES]).value_counts()
    assert set(years.index) == set(range(2010, 2028))
    assert (years == 8).all()
    assert all(d.weekday() < 5 for d in EC.FOMC_DECISION_DATES)
    # Known anchors: 2015 liftoff, 2022 first hike, the scheduled 2020-03-18
    # meeting that was on the calendar until the 03-15 emergency cut.
    for anchor in (date(2015, 12, 16), date(2022, 3, 16), date(2020, 3, 18)):
        assert anchor in EC.FOMC_SET
    assert date(2020, 3, 15) not in EC.FOMC_SET  # unscheduled: unknowable in advance


def test_fomc_flags_only_sensitive_clusters():
    day = date(2022, 3, 16)
    assert EC.fomc_flags("ZN", day)[0].severity == EC.HIGH
    assert EC.fomc_flags("6E", day) and EC.fomc_flags("GC", day) and EC.fomc_flags("YM", day)
    assert EC.fomc_flags("CL", day) == []
    assert EC.fomc_flags("ZN", date(2022, 3, 17)) == []


def test_calendar_staleness_is_flagged_not_silent():
    flags = EC.fomc_flags("ZN", date(2028, 1, 5))
    assert flags and flags[0].kind == "CALENDAR_STALE"


def test_roll_and_gap_flags():
    assert EC.roll_window_flags(date(2026, 11, 16), date(2026, 11, 19))[0].kind == "ROLL_WINDOW"
    assert EC.roll_window_flags(date(2026, 11, 2), date(2026, 11, 19)) == []
    assert EC.roll_window_flags(date(2026, 11, 2), None) == []
    assert EC.gap_flags(105.0, 100.0, 1.5)[0].kind == "ABNORMAL_GAP"
    assert EC.gap_flags(101.0, 100.0, 1.5) == []
    assert EC.gap_flags(101.0, None, 1.5) == []


def test_gate_modes_and_custom_events(tmp_path):
    path = tmp_path / "events.yaml"
    path.write_text(
        "- date: 2026-11-30\n  kind: opec\n  severity: high\n  detail: OPEC+ meeting\n  clusters: [Energy]\n",
        encoding="utf-8",
    )
    events = EC.load_custom_events(path)
    shadow = EC.EventRiskGate(mode="shadow", custom_events=events)
    enforce = EC.EventRiskGate(mode="enforce", custom_events=events)
    flags = shadow.flags("CL", date(2026, 11, 30))
    assert [f.kind for f in flags] == ["OPEC"]
    assert shadow.flags("ZN", date(2026, 11, 30)) == []
    assert not shadow.blocking(flags)
    assert enforce.blocking(flags)
    assert not enforce.blocking([EC.EventFlag("ROLL_WINDOW", EC.MEDIUM, "x")])
    upcoming = shadow.upcoming(["CL", "ZN"], date(2026, 10, 26), business_days=5)
    assert any(f.kind == "FOMC" and root == "ZN" for _, root, f in upcoming)  # 2026-10-28


def test_malformed_custom_event_is_loud(tmp_path):
    path = tmp_path / "events.yaml"
    path.write_text("- kind: OPEC\n  severity: HIGH\n", encoding="utf-8")
    with pytest.raises(ValueError, match="malformed"):
        EC.load_custom_events(path)


def test_shipped_custom_events_file_parses():
    assert EC.load_custom_events() == []


def test_veto_frame_for_the_harness():
    idx = pd.bdate_range("2022-03-14", "2022-03-18")
    frame = EC.veto_frame(idx, ["ZN", "CL"], "fomc_day_no_increase")
    assert frame["ZN"].tolist() == [False, False, True, False, False]
    assert not frame["CL"].any()
    with pytest.raises(ValueError):
        EC.veto_frame(idx, ["ZN"], "vibes")


def test_next_business_day():
    assert EC.next_business_day(date(2026, 10, 23)) == date(2026, 10, 26)  # Fri -> Mon


def test_reviewer_prompt_fences_event_flags_and_cache_key_changes():
    from agentic.reviewer import AgenticReviewer
    from core.enums import Side
    from core.types import TradeIntent

    reviewer = AgenticReviewer(context_builder=None, llm_provider="none")
    intent = TradeIntent(
        instrument_id="ZN.CBOT", side=Side.LONG, entry_price=Decimal("110"), stop_loss=Decimal("108"),
        take_profit=Decimal("116"), requested_qty=Decimal("2"), confidence=0.6, strategy_id="trend",
        timeframe="1day", generated_at=datetime(2026, 10, 27, tzinfo=timezone.utc),
    )
    flag = EC.fomc_flags("ZN", date(2026, 10, 28))[0].as_text()
    with_event = {"account_equity": 1e6, "daily_pnl": 0, "event_flags": [flag]}
    without = {"account_equity": 1e6, "daily_pnl": 0}
    msg = reviewer._build_user_message(intent, with_event)
    start, end = msg.index("<<<EVENT_DATA_START>>>"), msg.index("<<<EVENT_DATA_END>>>")
    assert start < msg.index("FOMC decision 2026-10-28") < end
    assert "none scheduled" in reviewer._build_user_message(intent, without)
    assert reviewer._cache_key(intent, with_event) != reviewer._cache_key(intent, without)
    assert "Do not assume or mention events that are not" in reviewer._get_system_prompt()
