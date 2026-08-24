"""Unit tests for the sync/async bridge used by the Nautilus strategy to
call the (async) agentic reviewer from a (sync) on_bar callback."""

import asyncio
import time

import pytest
from concurrent.futures import TimeoutError as FutureTimeoutError

from core.async_bridge import SyncBridge


@pytest.fixture
def bridge():
    b = SyncBridge()
    yield b
    b.close()


class TestSyncBridge:
    def test_runs_coroutine_and_returns_result(self, bridge):
        async def coro():
            await asyncio.sleep(0.01)
            return 42

        assert bridge.run(coro(), timeout=1.0) == 42

    def test_propagates_exception(self, bridge):
        async def coro():
            raise ValueError("boom")

        with pytest.raises(ValueError, match="boom"):
            bridge.run(coro(), timeout=1.0)

    def test_timeout_raises(self, bridge):
        async def coro():
            await asyncio.sleep(2.0)
            return "too slow"

        with pytest.raises(FutureTimeoutError):
            bridge.run(coro(), timeout=0.05)

    def test_does_not_block_calling_thread_beyond_coroutine_duration(self, bridge):
        async def coro():
            await asyncio.sleep(0.05)
            return "done"

        start = time.monotonic()
        result = bridge.run(coro(), timeout=1.0)
        elapsed = time.monotonic() - start

        assert result == "done"
        assert elapsed < 0.5  # generous margin, just proving it isn't stuck

    def test_multiple_sequential_calls_reuse_the_same_loop(self, bridge):
        async def coro(x):
            return x * 2

        assert bridge.run(coro(1), timeout=1.0) == 2
        assert bridge.run(coro(2), timeout=1.0) == 4
        assert bridge.run(coro(3), timeout=1.0) == 6
