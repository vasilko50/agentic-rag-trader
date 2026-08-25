"""Portfolio heartbeat: the bridge between the running TradingNode and
the dashboard.

Account balances, positions and equity live in Nautilus's own Cache
(``database/schema.py`` deliberately has no ``account_snapshots`` /
``trades`` tables anymore), so a separate dashboard process has no way
to see them — which is why the dashboard used to fall back to a
hardcoded $100,000 "current equity". This actor periodically writes the
live state to a small JSON file that the dashboard reads.

Deliberately a snapshot file, not a history table: the dashboard needs
"what is true right now, and is the node still alive", and a
crash-consistent single file (atomic replace) is the cheapest way to get
that without a second writer into the audit DB.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from nautilus_trader.common.actor import Actor
from nautilus_trader.common.config import ActorConfig
from nautilus_trader.model.identifiers import Venue
from nautilus_trader.model.objects import Currency


class PortfolioHeartbeatConfig(ActorConfig, frozen=True):
    path: str = "./data/paper_heartbeat.json"
    venue: str = "INTERACTIVE_BROKERS"
    quote_currency: str = "USD"
    fx_venue: str = "IDEALPRO"
    interval_secs: int = 30
    stage: int = 1
    circuit_breaker_state_path: str = "./data/circuit_breaker_state.json"


class PortfolioHeartbeat(Actor):
    """Writes a live portfolio snapshot to JSON every ``interval_secs``."""

    _TIMER = "portfolio_heartbeat"

    def on_start(self) -> None:
        self._path = Path(self.config.path)
        self._venue = Venue(self.config.venue)
        self._currency = Currency.from_str(self.config.quote_currency)
        self._started_at = datetime.now(timezone.utc)
        self.clock.set_timer(
            name=self._TIMER,
            interval=self._interval(),
            callback=lambda _event: self._write(),
        )
        self._write()

    def on_stop(self) -> None:
        try:
            self.clock.cancel_timer(self._TIMER)
        except Exception:  # timer may already be gone on a hard stop
            pass

    def _interval(self):
        from datetime import timedelta

        return timedelta(seconds=self.config.interval_secs)

    def _balances(self, account) -> tuple[dict[str, float], float | None]:
        """Per-currency totals plus their sum converted to quote_currency.

        Returns ``(balances, equity_or_None)`` — None when a rate is
        missing, so the dashboard can show "N/A" instead of a number
        that silently ignores part of the account (same fail-closed rule
        the strategy and RiskActor use).
        """
        balances: dict[str, float] = {}
        equity = Decimal(0)
        convertible = True
        for currency in account.currencies():
            total = account.balance_total(currency)
            if total is None:
                continue
            balances[currency.code] = float(total.as_decimal())
            if currency == self._currency:
                equity += total.as_decimal()
                continue
            xrate = self.cache.get_xrate(Venue(self.config.fx_venue), currency, self._currency)
            if not xrate:
                convertible = False
                continue
            equity += total.as_decimal() * Decimal(str(xrate))
        return balances, (float(equity) if convertible and balances else None)

    def _write(self) -> None:
        now = datetime.now(timezone.utc)
        account = self.portfolio.account(self._venue)

        payload: dict = {
            "written_at": now.isoformat(),
            "started_at": self._started_at.isoformat(),
            "interval_secs": self.config.interval_secs,
            "stage": self.config.stage,
            "quote_currency": self.config.quote_currency,
            "venue": self.config.venue,
            "circuit_breaker_state_path": self.config.circuit_breaker_state_path,
            "account_id": None,
            "balances": {},
            "equity": None,
            "margin_used": None,
            "positions": [],
        }

        if account is not None:
            payload["account_id"] = str(account.id)
            balances, equity = self._balances(account)
            payload["balances"] = balances
            payload["equity"] = equity
            payload["margin_used"] = self._margin_used(account)

        for position in self.cache.positions_open():
            payload["positions"].append({
                "instrument_id": str(position.instrument_id),
                "side": position.side.name,
                "qty": float(position.quantity),
                "avg_px_open": float(position.avg_px_open),
                "unrealized_pnl": self._unrealized(position),
                "opened_at": datetime.fromtimestamp(
                    position.ts_opened / 1e9, tz=timezone.utc
                ).isoformat(),
            })

        # Atomic replace: the dashboard polls this file, and a partially
        # written JSON would surface as a parse error every few seconds.
        tmp = self._path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(tmp, self._path)

    def _margin_used(self, account) -> dict[str, float] | None:
        """Initial margin per currency.

        Note: ``account.margin_init(x)`` takes an InstrumentId, not a
        Currency — passing a Currency raises TypeError and killed the
        whole node on START. ``margins_init()`` gives the aggregated
        per-currency view we actually want.
        """
        if not hasattr(account, "margins_init"):
            return None
        try:
            margins = account.margins_init()
        except Exception:
            return None
        out: dict[str, float] = {}
        for money in (margins or {}).values():
            code = money.currency.code
            out[code] = out.get(code, 0.0) + float(money.as_decimal())
        return out or None

    def _unrealized(self, position) -> float | None:
        try:
            pnl = self.portfolio.unrealized_pnl(position.instrument_id)
        except Exception:
            return None
        return float(pnl.as_decimal()) if pnl is not None else None
