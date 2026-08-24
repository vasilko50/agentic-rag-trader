"""Unit tests for the pure helper functions in the IB catalog backfill
script (gap/outlier detection, timeframe mapping) — no IB connection
needed, since these operate on plain timestamps/numbers.
"""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from runners.backfill_catalog import (
    _TIMEFRAME_TO_BAR_SPEC,
    _bar_interval_ns,
    _detect_intraday_gaps,
)


class TestBarIntervalNs:
    def test_five_minute(self):
        assert _bar_interval_ns("5-MINUTE-LAST") == 5 * 60 * 1_000_000_000

    def test_one_hour(self):
        assert _bar_interval_ns("1-HOUR-LAST") == 3600 * 1_000_000_000


class TestTimeframeMapping:
    def test_known_timeframes_map_to_valid_ib_bar_specs(self):
        for timeframe, bar_spec in _TIMEFRAME_TO_BAR_SPEC.items():
            amount, unit, agg = bar_spec.split("-")
            assert amount.isdigit()
            assert unit in ("MINUTE", "HOUR")
            assert agg == "LAST"


class TestDetectIntradayGaps:
    TZ = ZoneInfo("America/New_York")

    def _ns(self, dt: datetime) -> int:
        return int(dt.timestamp() * 1e9)

    def test_no_gaps_in_clean_sequence(self):
        base = datetime(2024, 1, 15, 9, 35, tzinfo=self.TZ)
        timestamps = [self._ns(base + timedelta(minutes=5 * i)) for i in range(20)]
        gaps = _detect_intraday_gaps(timestamps, "5-MINUTE-LAST", "America/New_York")
        assert gaps == []

    def test_overnight_gap_is_not_flagged(self):
        day1_close = datetime(2024, 1, 15, 15, 55, tzinfo=self.TZ)
        day2_open = datetime(2024, 1, 16, 9, 35, tzinfo=self.TZ)
        timestamps = [self._ns(day1_close), self._ns(day2_open)]
        gaps = _detect_intraday_gaps(timestamps, "5-MINUTE-LAST", "America/New_York")
        assert gaps == []

    def test_intraday_gap_is_flagged(self):
        base = datetime(2024, 1, 15, 9, 35, tzinfo=self.TZ)
        timestamps = [self._ns(base), self._ns(base + timedelta(minutes=30))]
        gaps = _detect_intraday_gaps(timestamps, "5-MINUTE-LAST", "America/New_York")
        assert len(gaps) == 1
        assert gaps[0][2] == 6  # 30 minutes / 5-minute bars

    def test_small_gap_below_threshold_is_not_flagged(self):
        base = datetime(2024, 1, 15, 9, 35, tzinfo=self.TZ)
        # 10 minutes = 2x the bar interval, below the 3x threshold
        timestamps = [self._ns(base), self._ns(base + timedelta(minutes=10))]
        gaps = _detect_intraday_gaps(timestamps, "5-MINUTE-LAST", "America/New_York")
        assert gaps == []
