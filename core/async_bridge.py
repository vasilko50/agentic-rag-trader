"""Bridges a synchronous callback (Nautilus's ``on_bar``) to async I/O
(the LLM reviewer call), without blocking whatever event loop — if any —
is already driving the caller.

Why this exists: NautilusTrader's ``Strategy.on_bar()`` is a plain
synchronous method, but ``AgenticReviewer.review()`` is a coroutine.
- In **backtest** mode there is no running event loop when ``on_bar``
  fires — the ``BacktestEngine`` drives everything from a tight
  synchronous simulation loop — so a naive ``asyncio.run()`` would work.
- In **live/paper** mode, ``TradingNode`` owns a persistent event loop
  that ``on_bar`` itself runs inside of. Blocking *that* loop for the
  duration of an LLM call would stall the entire engine, not just this
  strategy — every other subscription, order update, and timer would
  freeze too.

Running the coroutine on a dedicated background loop thread and blocking
only the calling thread solves both cases with one code path, and
preserves the original system's actual behavior: the old
``trading_loop.py`` also blocked its iteration on the LLM call, bounded
by a timeout (see migration plan §8 risk table — this doesn't solve the
"LLM latency blocks signal processing" risk, it just relocates the same
blocking-with-timeout behavior to work under Nautilus's threading model).
"""

from __future__ import annotations

import asyncio
import threading
from concurrent.futures import TimeoutError as FutureTimeoutError
from typing import Coroutine, TypeVar

T = TypeVar("T")


class SyncBridge:
    """Runs coroutines to completion from synchronous code, on a private
    background event loop."""

    def __init__(self) -> None:
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(
            target=self._loop.run_forever, daemon=True, name="sync-bridge-loop"
        )
        self._thread.start()

    def run(self, coro: Coroutine[None, None, T], timeout: float) -> T:
        """
        Run ``coro`` to completion and return its result, blocking the
        calling thread for up to ``timeout`` seconds.

        Raises:
            concurrent.futures.TimeoutError: if ``coro`` doesn't finish
                in time. Note this does *not* cancel the coroutine on the
                background loop — well-behaved coroutines (like
                ``AgenticReviewer.review()``) should carry their own
                internal timeout, making this a safety-net bound rather
                than the primary one.
        """
        future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        try:
            return future.result(timeout=timeout)
        except FutureTimeoutError:
            raise

    def close(self, join_timeout: float = 5.0) -> None:
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=join_timeout)
