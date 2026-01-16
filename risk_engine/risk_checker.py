"""
Risk checker - validates trading signals against hard risk limits.
All checks must be synchronous and fast (<10ms).
"""

from dataclasses import dataclass
from datetime import datetime, time
from typing import Optional, Dict, Any, List
import pytz
from loguru import logger

from risk_engine.risk_limits import RiskLimits


@dataclass
class RiskCheckResult:
    """Result of a risk check."""
    is_valid: bool
    reason: str = ""
    warnings: List[str] = None
    
    def __post_init__(self):
        """Initialize warnings list."""
        if self.warnings is None:
            self.warnings = []


class RiskChecker:
    """
    Validates trading signals against risk limits.
    All checks are synchronous and fast (<10ms).
    """
    
    def __init__(self, risk_limits: RiskLimits):
        """
        Initialize risk checker.
        
        Args:
            risk_limits: RiskLimits configuration
        """
        self.limits = risk_limits
        self.timezone = pytz.timezone(risk_limits.TRADING_HOURS_TIMEZONE)
    
    def check_daily_loss_limit(
        self, 
        account_equity: float, 
        daily_pnl: float
    ) -> RiskCheckResult:
        """
        Check if daily loss limit is hit.
        
        Args:
            account_equity: Current account equity
            daily_pnl: Today's P&L (negative for losses)
            
        Returns:
            RiskCheckResult
        """
        if account_equity <= 0:
            return RiskCheckResult(
                is_valid=False,
                reason="Account equity is zero or negative"
            )
        
        daily_loss_pct = abs(daily_pnl) / account_equity * 100 if daily_pnl < 0 else 0
        
        if daily_loss_pct >= self.limits.MAX_DAILY_LOSS_PCT:
            return RiskCheckResult(
                is_valid=False,
                reason=f"Daily loss limit exceeded: {daily_loss_pct:.2f}% >= {self.limits.MAX_DAILY_LOSS_PCT}%"
            )
        
        # Warning if approaching limit
        if daily_loss_pct >= self.limits.MAX_DAILY_LOSS_PCT * 0.75:
            return RiskCheckResult(
                is_valid=True,
                warnings=[f"Daily loss at {daily_loss_pct:.2f}% (75% of limit)"]
            )
        
        return RiskCheckResult(is_valid=True)
    
    def check_weekly_loss_limit(
        self,
        account_equity: float,
        weekly_pnl: float
    ) -> RiskCheckResult:
        """
        Check if weekly loss limit is hit.
        
        Args:
            account_equity: Current account equity
            weekly_pnl: This week's cumulative P&L
            
        Returns:
            RiskCheckResult
        """
        if account_equity <= 0:
            return RiskCheckResult(
                is_valid=False,
                reason="Account equity is zero or negative"
            )
        
        weekly_loss_pct = abs(weekly_pnl) / account_equity * 100 if weekly_pnl < 0 else 0
        
        if weekly_loss_pct >= self.limits.MAX_WEEKLY_LOSS_PCT:
            return RiskCheckResult(
                is_valid=False,
                reason=f"Weekly loss limit exceeded: {weekly_loss_pct:.2f}% >= {self.limits.MAX_WEEKLY_LOSS_PCT}%"
            )
        
        return RiskCheckResult(is_valid=True)
    
    def check_position_size(
        self,
        symbol: str,
        size: int,
        price: float,
        account_equity: float,
        current_positions: Dict[str, Any]
    ) -> RiskCheckResult:
        """
        Check if position size is within limits.
        
        Args:
            symbol: Trading symbol
            size: Position size (shares/contracts)
            price: Entry price
            account_equity: Account equity
            current_positions: Current open positions {symbol: {size, price, ...}}
            
        Returns:
            RiskCheckResult
        """
        position_value = size * price
        
        # Check max position size as % of equity
        position_pct = (position_value / account_equity * 100) if account_equity > 0 else 0
        
        if position_pct > self.limits.MAX_POSITION_SIZE_PCT:
            return RiskCheckResult(
                is_valid=False,
                reason=f"Position size too large: {position_pct:.2f}% > {self.limits.MAX_POSITION_SIZE_PCT}%"
            )
        
        # Check if already have position in this symbol
        if symbol in current_positions:
            existing_size = current_positions[symbol].get("size", 0)
            if existing_size != 0:
                return RiskCheckResult(
                    is_valid=False,
                    reason=f"Already have position in {symbol}: {existing_size} shares"
                )
        
        return RiskCheckResult(is_valid=True)
    
    def check_leverage(
        self,
        account_equity: float,
        total_position_value: float
    ) -> RiskCheckResult:
        """
        Check if leverage is within limits.
        
        Args:
            account_equity: Account equity
            total_position_value: Total value of all positions
            
        Returns:
            RiskCheckResult
        """
        if account_equity <= 0:
            return RiskCheckResult(
                is_valid=False,
                reason="Account equity is zero or negative"
            )
        
        leverage = total_position_value / account_equity if account_equity > 0 else 0
        
        if leverage > self.limits.MAX_LEVERAGE:
            return RiskCheckResult(
                is_valid=False,
                reason=f"Leverage too high: {leverage:.2f} > {self.limits.MAX_LEVERAGE}"
            )
        
        return RiskCheckResult(is_valid=True)
    
    def check_open_positions_count(
        self,
        open_positions: Dict[str, Any]
    ) -> RiskCheckResult:
        """
        Check if number of open positions is within limit.
        
        Args:
            open_positions: Current open positions
            
        Returns:
            RiskCheckResult
        """
        position_count = len([p for p in open_positions.values() if p.get("size", 0) != 0])
        
        if position_count >= self.limits.MAX_OPEN_POSITIONS:
            return RiskCheckResult(
                is_valid=False,
                reason=f"Too many open positions: {position_count} >= {self.limits.MAX_OPEN_POSITIONS}"
            )
        
        return RiskCheckResult(is_valid=True)
    
    def check_trading_hours(self, current_time: Optional[datetime] = None) -> RiskCheckResult:
        """
        Check if current time is within trading hours.
        
        Args:
            current_time: Current time (defaults to now)
            
        Returns:
            RiskCheckResult
        """
        if current_time is None:
            current_time = datetime.now(self.timezone)
        else:
            # Ensure timezone aware
            if current_time.tzinfo is None:
                current_time = self.timezone.localize(current_time)
            else:
                current_time = current_time.astimezone(self.timezone)
        
        # Check if weekend
        if current_time.weekday() >= 5:  # Saturday = 5, Sunday = 6
            return RiskCheckResult(
                is_valid=False,
                reason="Trading not allowed on weekends"
            )
        
        # Parse trading hours
        start_hour, start_min = map(int, self.limits.TRADING_HOURS_START.split(":"))
        end_hour, end_min = map(int, self.limits.TRADING_HOURS_END.split(":"))
        
        start_time = time(start_hour, start_min)
        end_time = time(end_hour, end_min)
        current_time_only = current_time.time()
        
        if current_time_only < start_time or current_time_only > end_time:
            return RiskCheckResult(
                is_valid=False,
                reason=f"Outside trading hours: {current_time_only} not in {start_time}-{end_time}"
            )
        
        return RiskCheckResult(is_valid=True)
    
    def check_blackout_days(self, current_date: Optional[datetime] = None) -> RiskCheckResult:
        """
        Check if current date is a blackout day.
        
        Args:
            current_date: Current date (defaults to today)
            
        Returns:
            RiskCheckResult
        """
        if current_date is None:
            current_date = datetime.now(self.timezone)
        else:
            if current_date.tzinfo is None:
                current_date = self.timezone.localize(current_date)
        
        date_str = current_date.strftime("%Y-%m-%d")
        
        if date_str in self.limits.BLACKOUT_DAYS:
            return RiskCheckResult(
                is_valid=False,
                reason=f"Blackout day: {date_str}"
            )
        
        return RiskCheckResult(is_valid=True)
    
    def check_account_health(
        self,
        account_equity: float,
        margin_used: float,
        cash: float
    ) -> RiskCheckResult:
        """
        Check account health (equity, margin, cash).
        
        Args:
            account_equity: Account equity
            margin_used: Margin used
            cash: Available cash
            
        Returns:
            RiskCheckResult
        """
        if account_equity < self.limits.MIN_ACCOUNT_EQUITY:
            return RiskCheckResult(
                is_valid=False,
                reason=f"Account equity too low: ${account_equity:.2f} < ${self.limits.MIN_ACCOUNT_EQUITY}"
            )
        
        if cash < 0:
            return RiskCheckResult(
                is_valid=False,
                reason=f"Negative cash balance: ${cash:.2f}"
            )
        
        # Warning if margin usage is high
        if account_equity > 0 and margin_used / account_equity > 0.8:
            return RiskCheckResult(
                is_valid=True,
                warnings=[f"High margin usage: {margin_used/account_equity*100:.1f}%"]
            )
        
        return RiskCheckResult(is_valid=True)
    
    def check_risk_reward_ratio(
        self,
        entry_price: float,
        stop_loss: float,
        take_profit: float,
        direction: str
    ) -> RiskCheckResult:
        """
        Check if risk-reward ratio meets minimum requirement.
        
        Args:
            entry_price: Entry price
            stop_loss: Stop loss price
            take_profit: Take profit price
            direction: "LONG" or "SHORT"
            
        Returns:
            RiskCheckResult
        """
        if direction == "LONG":
            risk = entry_price - stop_loss
            reward = take_profit - entry_price
        else:  # SHORT
            risk = stop_loss - entry_price
            reward = entry_price - take_profit
        
        if risk <= 0:
            return RiskCheckResult(
                is_valid=False,
                reason="Invalid stop loss (risk <= 0)"
            )
        
        if reward <= 0:
            return RiskCheckResult(
                is_valid=False,
                reason="Invalid take profit (reward <= 0)"
            )
        
        risk_reward_ratio = reward / risk
        
        if risk_reward_ratio < self.limits.MIN_RISK_REWARD_RATIO:
            return RiskCheckResult(
                is_valid=False,
                reason=f"Risk-reward ratio too low: {risk_reward_ratio:.2f} < {self.limits.MIN_RISK_REWARD_RATIO}"
            )
        
        return RiskCheckResult(is_valid=True)
    
    def check_risk_per_trade(
        self,
        entry_price: float,
        stop_loss: float,
        size: int,
        account_equity: float,
        direction: str
    ) -> RiskCheckResult:
        """
        Check if risk per trade is within limit.
        
        Args:
            entry_price: Entry price
            stop_loss: Stop loss price
            size: Position size
            account_equity: Account equity
            direction: "LONG" or "SHORT"
            
        Returns:
            RiskCheckResult
        """
        if direction == "LONG":
            risk_per_share = entry_price - stop_loss
        else:  # SHORT
            risk_per_share = stop_loss - entry_price
        
        if risk_per_share <= 0:
            return RiskCheckResult(
                is_valid=False,
                reason="Invalid stop loss (risk per share <= 0)"
            )
        
        total_risk = risk_per_share * size
        risk_pct = (total_risk / account_equity * 100) if account_equity > 0 else 0
        
        if risk_pct > self.limits.MAX_RISK_PER_TRADE_PCT:
            return RiskCheckResult(
                is_valid=False,
                reason=f"Risk per trade too high: {risk_pct:.2f}% > {self.limits.MAX_RISK_PER_TRADE_PCT}%"
            )
        
        return RiskCheckResult(is_valid=True)
    
    def validate_signal(
        self,
        signal: Dict[str, Any],
        account_state: Dict[str, Any]
    ) -> RiskCheckResult:
        """
        Validate a complete trading signal against all risk limits.
        This is the main entry point for risk checking.
        
        Args:
            signal: Signal dictionary with symbol, direction, entry_price, stop_loss, take_profit, size
            account_state: Account state with equity, daily_pnl, positions, etc.
            
        Returns:
            RiskCheckResult with is_valid=True if all checks pass
        """
        # Extract signal data
        symbol = signal.get("symbol")
        direction = signal.get("direction")
        entry_price = signal.get("entry_price")
        stop_loss = signal.get("stop_loss")
        take_profit = signal.get("take_profit")
        size = signal.get("size")
        
        # Extract account state
        equity = account_state.get("equity", 0)
        daily_pnl = account_state.get("daily_pnl", 0)
        weekly_pnl = account_state.get("weekly_pnl", 0)
        cash = account_state.get("cash", 0)
        margin_used = account_state.get("margin_used", 0)
        positions = account_state.get("positions", {})
        
        # Run all checks
        checks = [
            ("Trading hours", self.check_trading_hours()),
            ("Blackout days", self.check_blackout_days()),
            ("Account health", self.check_account_health(equity, margin_used, cash)),
            ("Daily loss limit", self.check_daily_loss_limit(equity, daily_pnl)),
            ("Weekly loss limit", self.check_weekly_loss_limit(equity, weekly_pnl)),
            ("Open positions count", self.check_open_positions_count(positions)),
            ("Position size", self.check_position_size(symbol, size, entry_price, equity, positions)),
            ("Risk-reward ratio", self.check_risk_reward_ratio(entry_price, stop_loss, take_profit, direction)),
            ("Risk per trade", self.check_risk_per_trade(entry_price, stop_loss, size, equity, direction)),
        ]
        
        # Calculate total position value for leverage check
        total_position_value = sum(
            pos.get("size", 0) * pos.get("price", 0) 
            for pos in positions.values()
        )
        total_position_value += size * entry_price  # Include new position
        
        checks.append(
            ("Leverage", self.check_leverage(equity, total_position_value))
        )
        
        # Collect all warnings
        all_warnings = []
        
        # Check each validation
        for check_name, result in checks:
            if not result.is_valid:
                logger.info(f"Risk check failed: {check_name} - {result.reason}")
                return RiskCheckResult(
                    is_valid=False,
                    reason=f"{check_name}: {result.reason}"
                )
            all_warnings.extend(result.warnings)
        
        return RiskCheckResult(
            is_valid=True,
            warnings=all_warnings
        )

