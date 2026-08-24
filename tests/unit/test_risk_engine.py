"""Unit tests for the risk engine (Nautilus-independent domain layer)."""

from datetime import datetime, timezone
from decimal import Decimal

import pytest
import pytz

from core.enums import Side
from core.types import AccountSnapshot, PositionSnapshot, TradeIntent
from risk.limits import RiskLimits
from risk.engine import RiskEngine


def make_account(
    equity=Decimal("100000"),
    daily_pnl=Decimal("0"),
    weekly_pnl=Decimal("0"),
    cash=Decimal("100000"),
    margin_used=Decimal("0"),
    positions=None,
) -> AccountSnapshot:
    return AccountSnapshot(
        equity=equity,
        cash=cash,
        margin_used=margin_used,
        daily_pnl=daily_pnl,
        weekly_pnl=weekly_pnl,
        positions=positions or {},
        timestamp=datetime.now(timezone.utc),
    )


def make_intent(
    entry_price=Decimal("100.0"),
    stop_loss=Decimal("95.0"),
    take_profit=Decimal("110.0"),
    qty=Decimal("100"),
    instrument_id="SPY",
    side=Side.LONG,
) -> TradeIntent:
    return TradeIntent(
        instrument_id=instrument_id,
        side=side,
        entry_price=entry_price,
        stop_loss=stop_loss,
        take_profit=take_profit,
        requested_qty=qty,
        confidence=0.8,
        strategy_id="test",
        timeframe="5min",
        generated_at=datetime.now(timezone.utc),
    )


class TestRiskLimits:
    def test_default_limits(self):
        limits = RiskLimits()
        assert limits.MAX_DAILY_LOSS_PCT == 2.0
        assert limits.MAX_POSITION_SIZE_PCT == 10.0
        assert limits.MAX_OPEN_POSITIONS == 5

    def test_from_config(self):
        from orchestrator.config import RiskConfig, PositionSizingConfig

        config = RiskConfig(
            max_daily_loss_pct=3.0,
            max_position_size_pct=15.0,
            position_sizing=PositionSizingConfig(method="FIXED_PCT"),
        )

        limits = RiskLimits.from_config(config)
        assert limits.MAX_DAILY_LOSS_PCT == 3.0
        assert limits.MAX_POSITION_SIZE_PCT == 15.0
        assert limits.POSITION_SIZING_METHOD == "FIXED_PCT"


class TestTradeIntent:
    def test_valid_long_geometry(self):
        intent = make_intent()
        assert intent.risk_reward_ratio == pytest.approx(2.0)

    def test_invalid_long_stop_above_entry_rejected(self):
        with pytest.raises(ValueError):
            make_intent(stop_loss=Decimal("105.0"))

    def test_with_qty_returns_new_frozen_copy(self):
        intent = make_intent(qty=Decimal("100"))
        downgraded = intent.with_qty(Decimal("50"))
        assert intent.requested_qty == Decimal("100")
        assert downgraded.requested_qty == Decimal("50")


