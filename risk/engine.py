"""Risk engine — validates TradeIntents against hard risk limits.
All checks are synchronous and fast (<10ms), with no external API calls.

This is called twice per intent in the decision pipeline (migration plan
§4.8): once *before* the agentic reviewer, and once *after* — the
post-check is mandatory and is never skipped, since a DOWNGRADE changes
the risk picture.
"""

from dataclasses import dataclass, field
from datetime import datetime, time
from decimal import Decimal
from typing import List, Optional

import pytz
from loguru import logger

from core.enums import Side
from core.types import AccountSnapshot, RiskVerdict, TradeIntent
from risk.limits import RiskLimits


def _approve(warnings: Optional[List[str]] = None) -> RiskVerdict:
    return RiskVerdict(approved=True, warnings=warnings or [])


def _reject(reason: str) -> RiskVerdict:
    return RiskVerdict(approved=False, reason=reason)


class RiskEngine:
    """
    Validates TradeIntents against risk limits.
    All checks are synchronous and fast (<10ms).
    """

    def __init__(self, risk_limits: RiskLimits):
        self.limits = risk_limits
        self.timezone = pytz.timezone(risk_limits.TRADING_HOURS_TIMEZONE)

    def check_daily_loss_limit(
        self, account_equity: Decimal, daily_pnl: Decimal
    ) -> RiskVerdict:
        if account_equity <= 0:
            return _reject("Account equity is zero or negative")

        daily_loss_pct = (
            abs(daily_pnl) / account_equity * 100 if daily_pnl < 0 else Decimal(0)
        )

        if daily_loss_pct >= self.limits.MAX_DAILY_LOSS_PCT:
            return _reject(
                f"Daily loss limit exceeded: {daily_loss_pct:.2f}% >= "
                f"{self.limits.MAX_DAILY_LOSS_PCT}%"
            )

        if daily_loss_pct >= Decimal(str(self.limits.MAX_DAILY_LOSS_PCT)) * Decimal("0.75"):
            return _approve([f"Daily loss at {daily_loss_pct:.2f}% (75% of limit)"])

        return _approve()

    def check_weekly_loss_limit(
        self, account_equity: Decimal, weekly_pnl: Decimal
    ) -> RiskVerdict:
        if account_equity <= 0:
            return _reject("Account equity is zero or negative")

        weekly_loss_pct = (
            abs(weekly_pnl) / account_equity * 100 if weekly_pnl < 0 else Decimal(0)
        )

        if weekly_loss_pct >= self.limits.MAX_WEEKLY_LOSS_PCT:
            return _reject(
                f"Weekly loss limit exceeded: {weekly_loss_pct:.2f}% >= "
                f"{self.limits.MAX_WEEKLY_LOSS_PCT}%"
            )

        return _approve()

    def check_position_size(
        self,
        instrument_id: str,
        qty: Decimal,
        price: Decimal,
        account: AccountSnapshot,
        contract_multiplier: Decimal = Decimal(1),
    ) -> RiskVerdict:
        position_value = qty * price * contract_multiplier
        position_pct = (
            (position_value / account.equity * 100) if account.equity > 0 else Decimal(0)
        )

        if position_pct > self.limits.MAX_POSITION_SIZE_PCT:
            return _reject(
                f"Position size too large: {position_pct:.2f}% > "
                f"{self.limits.MAX_POSITION_SIZE_PCT}%"
            )

        existing = account.positions.get(instrument_id)
        if existing and existing.qty != 0:
            return _reject(
                f"Already have position in {instrument_id}: {existing.qty} units"
            )

        return _approve()

    def check_leverage(
        self, account_equity: Decimal, total_position_value: Decimal
    ) -> RiskVerdict:
        if account_equity <= 0:
            return _reject("Account equity is zero or negative")

        leverage = total_position_value / account_equity

        if leverage > self.limits.MAX_LEVERAGE:
            return _reject(
                f"Leverage too high: {leverage:.2f} > {self.limits.MAX_LEVERAGE}"
            )

        return _approve()

    def check_open_positions_count(self, account: AccountSnapshot) -> RiskVerdict:
        count = account.open_position_count()

        if count >= self.limits.MAX_OPEN_POSITIONS:
            return _reject(
                f"Too many open positions: {count} >= {self.limits.MAX_OPEN_POSITIONS}"
            )

        return _approve()

    def check_trading_hours(self, current_time: Optional[datetime] = None) -> RiskVerdict:
        if not self.limits.ENFORCE_TRADING_HOURS:
            return _approve()

        if current_time is None:
            current_time = datetime.now(self.timezone)
        elif current_time.tzinfo is None:
            current_time = self.timezone.localize(current_time)
        else:
            current_time = current_time.astimezone(self.timezone)

        if current_time.weekday() >= 5:  # Saturday = 5, Sunday = 6
            return _reject("Trading not allowed on weekends")

        start_hour, start_min = map(int, self.limits.TRADING_HOURS_START.split(":"))
        end_hour, end_min = map(int, self.limits.TRADING_HOURS_END.split(":"))

        start_time = time(start_hour, start_min)
        end_time = time(end_hour, end_min)
        current_time_only = current_time.time()

        if current_time_only < start_time or current_time_only > end_time:
            return _reject(
                f"Outside trading hours: {current_time_only} not in "
                f"{start_time}-{end_time}"
            )

        return _approve()

    def check_blackout_days(self, current_date: Optional[datetime] = None) -> RiskVerdict:
        if current_date is None:
            current_date = datetime.now(self.timezone)
        elif current_date.tzinfo is None:
            current_date = self.timezone.localize(current_date)

        date_str = current_date.strftime("%Y-%m-%d")

        if date_str in self.limits.BLACKOUT_DAYS:
            return _reject(f"Blackout day: {date_str}")

        return _approve()

    def check_account_health(
        self, account_equity: Decimal, margin_used: Decimal, cash: Decimal
    ) -> RiskVerdict:
        if account_equity < self.limits.MIN_ACCOUNT_EQUITY:
            return _reject(
                f"Account equity too low: ${account_equity:.2f} < "
                f"${self.limits.MIN_ACCOUNT_EQUITY}"
            )

        if cash < 0:
            return _reject(f"Negative cash balance: ${cash:.2f}")

        if account_equity > 0 and margin_used / account_equity > Decimal("0.8"):
            return _approve(
                [f"High margin usage: {margin_used / account_equity * 100:.1f}%"]
            )

        return _approve()

    def check_risk_reward_ratio(self, intent: TradeIntent) -> RiskVerdict:
        risk = intent.risk_per_unit
        reward = intent.reward_per_unit

        if risk <= 0:
            return _reject("Invalid stop loss (risk <= 0)")
        if reward <= 0:
            return _reject("Invalid take profit (reward <= 0)")

        ratio = intent.risk_reward_ratio
        if ratio < self.limits.MIN_RISK_REWARD_RATIO:
            return _reject(
                f"Risk-reward ratio too low: {ratio:.2f} < "
                f"{self.limits.MIN_RISK_REWARD_RATIO}"
            )

        return _approve()

    def check_risk_per_trade(
        self, intent: TradeIntent, account_equity: Decimal, contract_multiplier: Decimal = Decimal(1)
    ) -> RiskVerdict:
        risk_per_unit = intent.risk_per_unit * contract_multiplier
        if risk_per_unit <= 0:
            return _reject("Invalid stop loss (risk per unit <= 0)")

        total_risk = risk_per_unit * intent.requested_qty
        risk_pct = (total_risk / account_equity * 100) if account_equity > 0 else Decimal(0)

        if risk_pct > self.limits.MAX_RISK_PER_TRADE_PCT:
            return _reject(
                f"Risk per trade too high: {risk_pct:.2f}% > "
                f"{self.limits.MAX_RISK_PER_TRADE_PCT}%"
            )

        return _approve()

    def check(
        self,
        intent: TradeIntent,
        account: AccountSnapshot,
        current_time: Optional[datetime] = None,
        contract_multiplier: Decimal = Decimal(1),
    ) -> RiskVerdict:
        """
        Validate a complete TradeIntent against all risk limits.
        ``contract_multiplier``: dollars per 1.0 of price (futures; 1 for shares).
        This is the main entry point, called both pre- and post-review.

        Returns:
            RiskVerdict with approved=True (and approved_qty set to the
            intent's requested_qty) if every check passes.
        """
        checks = [
            ("Trading hours", self.check_trading_hours(current_time)),
            ("Blackout days", self.check_blackout_days(current_time)),
            (
                "Account health",
                self.check_account_health(account.equity, account.margin_used, account.cash),
            ),
            ("Daily loss limit", self.check_daily_loss_limit(account.equity, account.daily_pnl)),
            (
                "Weekly loss limit",
                self.check_weekly_loss_limit(account.equity, account.weekly_pnl),
            ),
            ("Open positions count", self.check_open_positions_count(account)),
            (
                "Position size",
                self.check_position_size(
                    intent.instrument_id, intent.requested_qty, intent.entry_price, account, contract_multiplier
                ),
            ),
            ("Risk-reward ratio", self.check_risk_reward_ratio(intent)),
            ("Risk per trade", self.check_risk_per_trade(intent, account.equity, contract_multiplier)),
        ]

        total_position_value = (
            account.total_position_value() + intent.requested_qty * intent.entry_price
        ) * contract_multiplier
        checks.append(
            ("Leverage", self.check_leverage(account.equity, total_position_value))
        )

        all_warnings: List[str] = []
        for check_name, result in checks:
            if not result.approved:
                logger.info(f"Risk check failed: {check_name} - {result.reason}")
                return _reject(f"{check_name}: {result.reason}")
            all_warnings.extend(result.warnings)

        return RiskVerdict(
            approved=True,
            approved_qty=intent.requested_qty,
            warnings=all_warnings,
        )
