"""Test-only actors used to force a deterministic condition without
waiting on real market moves — NOT part of the trading pipeline itself.

``LossInjector`` originated in runners/test_risk_actor_halt.py (a
BacktestEngine-based unit test forcing a portfolio drawdown breach by
fabricating an ``AccountState`` mid-run) and is reused here, unchanged
in mechanism, to do the same thing against a LIVE ``TradingNode`` —
see runners/run_sandbox.py's ``--test-halt-injection`` flag.

Why this is needed at all: a unit test proves the halt LOGIC is
correct in isolation, but the first live Gateway run in this project
already showed that isolated-correct code can still crash on first
contact with a real Portfolio (``Cache.currency()`` didn't exist —
found only by actually running live, not by the backtest-based unit
test, which used a different code path that happened not to touch that
line). The only way to get real evidence the halt fires in the ACTUAL
live node — real TradingNode, real Portfolio, real IB data connection —
without waiting for genuine losses (which, with a flat book, can't
happen: high-water-mark drawdown is structurally zero until a real
position exists) is to force one, the same way the unit test does, but
inside the live node itself.
"""

from __future__ import annotations

from nautilus_trader.common.actor import Actor
from nautilus_trader.config import ActorConfig
from nautilus_trader.core.uuid import UUID4
from nautilus_trader.model.currencies import USD
from nautilus_trader.model.data import Bar, BarType
from nautilus_trader.model.enums import AccountType
from nautilus_trader.model.events.account import AccountState
from nautilus_trader.model.identifiers import Venue
from nautilus_trader.model.objects import AccountBalance, Money


class LossInjectorConfig(ActorConfig, frozen=True):
    bar_type: str
    venue: str
    new_balance_fraction: float = 0.5  # drop to this fraction of current equity


class LossInjector(Actor):
    """VERIFICATION-ONLY: on its first bar, overwrites one venue's
    account balance to a fraction of its current equity, via a
    fabricated ``AccountState`` — forces a real, detectable drawdown
    for RiskActor to catch, without needing an actual losing trade.

    Never add this to a config meant for real trading — it destroys
    the account's real balance tracking on purpose. Meant for a single
    short-lived verification run, immediately followed by stopping the
    node, resetting the shared CircuitBreaker state file, and starting
    a fresh, uninjected run for the real observation period.
    """

    def __init__(self, config: LossInjectorConfig) -> None:
        super().__init__(config)
        self._injected = False

    def on_start(self) -> None:
        self.subscribe_bars(BarType.from_str(self.config.bar_type))

    def on_bar(self, bar: Bar) -> None:
        if self._injected:
            return

        venue = Venue(self.config.venue)
        account = self.portfolio.account(venue)
        if account is None:
            return

        equity = account.balance_total(USD).as_decimal()
        new_total = Money(float(equity) * self.config.new_balance_fraction, USD)
        state = AccountState(
            account_id=account.id,
            account_type=AccountType.MARGIN,
            base_currency=USD,
            reported=True,
            balances=[AccountBalance(new_total, Money(0, USD), new_total)],
            margins=[],
            info={},
            event_id=UUID4(),
            ts_event=bar.ts_event,
            ts_init=bar.ts_init,
        )
        self.portfolio.update_account(state)
        self._injected = True
        self.log.warning(
            f"[VERIFICATION] LossInjector dropped {venue} balance from {equity} to {new_total} "
            f"— this is a forced test condition, not a real loss. Stop this node and reset the "
            f"shared CircuitBreaker state file before starting a real run."
        )
