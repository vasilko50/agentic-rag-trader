"""Unit tests for the pure signal-generation layer."""

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from core.enums import Side
from signals.indicators import calculate_volume_sma
from signals.mean_reversion import MeanReversionParams, evaluate


def make_features(**overrides):
    features = {
        "instrument_id": "SPY",
        "timeframe": "5min",
        "price": Decimal("94.0"),
        "rsi": 25.0,
        "bb_upper": Decimal("110.0"),
        "bb_middle": Decimal("100.0"),
        "bb_lower": Decimal("95.0"),
        "atr": Decimal("2.0"),
        "current_position_qty": Decimal("0"),
        "account_equity": Decimal("100000"),
        "generated_at": datetime.now(timezone.utc),
    }
    features.update(overrides)
    return features


class TestVolumeSma:
    def test_insufficient_data(self):
        assert calculate_volume_sma([1, 2, 3], period=20) is None

    def test_computes_mean(self):
        volumes = [1000] * 20
        assert calculate_volume_sma(volumes, period=20) == 1000.0


class TestMeanReversionEvaluate:
    def test_no_signal_when_already_in_position(self):
        features = make_features(current_position_qty=Decimal("50"))
        intent = evaluate(features, MeanReversionParams())
        assert intent is None

    def test_no_signal_when_indicators_missing(self):
        features = make_features(rsi=None)
        intent = evaluate(features, MeanReversionParams())
        assert intent is None

    def test_long_signal_when_oversold_at_lower_band(self):
        features = make_features(rsi=25.0, price=Decimal("94.5"), bb_lower=Decimal("95.0"))
        intent = evaluate(features, MeanReversionParams())

        assert intent is not None
        assert intent.side is Side.LONG
        assert intent.instrument_id == "SPY"
        assert intent.stop_loss < intent.entry_price < intent.take_profit
        assert intent.requested_qty > 0

    def test_short_signal_when_overbought_at_upper_band(self):
        features = make_features(
            rsi=75.0,
            price=Decimal("109.5"),
            bb_upper=Decimal("110.0"),
            bb_lower=Decimal("95.0"),
        )
        intent = evaluate(features, MeanReversionParams())

        assert intent is not None
        assert intent.side is Side.SHORT
        assert intent.take_profit < intent.entry_price < intent.stop_loss

    def test_no_signal_in_neutral_zone(self):
        features = make_features(rsi=50.0, price=Decimal("100.0"))
        intent = evaluate(features, MeanReversionParams())
        assert intent is None

    def test_no_signal_when_zero_equity_yields_zero_size(self):
        features = make_features(account_equity=Decimal("0"))
        intent = evaluate(features, MeanReversionParams())
        assert intent is None
