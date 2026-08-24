"""Unit tests for the Nautilus <-> core type adapters.

Uses real Nautilus objects built via ``nautilus_trader.test_kit`` (not
mocks) wherever construction is cheap, since these are the exact objects
``AgenticStrategy`` will hand these functions in a live/backtest run.
"""

from datetime import timezone
from decimal import Decimal
from unittest.mock import Mock

import pytest
from nautilus_trader.common.component import TestClock
from nautilus_trader.common.factories import OrderFactory
from nautilus_trader.model.data import Bar, BarType
from nautilus_trader.model.enums import OrderSide, OrderType
from nautilus_trader.model.identifiers import StrategyId, TraderId
from nautilus_trader.model.objects import Price, Quantity
from nautilus_trader.test_kit.providers import TestInstrumentProvider

from core.enums import Side
from core.types import TradeIntent
from nautilus_integration.adapters import (
    bar_to_market_state,
    build_bracket_order,
    build_features,
    decimal_to_price,
    decimal_to_quantity,
    position_to_snapshot,
    side_to_order_side,
)


@pytest.fixture
def instrument():
    return TestInstrumentProvider.equity("SPY")


@pytest.fixture
def bar(instrument):
    bar_type = BarType.from_str(f"{instrument.id}-5-MINUTE-LAST-EXTERNAL")
    return Bar(
        bar_type=bar_type,
        open=Price(99.5, precision=2),
        high=Price(100.5, precision=2),
        low=Price(99.0, precision=2),
        close=Price(100.0, precision=2),
        volume=Quantity(1_000_000, precision=0),
        ts_event=1_700_000_000_000_000_000,
        ts_init=1_700_000_000_000_000_000,
    )


@pytest.fixture
def order_factory():
    return OrderFactory(
        trader_id=TraderId("TESTER-001"),
        strategy_id=StrategyId("S-001"),
        clock=TestClock(),
    )


class TestSideConversion:
    def test_long_maps_to_buy(self):
        assert side_to_order_side(Side.LONG) == OrderSide.BUY

    def test_short_maps_to_sell(self):
        assert side_to_order_side(Side.SHORT) == OrderSide.SELL


class TestBarToMarketState:
    def test_extracts_ohlcv(self, bar, instrument):
        state = bar_to_market_state(bar, str(instrument.id))
        assert state["price"] == 100.0
        assert state["high"] == 100.5
        assert state["low"] == 99.0
        assert state["volume"] == 1_000_000
        assert state["timestamp"].tzinfo == timezone.utc

    def test_extra_overrides_merge_in(self, bar, instrument):
        state = bar_to_market_state(bar, str(instrument.id), extra={"vix": 22.5})
        assert state["vix"] == 22.5


class TestBuildFeatures:
    def test_builds_expected_keys(self, bar, instrument):
        features = build_features(
            bar=bar,
            instrument_id=str(instrument.id),
            timeframe="5min",
            rsi_value=25.0,
            bb_upper=105.0,
            bb_middle=100.0,
            bb_lower=95.0,
            atr_value=2.0,
            current_position_qty=Decimal(0),
            account_equity=Decimal("100000"),
        )
        assert features["price"] == Decimal("100.0")
        assert features["rsi"] == 25.0
        assert features["bb_lower"] == Decimal("95.0")
        assert features["current_position_qty"] == Decimal(0)

    def test_none_indicator_values_pass_through_as_none(self, bar, instrument):
        features = build_features(
            bar=bar,
            instrument_id=str(instrument.id),
            timeframe="5min",
            rsi_value=None,
            bb_upper=None,
            bb_middle=None,
            bb_lower=None,
            atr_value=None,
            current_position_qty=Decimal(0),
            account_equity=Decimal("100000"),
        )
        assert features["rsi"] is None
        assert features["atr"] is None


class TestPriceQuantityConversion:
    def test_decimal_to_price_respects_instrument_precision(self, instrument):
        price = decimal_to_price(Decimal("123.456"), instrument)
        assert price.precision == instrument.price_precision

    def test_decimal_to_quantity_respects_instrument_precision(self, instrument):
        qty = decimal_to_quantity(Decimal("100"), instrument)
        assert qty.precision == instrument.size_precision
        assert qty == Quantity(100, precision=instrument.size_precision)


class TestPositionToSnapshot:
    def test_converts_fields(self):
        fake_position = Mock()
        fake_position.instrument_id = "SPY.XNAS"
        fake_position.signed_qty = 100.0
        fake_position.avg_px_open = 100.0

        snapshot = position_to_snapshot(fake_position, unrealized_pnl=Decimal("50"))

        assert snapshot.instrument_id == "SPY.XNAS"
        assert snapshot.qty == Decimal("100.0")
        assert snapshot.unrealized_pnl == Decimal("50")


class TestBuildBracketOrder:
    def test_builds_limit_entry_with_sl_and_tp(self, order_factory, instrument):
        intent = TradeIntent(
            instrument_id=str(instrument.id),
            side=Side.LONG,
            entry_price=Decimal("100.0"),
            stop_loss=Decimal("95.0"),
            take_profit=Decimal("110.0"),
            requested_qty=Decimal("10"),
            confidence=0.8,
            strategy_id="mean_reversion",
            timeframe="5min",
            generated_at=__import__("datetime").datetime.now(timezone.utc),
        )

        order_list = build_bracket_order(order_factory, instrument, intent)
        orders = order_list.orders

        assert len(orders) == 3
        entry = orders[0]
        assert entry.order_type == OrderType.LIMIT
        assert entry.side == OrderSide.BUY
        assert entry.price == Price(100.0, precision=instrument.price_precision)

    def test_short_intent_produces_sell_entry(self, order_factory, instrument):
        intent = TradeIntent(
            instrument_id=str(instrument.id),
            side=Side.SHORT,
            entry_price=Decimal("100.0"),
            stop_loss=Decimal("105.0"),
            take_profit=Decimal("90.0"),
            requested_qty=Decimal("10"),
            confidence=0.8,
            strategy_id="mean_reversion",
            timeframe="5min",
            generated_at=__import__("datetime").datetime.now(timezone.utc),
        )

        order_list = build_bracket_order(order_factory, instrument, intent)
        assert order_list.orders[0].side == OrderSide.SELL
