"""Type conversion between NautilusTrader objects and the Nautilus-
independent ``core`` types.

Kept as small, pure functions wherever possible (no ``self.cache``/
``self.portfolio`` reach-ins here) so this file — unlike ``strategy.py``
itself — is unit-testable without a running BacktestEngine: feed it
objects built with ``nautilus_trader.test_kit``, get back plain ``core``
types or Nautilus order objects.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Mapping, Optional

from nautilus_trader.common.factories import OrderFactory
from nautilus_trader.model.data import Bar
from nautilus_trader.model.enums import OrderSide, OrderType
from nautilus_trader.model.instruments import Instrument
from nautilus_trader.model.objects import Price, Quantity
from nautilus_trader.model.orders import OrderList
from nautilus_trader.model.position import Position

from core.enums import Side
from core.types import PositionSnapshot, TradeIntent


def side_to_order_side(side: Side) -> OrderSide:
    return OrderSide.BUY if side is Side.LONG else OrderSide.SELL


def position_to_snapshot(position: Position, unrealized_pnl: Decimal = Decimal(0)) -> PositionSnapshot:
    """Convert a Nautilus ``Position`` (from ``self.cache.positions_open()``)
    into a ``PositionSnapshot``.

    ``unrealized_pnl`` isn't derived from ``position`` itself: computing
    it needs a current market price (``Position.unrealized_pnl(price)``),
    which the caller already has via ``self.portfolio.unrealized_pnl(...)``
    — passing it in keeps this function a pure, price-independent mapping.
    """
    return PositionSnapshot(
        instrument_id=str(position.instrument_id),
        qty=Decimal(str(position.signed_qty)),
        avg_price=Decimal(str(position.avg_px_open)),
        unrealized_pnl=unrealized_pnl,
    )


def bar_to_market_state(bar: Bar, instrument_id: str, extra: Optional[Mapping[str, Any]] = None) -> dict:
    """Build the plain ``market_state`` dict expected by
    ``agentic.fallback.FallbackRuleEngine`` / ``agentic.context.ContextBuilder``
    from a Nautilus ``Bar``."""
    state = {
        "symbol": instrument_id,
        "price": float(bar.close),
        "open": float(bar.open),
        "high": float(bar.high),
        "low": float(bar.low),
        "volume": int(bar.volume),
        "timestamp": datetime.fromtimestamp(bar.ts_event / 1e9, tz=timezone.utc),
    }
    if extra:
        state.update(extra)
    return state


def build_features(
    bar: Bar,
    instrument_id: str,
    timeframe: str,
    rsi_value: Optional[float],
    bb_upper: Optional[float],
    bb_middle: Optional[float],
    bb_lower: Optional[float],
    atr_value: Optional[float],
    current_position_qty: Decimal,
    account_equity: Decimal,
) -> dict:
    """Build the ``features`` dict consumed by
    ``signals.mean_reversion.evaluate()`` from a bar plus already-updated
    Nautilus indicator values.

    Indicator values are passed in as plain floats/None (read by the
    caller from ``indicator.value`` / ``.upper`` / ``.lower`` after
    ``.initialized`` is checked) rather than the indicator objects
    themselves, keeping this function a pure, easily-testable mapping.
    """
    return {
        "instrument_id": instrument_id,
        "timeframe": timeframe,
        "price": Decimal(str(bar.close)),
        "rsi": rsi_value,
        "bb_upper": Decimal(str(bb_upper)) if bb_upper is not None else None,
        "bb_middle": Decimal(str(bb_middle)) if bb_middle is not None else None,
        "bb_lower": Decimal(str(bb_lower)) if bb_lower is not None else None,
        "atr": Decimal(str(atr_value)) if atr_value is not None else None,
        "current_position_qty": current_position_qty,
        "account_equity": account_equity,
        "generated_at": datetime.fromtimestamp(bar.ts_event / 1e9, tz=timezone.utc),
    }


def decimal_to_price(value: Decimal, instrument: Instrument) -> Price:
    return Price(float(value), precision=instrument.price_precision)


def decimal_to_quantity(value: Decimal, instrument: Instrument) -> Quantity:
    return Quantity(float(value), precision=instrument.size_precision)


def build_bracket_order(
    order_factory: OrderFactory,
    instrument: Instrument,
    intent: TradeIntent,
    entry_order_type: OrderType = OrderType.LIMIT,
) -> OrderList:
    """Build a bracket order (entry + stop-loss + take-profit) from a
    TradeIntent.

    ``entry_order_type`` matters more than it looks: a LIMIT entry (the
    default, matching the original mean-reversion design — a patient
    entry waiting for price to come to you) assumes you get filled AT
    ``intent.entry_price`` *or better*. That's the right assumption for
    a mean-reversion dip-buy, but backwards for a breakout entry, where
    ``intent.entry_price`` is the level price broke through — you're
    chasing momentum, not waiting for a pullback, so realistic execution
    is *at or worse* than that level. Callers entering on a breakout
    (``nautilus_integration/trend_strategy.py``) must pass
    ``entry_order_type=OrderType.MARKET_IF_TOUCHED``, which converts to
    a market order once ``intent.entry_price`` (used here as the
    trigger, not a limit) is touched — this was caught only after a
    16-market walk-forward test showed every logged fill landing
    *better* than its signal price, which a LIMIT entry search on daily
    bars will always do when price gaps through it.

    SL/TP live on the venue side via the bracket's child orders either
    way, which is the actual point of this migration: the strategy no
    longer has to watch prices itself to trigger an exit.
    """
    kwargs = dict(
        instrument_id=instrument.id,
        order_side=side_to_order_side(intent.side),
        quantity=decimal_to_quantity(intent.requested_qty, instrument),
        entry_order_type=entry_order_type,
        sl_trigger_price=decimal_to_price(intent.stop_loss, instrument),
        tp_price=decimal_to_price(intent.take_profit, instrument),
    )
    if entry_order_type == OrderType.MARKET_IF_TOUCHED:
        kwargs["entry_trigger_price"] = decimal_to_price(intent.entry_price, instrument)
    else:
        kwargs["entry_price"] = decimal_to_price(intent.entry_price, instrument)
    return order_factory.bracket(**kwargs)
