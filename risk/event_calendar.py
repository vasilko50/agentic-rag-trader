"""Deterministic event-risk calendar.

The source of truth for "is something scheduled today that should make
us careful about ADDING risk" is this module — never an LLM. A language
model asked for event dates will produce plausible-looking dates with
no guarantee they are real; here every date comes from a primary source
or from data the system already has:

- **FOMC**: scheduled decision days (the last day of each scheduled
  meeting), parsed from federalreserve.gov's calendar and historical
  pages on 2026-10-24 (2010-2027). Unscheduled moves and notation votes
  are excluded because nobody could have known them in advance; the
  scheduled-then-cancelled 2020-03-18 meeting is *included* because it
  was on the calendar until 2020-03-15. Refresh yearly from
  https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm.
- **Roll window**: the traded contract's own expiry, when the instrument
  carries a real one (live IB futures do; the backtest's synthetic
  continuous instrument doesn't, so the flag stays silent there).
- **Abnormal gap**: today's open vs. the previous close, in ATRs —
  computed from the bars the strategy already receives.
- **Custom events**: ``risk/custom_events.yaml``, maintained by a human
  (OPEC+ meetings, contract-specific notices, ...). Empty until someone
  adds entries from a primary source.

What the LLM does with these (``agentic/reviewer.py``,
``monitoring/daily_summary.py``) is explain and weigh them — it is shown
the flags as data and told not to invent others.

Policies are deliberately asymmetric: an event is a reason not to ADD
exposure, never a reason to keep exposure the strategy wants to cut.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Iterable, Optional

import pandas as pd

from risk.notional_limits import cluster_of

FOMC_DECISION_DATES: tuple[date, ...] = tuple(date.fromisoformat(d) for d in (
    "2010-01-27,2010-03-16,2010-04-28,2010-06-23,2010-08-10,2010-09-21,2010-11-03,2010-12-14,"
    "2011-01-26,2011-03-15,2011-04-27,2011-06-22,2011-08-09,2011-09-21,2011-11-02,2011-12-13,"
    "2012-01-25,2012-03-13,2012-04-25,2012-06-20,2012-08-01,2012-09-13,2012-10-24,2012-12-12,"
    "2013-01-30,2013-03-20,2013-05-01,2013-06-19,2013-07-31,2013-09-18,2013-10-30,2013-12-18,"
    "2014-01-29,2014-03-19,2014-04-30,2014-06-18,2014-07-30,2014-09-17,2014-10-29,2014-12-17,"
    "2015-01-28,2015-03-18,2015-04-29,2015-06-17,2015-07-29,2015-09-17,2015-10-28,2015-12-16,"
    "2016-01-27,2016-03-16,2016-04-27,2016-06-15,2016-07-27,2016-09-21,2016-11-02,2016-12-14,"
    "2017-02-01,2017-03-15,2017-05-03,2017-06-14,2017-07-26,2017-09-20,2017-11-01,2017-12-13,"
    "2018-01-31,2018-03-21,2018-05-02,2018-06-13,2018-08-01,2018-09-26,2018-11-08,2018-12-19,"
    "2019-01-30,2019-03-20,2019-05-01,2019-06-19,2019-07-31,2019-09-18,2019-10-30,2019-12-11,"
    "2020-01-29,2020-03-18,2020-04-29,2020-06-10,2020-07-29,2020-09-16,2020-11-05,2020-12-16,"
    "2021-01-27,2021-03-17,2021-04-28,2021-06-16,2021-07-28,2021-09-22,2021-11-03,2021-12-15,"
    "2022-01-26,2022-03-16,2022-05-04,2022-06-15,2022-07-27,2022-09-21,2022-11-02,2022-12-14,"
    "2023-02-01,2023-03-22,2023-05-03,2023-06-14,2023-07-26,2023-09-20,2023-11-01,2023-12-13,"
    "2024-01-31,2024-03-20,2024-05-01,2024-06-12,2024-07-31,2024-09-18,2024-11-07,2024-12-18,"
    "2025-01-29,2025-03-19,2025-05-07,2025-06-18,2025-07-30,2025-09-17,2025-10-29,2025-12-10,"
    "2026-01-28,2026-03-18,2026-04-29,2026-06-17,2026-07-29,2026-09-16,2026-10-28,2026-12-09,"
    "2027-01-27,2027-03-17,2027-04-28,2027-06-09,2027-07-28,2027-09-15,2027-10-27,2027-12-08"
).split(","))
FOMC_SET = frozenset(FOMC_DECISION_DATES)
FOMC_COVERED_THROUGH = date(2027, 12, 31)

# Clusters whose prices move on a US policy decision. Energy and Ags
# react too, but second-order; flagging them would veto half the book on
# eight days a year for little reason.
FOMC_SENSITIVE_CLUSTERS = frozenset({"Rates", "FX", "Equity Index", "Metals"})

CUSTOM_EVENTS_PATH = Path(__file__).with_name("custom_events.yaml")

HIGH = "HIGH"
MEDIUM = "MEDIUM"


@dataclass(frozen=True)
class EventFlag:
    kind: str       # FOMC | ROLL_WINDOW | ABNORMAL_GAP | CUSTOM | CALENDAR_STALE
    severity: str   # HIGH | MEDIUM
    detail: str

    def as_text(self) -> str:
        return f"[{self.severity}] {self.kind}: {self.detail}"


@dataclass(frozen=True)
class CustomEvent:
    day: date
    kind: str
    severity: str
    detail: str
    roots: frozenset[str]
    clusters: frozenset[str]

    def applies_to(self, root: str) -> bool:
        if not self.roots and not self.clusters:
            return True
        return root in self.roots or (cluster_of(root) in self.clusters)


def load_custom_events(path: Path = CUSTOM_EVENTS_PATH) -> list[CustomEvent]:
    """YAML list of {date, kind, severity, detail, roots?, clusters?}.
    Malformed entries raise — a silently skipped event is worse than a
    loud config error."""
    if not path.exists():
        return []
    import yaml

    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    events = []
    for i, e in enumerate(raw):
        try:
            sev = str(e.get("severity", MEDIUM)).upper()
            if sev not in (HIGH, MEDIUM):
                raise ValueError(f"severity must be HIGH or MEDIUM, got {sev}")
            events.append(CustomEvent(
                day=date.fromisoformat(str(e["date"])),
                kind=str(e.get("kind", "CUSTOM")).upper(),
                severity=sev,
                detail=str(e.get("detail", "")),
                roots=frozenset(e.get("roots") or []),
                clusters=frozenset(e.get("clusters") or []),
            ))
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise ValueError(f"{path}: entry {i} is malformed: {exc}") from exc
    return events


def fomc_flags(root: str, day: date) -> list[EventFlag]:
    if day > FOMC_COVERED_THROUGH:
        return [EventFlag("CALENDAR_STALE", MEDIUM, f"FOMC calendar only covers through {FOMC_COVERED_THROUGH}; refresh it")]
    if day in FOMC_SET and cluster_of(root) in FOMC_SENSITIVE_CLUSTERS:
        return [EventFlag("FOMC", HIGH, f"FOMC decision {day.isoformat()} (statement 14:00 ET)")]
    return []


def roll_window_flags(day: date, expiry: Optional[date], window_days: int = 5) -> list[EventFlag]:
    """Within ``window_days`` business days of the held contract's
    expiry: liquidity migrates and a new entry would need rolling almost
    immediately."""
    if expiry is None or expiry < day:
        return []
    days_left = len(pd.bdate_range(day, expiry)) - 1
    if days_left <= window_days:
        return [EventFlag("ROLL_WINDOW", MEDIUM, f"contract expires {expiry.isoformat()} ({days_left} business days)")]
    return []


def gap_flags(open_: Optional[float], prev_close: Optional[float], atr: Optional[float],
              threshold_atr: float = 3.0) -> list[EventFlag]:
    if None in (open_, prev_close, atr) or not atr or atr <= 0:
        return []
    gap = abs(open_ - prev_close) / atr
    if gap >= threshold_atr:
        return [EventFlag("ABNORMAL_GAP", HIGH, f"open gapped {gap:.1f} ATR from the previous close")]
    return []


class EventRiskGate:
    """Combines every source for one (market, day). ``mode``:

    - ``off``: never consulted.
    - ``shadow``: flags are logged/audited, nothing is blocked — how the
      gate goes live first, since whether it helps a trend system is an
      open (pre-registrable) question.
    - ``enforce``: any HIGH flag blocks a new entry / increase.
    """

    MODES = ("off", "shadow", "enforce")

    def __init__(self, mode: str = "shadow", custom_events: Optional[Iterable[CustomEvent]] = None,
                 gap_threshold_atr: float = 3.0, roll_window_days: int = 5):
        if mode not in self.MODES:
            raise ValueError(f"mode must be one of {self.MODES}")
        self.mode = mode
        self.custom_events = list(custom_events) if custom_events is not None else load_custom_events()
        self.gap_threshold_atr = gap_threshold_atr
        self.roll_window_days = roll_window_days

    def flags(self, root: str, day: date, *, expiry: Optional[date] = None, open_: Optional[float] = None,
              prev_close: Optional[float] = None, atr: Optional[float] = None) -> list[EventFlag]:
        out = fomc_flags(root, day)
        out += roll_window_flags(day, expiry, self.roll_window_days)
        out += gap_flags(open_, prev_close, atr, self.gap_threshold_atr)
        out += [EventFlag(e.kind, e.severity, e.detail) for e in self.custom_events
                if e.day == day and e.applies_to(root)]
        return out

    def blocking(self, flags: list[EventFlag]) -> bool:
        return self.mode == "enforce" and any(f.severity == HIGH for f in flags)

    def upcoming(self, roots: Iterable[str], start: date, business_days: int = 5) -> list[tuple[date, str, EventFlag]]:
        """Scheduled events (FOMC + custom) for the next N business days —
        what the daily summary lists. Gap/roll flags need live data and
        aren't 'scheduled', so they're not included here."""
        out = []
        for d in pd.bdate_range(start, periods=business_days):
            day = d.date()
            for root in roots:
                for f in fomc_flags(root, day) + [EventFlag(e.kind, e.severity, e.detail)
                                                  for e in self.custom_events if e.day == day and e.applies_to(root)]:
                    out.append((day, root, f))
        return out


def next_business_day(day: date) -> date:
    nxt = day + timedelta(days=1)
    while nxt.weekday() >= 5:
        nxt += timedelta(days=1)
    return nxt


def veto_frame(index: pd.DatetimeIndex, roots: list[str], policy: str) -> pd.DataFrame:
    """Research-harness form: True where the policy vetoes adding
    exposure at that date's open (``research.engine.simulate``)."""
    if policy != "fomc_day_no_increase":
        raise ValueError(f"unknown event veto policy {policy!r}")
    days = pd.Series(index.date, index=index)
    is_fomc = days.isin(FOMC_SET).to_numpy()
    return pd.DataFrame(
        {r: is_fomc if cluster_of(r) in FOMC_SENSITIVE_CLUSTERS else False for r in roots},
        index=index,
    ).astype(bool)
