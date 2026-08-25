"""Regression tests: portfolio.account(venue) returns None until the
account is registered — _account_snapshot() and
_roll_pnl_windows_if_needed() must skip the bar instead of crashing
with AttributeError on the first bar.

Called with a mocked ``self`` so no BacktestEngine is needed: both
strategies are plain Python subclasses, so their methods are ordinary
functions taking an explicit instance.
"""

from unittest.mock import MagicMock

import pytest

from nautilus_integration.strategy import AgenticStrategy
from nautilus_integration.trend_strategy import DonchianTrendStrategy


def _mock_strategy_self():
    mock = MagicMock()
    mock.portfolio.account.return_value = None
    return mock


@pytest.mark.parametrize("cls", [AgenticStrategy, DonchianTrendStrategy])
class TestAccountNoneGuard:
    def test_account_snapshot_returns_none(self, cls):
        mock = _mock_strategy_self()
        result = cls._account_snapshot(mock)
        assert result is None
        mock.log.warning.assert_called_once()

    def test_roll_pnl_windows_returns_early(self, cls):
        mock = _mock_strategy_self()
        bar = MagicMock()
        bar.ts_event = 1_700_000_000_000_000_000
        result = cls._roll_pnl_windows_if_needed(mock, bar)
        assert result is None
        # The early return must fire before any equity read: the day/week
        # anchors must not have been assigned from a missing account
        mock.portfolio.account.assert_called_once()
