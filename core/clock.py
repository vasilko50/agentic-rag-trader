"""Abstract time source so the domain layer never calls ``datetime.utcnow()``
directly and stays identical between backtest and live.

``nautilus_integration/adapters.py`` wraps Nautilus's own ``Clock``
(``TestClock`` in backtest, ``LiveClock`` in live/paper) behind this
protocol. Pure-Python tests use ``SystemClock`` or a fixed ``FrozenClock``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Protocol


class Clock(Protocol):
    def utc_now(self) -> datetime: ...


class SystemClock:
    """Wall-clock time. Default outside of tests/backtests."""

    def utc_now(self) -> datetime:
        return datetime.now(timezone.utc)


class FrozenClock:
    """Fixed point in time, for deterministic unit tests."""

    def __init__(self, at: datetime):
        self._at = at

    def utc_now(self) -> datetime:
        return self._at

    def set(self, at: datetime) -> None:
        self._at = at
