"""Shared value objects passed between the Nautilus-independent domain layer
(``risk/``, ``signals/``, ``agentic/``) and ``nautilus_integration/``.

Everything here is a frozen pydantic model: no broker/order-id state, no
Nautilus imports. ``nautilus_integration/adapters.py`` is the only place
that translates to and from Nautilus's own types (``Bar``, ``Portfolio``,
``AccountState``, ``OrderFactory`` output, ...).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from core.enums import AgentStatus, Side


class TradeIntent(BaseModel):
    """Immutable proposal to enter a position, produced by a signal generator.

    This is the sole hand-off object between ``signals/`` and
    ``nautilus_integration/strategy.py``. The actual order is built only
    later, by Nautilus's own ``OrderFactory.bracket()``.
    """

    model_config = ConfigDict(frozen=True)

    instrument_id: str
    side: Side
    entry_price: Decimal
    stop_loss: Decimal
    take_profit: Decimal
    requested_qty: Decimal
    confidence: float = Field(ge=0.0, le=1.0)
    strategy_id: str
    timeframe: str
    generated_at: datetime
    reason: str = ""
    # Indicator snapshot at signal time, forwarded to the agentic context.
    features: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check_price_geometry(self) -> "TradeIntent":
        if self.entry_price <= 0 or self.stop_loss <= 0 or self.take_profit <= 0:
            raise ValueError("prices must be positive")
        if self.requested_qty <= 0:
            raise ValueError("requested_qty must be positive")
        if self.side is Side.LONG:
            if not (self.stop_loss < self.entry_price < self.take_profit):
                raise ValueError(
                    "LONG requires stop_loss < entry_price < take_profit"
                )
        else:
            if not (self.take_profit < self.entry_price < self.stop_loss):
                raise ValueError(
                    "SHORT requires take_profit < entry_price < stop_loss"
                )
        return self

    @property
    def risk_per_unit(self) -> Decimal:
        return abs(self.entry_price - self.stop_loss)

    @property
    def reward_per_unit(self) -> Decimal:
        return abs(self.take_profit - self.entry_price)

    @property
    def risk_reward_ratio(self) -> float:
        risk = self.risk_per_unit
        if risk == 0:
            return 0.0
        return float(self.reward_per_unit / risk)

    def with_qty(self, qty: Decimal) -> "TradeIntent":
        """Return a copy with an adjusted quantity.

        Used for a risk-engine clamp or an agent ``DOWNGRADE`` — never
        mutated in place, since the object is frozen.
        """
        return self.model_copy(update={"requested_qty": qty})


class PositionSnapshot(BaseModel):
    """A single open position, as seen by the risk engine and reviewer."""

    model_config = ConfigDict(frozen=True)

    instrument_id: str
    qty: Decimal  # positive = long, negative = short
    avg_price: Decimal
    unrealized_pnl: Decimal = Decimal(0)


class AccountSnapshot(BaseModel):
    """Point-in-time account state.

    Populated from Nautilus ``Portfolio``/``AccountState`` by
    ``nautilus_integration/adapters.py`` for live/backtest use, or built
    directly in tests — this type itself has no Nautilus dependency.
    """

    model_config = ConfigDict(frozen=True)

    equity: Decimal
    cash: Decimal
    margin_used: Decimal
    daily_pnl: Decimal
    weekly_pnl: Decimal
    positions: dict[str, PositionSnapshot] = Field(default_factory=dict)
    timestamp: datetime

    def open_position_count(self) -> int:
        return sum(1 for p in self.positions.values() if p.qty != 0)

    def total_position_value(self) -> Decimal:
        return sum(
            (abs(p.qty) * p.avg_price for p in self.positions.values()),
            Decimal(0),
        )


class RiskVerdict(BaseModel):
    """Result of a hard-risk-engine check against a TradeIntent.

    Produced by both the pre-check (before the agentic reviewer) and the
    mandatory post-check (after any agent DOWNGRADE) — see migration plan
    §4.8. The post-check is never skippable.
    """

    model_config = ConfigDict(frozen=True)

    approved: bool
    approved_qty: Decimal | None = None
    reason: str = ""
    warnings: list[str] = Field(default_factory=list)


class AgentVerdict(BaseModel):
    """Strictly validated output of the agentic reviewer (LLM or fallback).

    Mirrors the old ``AgentDecision`` dataclass, but with hard pydantic
    validation instead of best-effort clamping: per migration plan
    §4.10.1, any schema violation must fail *closed*. Construction (not
    clamping) is how that's enforced — ``agentic/verdict.py`` turns a raw
    LLM JSON blob into this model, and simply doesn't produce one on
    failure.
    """

    model_config = ConfigDict(frozen=True)

    status: AgentStatus
    size_multiplier: float = Field(ge=0.0, le=1.0)
    reasoning: str = Field(min_length=1)
    confidence: float = Field(ge=0.0, le=1.0)
    warnings: list[str] = Field(default_factory=list)
    model_name: str | None = None
    tokens_used: int | None = None
    latency_ms: int | None = None
    generated_at: datetime = Field(default_factory=datetime.utcnow)

    @model_validator(mode="after")
    def _check_size_multiplier_matches_status(self) -> "AgentVerdict":
        if self.status is AgentStatus.APPROVE and self.size_multiplier != 1.0:
            raise ValueError("APPROVE requires size_multiplier == 1.0")
        if self.status is AgentStatus.REJECT and self.size_multiplier != 0.0:
            raise ValueError("REJECT requires size_multiplier == 0.0")
        if self.status is AgentStatus.DOWNGRADE and not 0.0 < self.size_multiplier < 1.0:
            raise ValueError(
                "DOWNGRADE requires 0.0 < size_multiplier < 1.0 "
                "(0.0 is a REJECT, 1.0 is an APPROVE)"
            )
        return self
