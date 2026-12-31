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

Multi-venue equity (added 2026-08-24, after the first live Gateway
run): a real multi-exchange futures portfolio needs one
``SandboxExecutionClient`` per real venue (NYMEX/COMEX/CBOT/CME — see
runners/run_sandbox.py), which means one simulated account *per
venue*, not one pooled account. "Portfolio drawdown" here is the sum
of every configured venue's account equity against ONE running
high-water mark of that sum — not per-venue drawdown, which would let
a 26-market simultaneously-choppy scenario bleed unnoticed (no single
venue trips its own limit while the sum does).

Considered and rejected: subscribing to ``AccountState`` events
directly (e.g. an ``on_account_state`` handler) instead of polling
``self.portfolio.account(venue)`` per venue on each bar. Checked
against the installed nautilus_trader (1.231.0): neither the base
``Actor`` nor ``Strategy`` class defines an ``on_account_state`` or
``on_position_closed`` hook — those names don't exist on this version's
API surface (confirmed via direct introspection, not assumed from
memory or a different version's docs). ``self.portfolio.account(venue)``
is the same mechanic already proven elsewhere in this codebase
(``trend_strategy.py``'s ``_account_snapshot()``), just called once per
configured venue and summed, so this file still only depends on
already-verified Nautilus mechanics. USD normalization: every sandbox
venue in this system is configured with ``base_currency="USD"``
(runners/run_sandbox.py), so summing ``balance_total(USD)`` across
venues needs no FX conversion here — real cross-currency normalization
is a live-only concern, deferred deliberately (not forgotten).
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Optional

from nautilus_trader.common.actor import Actor
from nautilus_trader.config import ActorConfig
from nautilus_trader.model.data import BarType
from nautilus_trader.model.identifiers import Venue
from nautilus_trader.model.objects import Currency

from risk.circuit_breaker import CircuitBreaker


class RiskActorConfig(ActorConfig, frozen=True):
    """Configuration for ``RiskActor``."""

    # One bar_type per instrument in the portfolio, as strings — the
    # actor subscribes to all of them purely as a heartbeat to trigger
    # its cache check; it never acts on bar content directly.
    bar_types: list[str]

    # One entry per real venue in the portfolio (e.g. ["NYMEX", "COMEX",
    # "CBOT"]) — each has its own SandboxExecutionClient/account (see
    # module docstring, "Multi-venue equity"). Portfolio equity is the
    # sum of every venue's account, not any single one.
    venues: list[str]

    circuit_breaker_state_path: str = "./data/portfolio_circuit_breaker_state.json"
    max_consecutive_losses: int = 3
    max_losses_in_10: int = 5

    # Decided before any live capital was at risk (see module docstring)
    # from the real, reconciled equity curve of the 26-market backtest —
    # not a number to revisit mid-drawdown.
    drawdown_limit_pct: float = 15.0
    base_currency: str = "USD"

    # Venue whose cached FX quotes convert a non-base_currency account
    # balance (e.g. an EUR-denominated IB paper account) into
    # base_currency. IDEALPRO is IB's FX venue; the paper runner
    # subscribes EUR/USD quotes there. If no rate is cached the check
    # is skipped (fail-closed), same as a missing venue account.
    fx_venue: str = "IDEALPRO"

    # What ``account.balance_total()`` means. Simulated accounts (backtest,
    # sandbox) only book realized P&L there, so open P&L has to be added or
    # the drawdown limit is blind to open losses. The real IB client fills
    # it from NetLiquidation, which already contains open P&L -> True.
    balance_is_net_liquidation: bool = False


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
        # A set of already-processed PositionIds, not a max-timestamp
        # watermark: several positions can share the exact same
        # ts_closed on a daily-bar system (multiple markets closing on
        # the same bar), and a strict `ts_closed > last_checked`
        # watermark can permanently skip one of them if it becomes
        # visible in cache one on_bar call later than its same-
        # timestamp sibling — found via review, not a live crash, but
        # the same class of "looks fine in isolation" bug as the two
        # below.
        self._processed_position_ids: set[str] = set()
        self._high_water_mark: Optional[Decimal] = None
        self._venues = [Venue(v) for v in config.venues]
        # `Cache` has no `.currency()` lookup in the installed
        # nautilus_trader (1.231.0) — found by actually running this
        # against a live Gateway (AttributeError, not caught by any
        # earlier construction-only check). `Currency.from_str` is the
        # standalone lookup every currency code resolves through.
        self._currency = Currency.from_str(config.base_currency)

    def on_start(self) -> None:
        for bar_type_str in self.config.bar_types:
            self.subscribe_bars(BarType.from_str(bar_type_str))

    def on_bar(self, bar) -> None:  # noqa: ANN001 — Bar type, kept loose to avoid an unused import
        self._check_drawdown()

        new_positions = [
            p for p in self.cache.positions_closed()
            if str(p.id) not in self._processed_position_ids
        ]
        if not new_positions:
            return

        for position in sorted(new_positions, key=lambda p: p.ts_closed):
            pnl = float(position.realized_pnl) if position.realized_pnl else 0.0
            self.circuit_breaker.record_trade(pnl)
            self._processed_position_ids.add(str(position.id))

        if self.circuit_breaker.should_halt():
            self.log.error(
                f"Portfolio circuit breaker triggered: {self.circuit_breaker.state.halt_reason} "
                f"— every DonchianTrendStrategy instance sharing this state file will stop "
                f"generating new signals on its next bar."
            )

    def _check_drawdown(self) -> None:
        """Sum of every configured venue's mark-to-market equity vs. one
        running high-water mark of that sum — the real (peak-to-trough)
        portfolio drawdown metric, not a naive vs.-starting-capital one
        and not a per-venue one (see module docstring, "Multi-venue
        equity"). Uses ``self.portfolio``, the same pattern every
        strategy in this codebase already uses to read account equity
        (``_account_snapshot()`` in trend_strategy.py), just per venue
        then summed — not a new API surface.

        If ANY configured venue's account isn't available, the check is
        skipped entirely rather than summing the venues that ARE
        available. An earlier version treated a missing venue as
        contributing 0, reasoning that under-counting equity could only
        be conservative — backwards once the high-water mark is already
        set from a full reading: a transient disconnect on one venue
        would make total equity look like it dropped by that venue's
        full balance, potentially breaching the drawdown limit and
        triggering ``set_manual_override()`` — a one-way latch requiring
        a human ``.reset()`` — from a network blip, not a real loss."""
        equity = Decimal(0)
        for venue in self._venues:
            account = self.portfolio.account(venue)
            if account is None:
                return
            # Live IB registers the account with base_currency=None and
            # one AccountBalance per actual currency held (observed: a
            # single EUR balance on the paper account) — so convert and
            # sum every held currency. Any missing rate -> skip the
            # whole check (fail-closed), same as a missing venue account
            # above. Mirrors _balance_in_quote_currency in
            # trend_strategy.py.
            held = [c for c in account.currencies() if account.balance_total(c) is not None]
            if not held:
                return
            for held_currency in held:
                balance = account.balance_total(held_currency)
                if held_currency == self._currency:
                    equity += balance.as_decimal()
                    continue
                xrate = self.cache.get_xrate(
                    Venue(self.config.fx_venue), held_currency, self._currency,
                )
                if not xrate:
                    self.log.warning(
                        f"No {held_currency}/{self._currency} rate cached from "
                        f"{self.config.fx_venue} — skipping drawdown check this bar (fail-closed)."
                    )
                    return
                equity += balance.as_decimal() * Decimal(str(xrate))

            if not self.config.balance_is_net_liquidation:
                for currency, money in (self.portfolio.unrealized_pnls(venue) or {}).items():
                    if currency == self._currency:
                        equity += money.as_decimal()
                        continue
                    xrate = self.cache.get_xrate(Venue(self.config.fx_venue), currency, self._currency)
                    if not xrate:
                        return
                    equity += money.as_decimal() * Decimal(str(xrate))

        if self._high_water_mark is None or equity > self._high_water_mark:
            self._high_water_mark = equity
            return

        if self._high_water_mark <= 0:
            return

        drawdown_pct = float((self._high_water_mark - equity) / self._high_water_mark * 100)
        if drawdown_pct >= self.config.drawdown_limit_pct and not self.circuit_breaker.state.manual_override:
            self.log.error(
                f"Portfolio drawdown {drawdown_pct:.2f}% from high-water mark "
                f"{self._high_water_mark} (current equity {equity}) reached the "
                f"{self.config.drawdown_limit_pct}% hard limit — halting. "
                f"Requires a human to review and call CircuitBreaker.reset() before resuming."
            )
            self.circuit_breaker.set_manual_override(
                True, reason=f"Portfolio drawdown {drawdown_pct:.2f}% >= {self.config.drawdown_limit_pct}% HWM limit"
            )