class TestRiskEngine:
    @pytest.fixture
    def engine(self):
        return RiskEngine(RiskLimits(TRADING_HOURS_START="00:00", TRADING_HOURS_END="23:59"))

    def test_check_daily_loss_limit_pass(self, engine):
        result = engine.check_daily_loss_limit(Decimal("100000"), Decimal("-1000"))
        assert result.approved is True

    def test_check_daily_loss_limit_fail(self, engine):
        result = engine.check_daily_loss_limit(Decimal("100000"), Decimal("-2500"))
        assert result.approved is False
        assert "Daily loss limit exceeded" in result.reason

    def test_check_daily_loss_limit_warning(self, engine):
        result = engine.check_daily_loss_limit(Decimal("100000"), Decimal("-1500"))
        assert result.approved is True
        assert len(result.warnings) > 0

    def test_check_position_size_pass(self, engine):
        account = make_account()
        result = engine.check_position_size("SPY", Decimal("100"), Decimal("100.0"), account)
        assert result.approved is True

    def test_check_position_size_fail_too_large(self, engine):
        account = make_account()
        result = engine.check_position_size("SPY", Decimal("2000"), Decimal("100.0"), account)
        assert result.approved is False
        assert "Position size too large" in result.reason

    def test_check_position_size_fail_existing(self, engine):
        account = make_account(
            positions={"SPY": PositionSnapshot(instrument_id="SPY", qty=Decimal("50"), avg_price=Decimal("100"))}
        )
        result = engine.check_position_size("SPY", Decimal("100"), Decimal("100.0"), account)
        assert result.approved is False
        assert "Already have position" in result.reason

    def test_check_leverage_pass(self, engine):
        result = engine.check_leverage(Decimal("100000"), Decimal("150000"))
        assert result.approved is True

    def test_check_leverage_fail(self, engine):
        result = engine.check_leverage(Decimal("100000"), Decimal("250000"))
        assert result.approved is False
        assert "Leverage too high" in result.reason

    def test_check_open_positions_count_pass(self, engine):
        account = make_account(
            positions={
                "SPY": PositionSnapshot(instrument_id="SPY", qty=Decimal("100"), avg_price=Decimal("100")),
                "QQQ": PositionSnapshot(instrument_id="QQQ", qty=Decimal("50"), avg_price=Decimal("100")),
            }
        )
        result = engine.check_open_positions_count(account)
        assert result.approved is True

    def test_check_open_positions_count_fail(self, engine):
        positions = {
            f"SYM{i}": PositionSnapshot(instrument_id=f"SYM{i}", qty=Decimal("100"), avg_price=Decimal("100"))
            for i in range(5)
        }
        account = make_account(positions=positions)
        result = engine.check_open_positions_count(account)
        assert result.approved is False
        assert "Too many open positions" in result.reason

    def test_check_trading_hours_pass(self):
        engine = RiskEngine(RiskLimits())
        tz = pytz.timezone("America/New_York")
        test_time = tz.localize(datetime(2024, 1, 15, 10, 0, 0))  # Monday 10 AM
        result = engine.check_trading_hours(test_time)
        assert result.approved is True

    def test_check_trading_hours_fail_weekend(self):
        engine = RiskEngine(RiskLimits())
        tz = pytz.timezone("America/New_York")
        test_time = tz.localize(datetime(2024, 1, 13, 10, 0, 0))  # Saturday
        result = engine.check_trading_hours(test_time)
        assert result.approved is False
        assert "weekends" in result.reason.lower()

    def test_check_trading_hours_fail_outside_hours(self):
        engine = RiskEngine(RiskLimits())
        tz = pytz.timezone("America/New_York")
        test_time = tz.localize(datetime(2024, 1, 15, 8, 0, 0))  # Monday 8 AM
        result = engine.check_trading_hours(test_time)
        assert result.approved is False
        assert "Outside trading hours" in result.reason

    def test_check_blackout_days_fail(self, engine):
        engine.limits.BLACKOUT_DAYS = ["2024-12-25"]
        tz = pytz.timezone("America/New_York")
        test_date = tz.localize(datetime(2024, 12, 25, 10, 0, 0))
        result = engine.check_blackout_days(test_date)
        assert result.approved is False
        assert "Blackout day" in result.reason

    def test_check_account_health_fail_low_equity(self, engine):
        result = engine.check_account_health(Decimal("5000"), Decimal("0"), Decimal("5000"))
        assert result.approved is False
        assert "Account equity too low" in result.reason

    def test_check_risk_reward_ratio_pass(self, engine):
        intent = make_intent(take_profit=Decimal("110.0"))
        result = engine.check_risk_reward_ratio(intent)
        assert result.approved is True

    def test_check_risk_reward_ratio_fail(self, engine):
        intent = make_intent(take_profit=Decimal("108.0"))  # 1.6:1
        result = engine.check_risk_reward_ratio(intent)
        assert result.approved is False
        assert "Risk-reward ratio too low" in result.reason

    def test_check_full_pass(self, engine):
        intent = make_intent()
        account = make_account()
        a_monday = pytz.timezone("America/New_York").localize(datetime(2024, 1, 15, 10, 0, 0))
        result = engine.check(intent, account, current_time=a_monday)
        assert result.approved is True
        assert result.approved_qty == intent.requested_qty

    def test_check_full_fail_low_rr_and_daily_limit(self, engine):
        intent = make_intent(take_profit=Decimal("108.0"))
        account = make_account(daily_pnl=Decimal("-2000"))
        a_monday = pytz.timezone("America/New_York").localize(datetime(2024, 1, 15, 10, 0, 0))
        result = engine.check(intent, account, current_time=a_monday)
        assert result.approved is False
