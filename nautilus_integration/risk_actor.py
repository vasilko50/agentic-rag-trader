"""RiskActor — portfolio-level circuit breaker bridge (migration plan
§4.9, Phase 4 P0 item).

Each ``DonchianTrendStrategy`` instance already gates its own signals on
a ``CircuitBreaker`` (see ``trend_strategy.py``), but by default each
instance gets its own state file — a bad streak on one market doesn't
halt the others. For a real portfolio (26 markets sharing one account),
the circuit breaker needs to see the whole account's recent trade
sequence, not one instrument's.

Design choice, and why it's not the more "native" approach: the
obvious design would be a bare ``Actor`` reacting to ``PositionClosed``
events via the message bus, then calling ``RiskEngine.set_trading_state()``
to flip Nautilus's own ``TradingState`` to ``HALTED``. Both of those
APIs exist, but neither the exact message-bus topic convention for
portfolio-wide (not per-strategy) position events, nor a documented,
safe way for a plain ``Actor`` to reach the running ``RiskEngine``
instance, could be confirmed with confidence — and getting this wrong
in a way that *looks* like it works but doesn't actually halt trading
is worse than not building it. So this uses only already-verified
mechanics from elsewhere in this codebase:

- ``self.cache.positions_closed()`` (no filters) for portfolio-wide
  closed positions — the same call ``AgenticStrategy._recent_trades()``
  already uses per-instrument.
- A **shared** ``CircuitBreaker`` state file, which every
  ``DonchianTrendStrategy`` instance in the portfolio should point at
  (same ``circuit_breaker_state_path`` in each instance's config) — the
  existing, already-tested ``should_halt()`` gate in each strategy's
  ``on_bar()`` then naturally becomes portfolio-wide, no new code needed
  there.
- Each strategy already calls ``self.cancel_all_orders(instrument_id)``
  in its own exit path (see ``trend_strategy.py``'s Donchian-exit
  handling) — this actor doesn't try to cancel other strategies' orders
  itself; each strategy is responsible for noticing the shared halt (on
  its own next bar) and cancelling its own resting orders.

If true ``TradingState.HALTED`` integration turns out to be needed
later (e.g. to also stop new *data* subscriptions, not just new
signals), that's follow-up work requiring more careful verification of
the message-bus/RiskEngine wiring than this file attempts.

Portfolio drawdown limit: added after reconciling the 26-market
backtest's real (mark-to-market, peak-to-trough) equity curve, which
showed a genuine -51.85% drawdown from a $2.74M peak (2022-07) to a
$1.32M trough (2024-11) over ~2.3 years — a real, physically possible
outcome, unlike an earlier mischaracterization of one walk-forward
segment's vintage P&L as a "-140% loss" (that number summed trades by
*open* date, not by when they actually realized; the account's total
equity never dropped below its $1M starting balance in that data).
Decided in advance of any live capital being at risk: -15% from the
portfolio's high-water mark is a hard, non-negotiable halt via
``CircuitBreaker.set_manual_override()`` (already-existing, tested
functionality — this doesn't need new state-machine logic) — a real
human has to look at what happened and manually ``.reset()`` before
trading resumes. Not a suggestion to tune away if it fires.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Optional

from nautilus_trader.common.actor import Actor
from nautilus_trader.config import ActorConfig
from nautilus_trader.model.data import BarType
from nautilus_trader.model.identifiers import Venue

from risk.circuit_breaker import CircuitBreaker


class RiskActorConfig(ActorConfig, frozen=True):
    """Configuration for ``RiskActor``."""

    # One bar_type per instrument in the portfolio, as strings — the
    # actor subscribes to all of them purely as a heartbeat to trigger
    # its cache check; it never acts on bar content directly.
    bar_types: list[str]
    venue: str

    circuit_breaker_state_path: str = "./data/portfolio_circuit_breaker_state.json"
    max_consecutive_losses: int = 3
    max_losses_in_10: int = 5

    # Decided before any live capital was at risk (see module docstring)
    # from the real, reconciled equity curve of the 26-market backtest —
    # not a number to revisit mid-drawdown.
    drawdown_limit_pct: float = 15.0
    base_currency: str = "USD"


class RiskActor(Actor):
    """Portfolio-level circuit breaker: derives consecutive-loss state
    from ALL closed positions in the cache (not scoped to one
    instrument or strategy), and persists halt state to a shared file
    every ``DonchianTrendStrategy`` instance in the portfolio reads via
    its own (already-verified) ``circuit_breaker_enabled`` gate.
    """

    def __init__(self, config: RiskActorConfig) -> None:
        super().__init__(config)
        self.circuit_breaker = CircuitBreaker(
            state_file=Path(config.circuit_breaker_state_path),
            max_consecutive_losses=config.max_consecutive_losses,
            max_losses_in_10=config.max_losses_in_10,
        )
        self._last_ts_checked: int = 0
        self._high_water_mark: Optional[Decimal] = None
        self._venue = Venue(config.venue)

    def on_start(self) -> None:
        for bar_type_str in self.config.bar_types:
            self.subscribe_bars(BarType.from_str(bar_type_str))

    def on_bar(self, bar) -> None:  # noqa: ANN001 — Bar type, kept loose to avoid an unused import
        self._check_drawdown()

        all_closed = sorted(self.cache.positions_closed(), key=lambda p: p.ts_closed)
        new_positions = [p for p in all_closed if p.ts_closed > self._last_ts_checked]
        if not new_positions:
            return

        for position in new_positions:
            pnl = float(position.realized_pnl) if position.realized_pnl else 0.0
            self.circuit_breaker.record_trade(pnl)
        self._last_ts_checked = new_positions[-1].ts_closed

        if self.circuit_breaker.should_halt():
            self.log.critical(
                f"Portfolio circuit breaker triggered: {self.circuit_breaker.state.halt_reason} "
                f"— every DonchianTrendStrategy instance sharing this state file will stop "
                f"generating new signals on its next bar."
            )

    def _check_drawdown(self) -> None:
        """Mark-to-market equity vs. its own running high-water mark —
        the real (peak-to-trough) drawdown metric, not a naive
        vs.-starting-capital one. Uses ``self.portfolio``, the same
        pattern every strategy in this codebase already uses to read
        account equity (``_account_snapshot()`` in trend_strategy.py /
        strategy.py), not a new API surface."""
        account = self.portfolio.account(self._venue)
        if account is None:
            return
        currency = self.cache.currency(self.config.base_currency)
        equity = account.balance_total(currency).as_decimal()

        if self._high_water_mark is None or equity > self._high_water_mark:
            self._high_water_mark = equity
            return

        drawdown_pct = float((self._high_water_mark - equity) / self._high_water_mark * 100)
        if drawdown_pct >= self.config.drawdown_limit_pct and not self.circuit_breaker.state.manual_override:
            self.log.critical(
                f"Portfolio drawdown {drawdown_pct:.2f}% from high-water mark "
                f"{self._high_water_mark} (current equity {equity}) reached the "
                f"{self.config.drawdown_limit_pct}% hard limit — halting. "
                f"Requires a human to review and call CircuitBreaker.reset() before resuming."
            )
            self.circuit_breaker.set_manual_override(
                True, reason=f"Portfolio drawdown {drawdown_pct:.2f}% >= {self.config.drawdown_limit_pct}% HWM limit"
            )
