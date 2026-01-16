"""
Backtester framework for testing strategies on historical data.
"""

from datetime import datetime, timedelta
from typing import Dict, Any, List, Optional
from dataclasses import dataclass
import pandas as pd
from loguru import logger

from strategy.base_strategy import BaseStrategy
from strategy.signal import Signal


@dataclass
class TradeResult:
    """Result of a backtested trade."""
    symbol: str
    entry_time: datetime
    exit_time: datetime
    direction: str
    entry_price: float
    exit_price: float
    size: int
    pnl: float
    commission: float
    slippage: float
    hold_duration: timedelta
    exit_reason: str  # STOP_LOSS, TAKE_PROFIT, TIME_BASED, SIGNAL


@dataclass
class BacktestResult:
    """Results of a backtest."""
    total_trades: int
    winning_trades: int
    losing_trades: int
    win_rate: float
    total_pnl: float
    total_commission: float
    total_slippage: float
    max_drawdown: float
    max_drawdown_pct: float
    sharpe_ratio: float
    profit_factor: float
    avg_win: float
    avg_loss: float
    largest_win: float
    largest_loss: float
    trades: List[TradeResult]
    equity_curve: List[Dict[str, Any]]


class Backtester:
    """
    Backtester for testing strategies on historical data.
    """
    
    def __init__(
        self,
        strategy: BaseStrategy,
        initial_capital: float = 100000,
        commission_per_trade: float = 1.0,
        slippage_bps: float = 5.0,  # Basis points (0.05%)
        max_position_size_pct: float = 10.0
    ):
        """
        Initialize backtester.
        
        Args:
            strategy: Strategy to test
            initial_capital: Starting capital
            commission_per_trade: Commission per trade
            slippage_bps: Slippage in basis points
            max_position_size_pct: Maximum position size as % of equity
        """
        self.strategy = strategy
        self.initial_capital = initial_capital
        self.commission_per_trade = commission_per_trade
        self.slippage_bps = slippage_bps / 10000  # Convert to decimal
        self.max_position_size_pct = max_position_size_pct
        
        self.equity = initial_capital
        self.cash = initial_capital
        self.positions: Dict[str, Dict[str, Any]] = {}
        self.trades: List[TradeResult] = []
        self.equity_curve: List[Dict[str, Any]] = []
        self.daily_returns: List[float] = []
    
    def run_backtest(
        self,
        historical_data: Dict[str, List[Dict[str, Any]]],
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None
    ) -> BacktestResult:
        """
        Run backtest on historical data.
        
        Args:
            historical_data: Dictionary of {symbol: [bars]}
            start_date: Start date for backtest
            end_date: End date for backtest
            
        Returns:
            BacktestResult
        """
        logger.info(f"Starting backtest for {self.strategy.name}")
        
        # Prepare data
        all_dates = set()
        for symbol_data in historical_data.values():
            for bar in symbol_data:
                all_dates.add(bar.get("timestamp"))
        
        dates = sorted(all_dates)
        
        if start_date:
            dates = [d for d in dates if d >= start_date]
        if end_date:
            dates = [d for d in dates if d <= end_date]
        
        # Process each date
        for date in dates:
            self._process_date(date, historical_data)
        
        # Calculate results
        return self._calculate_results()
    
    def _process_date(
        self,
        date: datetime,
        historical_data: Dict[str, List[Dict[str, Any]]]
    ):
        """Process a single date in the backtest."""
        # Get current market data for each symbol
        for symbol in self.strategy.symbols:
            if symbol not in historical_data:
                continue
            
            # Get bars up to current date
            bars = [b for b in historical_data[symbol] if b.get("timestamp") <= date]
            if len(bars) < self.strategy.get_required_historical_bars():
                continue
            
            current_bar = bars[-1]
            current_price = current_bar.get("close", 0)
            
            # Check existing positions
            if symbol in self.positions:
                position = self.positions[symbol]
                exit_signal = self._check_exit(symbol, position, current_bar, bars)
                
                if exit_signal:
                    self._exit_position(symbol, exit_signal["price"], exit_signal["reason"], date)
            
            # Generate new signal
            account_state = self._get_account_state()
            signal = self.strategy.generate_signal(
                symbol=symbol,
                market_data={
                    "price": current_price,
                    "volume": current_bar.get("volume", 0),
                    "timestamp": date
                },
                account_state=account_state,
                historical_data=bars
            )
            
            if signal:
                self._enter_position(signal, current_bar, date)
        
        # Record equity
        self.equity_curve.append({
            "date": date,
            "equity": self.equity,
            "cash": self.cash,
            "positions_value": sum(
                pos["size"] * pos["entry_price"] 
                for pos in self.positions.values()
            )
        })
    
    def _enter_position(self, signal: Signal, current_bar: Dict[str, Any], date: datetime):
        """Enter a position based on signal."""
        # Apply slippage
        if signal.direction == "LONG":
            entry_price = signal.entry_price * (1 + self.slippage_bps)
        else:  # SHORT
            entry_price = signal.entry_price * (1 - self.slippage_bps)
        
        # Check position size limit
        position_value = signal.size * entry_price
        max_position_value = self.equity * (self.max_position_size_pct / 100)
        
        if position_value > max_position_value:
            # Adjust size
            signal.size = int(max_position_value / entry_price)
            if signal.size <= 0:
                return
        
        # Check if we have enough cash
        required_cash = signal.size * entry_price + self.commission_per_trade
        if required_cash > self.cash:
            return  # Not enough cash
        
        # Enter position
        self.positions[signal.symbol] = {
            "size": signal.size,
            "entry_price": entry_price,
            "stop_loss": signal.stop_loss,
            "take_profit": signal.take_profit,
            "direction": signal.direction,
            "entry_time": date,
            "signal": signal
        }
        
        self.cash -= required_cash
        
        logger.debug(f"Entered {signal.direction} {signal.size} {signal.symbol} @ {entry_price:.2f}")
    
    def _check_exit(
        self,
        symbol: str,
        position: Dict[str, Any],
        current_bar: Dict[str, Any],
        historical_bars: List[Dict[str, Any]]
    ) -> Optional[Dict[str, Any]]:
        """Check if position should be exited."""
        current_price = current_bar.get("close", 0)
        direction = position["direction"]
        stop_loss = position["stop_loss"]
        take_profit = position["take_profit"]
        
        # Check stop loss
        if direction == "LONG":
            if current_price <= stop_loss:
                return {"price": stop_loss, "reason": "STOP_LOSS"}
            if current_price >= take_profit:
                return {"price": take_profit, "reason": "TAKE_PROFIT"}
        else:  # SHORT
            if current_price >= stop_loss:
                return {"price": stop_loss, "reason": "STOP_LOSS"}
            if current_price <= take_profit:
                return {"price": take_profit, "reason": "TAKE_PROFIT"}
        
        # Check strategy exit signal
        if self.strategy.should_exit_position(symbol, position, current_bar, historical_bars):
            return {"price": current_price, "reason": "SIGNAL"}
        
        return None
    
    def _exit_position(self, symbol: str, exit_price: float, reason: str, date: datetime):
        """Exit a position."""
        if symbol not in self.positions:
            return
        
        position = self.positions[symbol]
        entry_price = position["entry_price"]
        size = position["size"]
        direction = position["direction"]
        entry_time = position["entry_time"]
        
        # Apply slippage
        if direction == "LONG":
            exit_price_adj = exit_price * (1 - self.slippage_bps)
        else:  # SHORT
            exit_price_adj = exit_price * (1 + self.slippage_bps)
        
        # Calculate P&L
        if direction == "LONG":
            pnl = (exit_price_adj - entry_price) * size
        else:  # SHORT
            pnl = (entry_price - exit_price_adj) * size
        
        # Subtract commission
        commission = self.commission_per_trade
        pnl -= commission
        
        # Calculate slippage cost
        slippage = abs(exit_price - exit_price_adj) * size
        
        # Update cash and equity
        position_value = size * entry_price
        self.cash += position_value + pnl
        self.equity = self.cash
        
        # Record trade
        trade = TradeResult(
            symbol=symbol,
            entry_time=entry_time,
            exit_time=date,
            direction=direction,
            entry_price=entry_price,
            exit_price=exit_price_adj,
            size=size,
            pnl=pnl,
            commission=commission,
            slippage=slippage,
            hold_duration=date - entry_time,
            exit_reason=reason
        )
        
        self.trades.append(trade)
        
        # Calculate daily return
        if len(self.equity_curve) > 0:
            prev_equity = self.equity_curve[-1]["equity"]
            if prev_equity > 0:
                daily_return = (self.equity - prev_equity) / prev_equity
                self.daily_returns.append(daily_return)
        
        logger.debug(f"Exited {direction} {size} {symbol} @ {exit_price_adj:.2f}, P&L: ${pnl:.2f}")
        
        # Remove position
        del self.positions[symbol]
    
    def _get_account_state(self) -> Dict[str, Any]:
        """Get current account state for strategy."""
        positions_dict = {}
        for symbol, pos in self.positions.items():
            positions_dict[symbol] = {
                "size": pos["size"],
                "price": pos["entry_price"]
            }
        
        return {
            "equity": self.equity,
            "cash": self.cash,
            "daily_pnl": 0,  # Not tracked in backtest
            "weekly_pnl": 0,
            "margin_used": 0,
            "positions": positions_dict
        }
    
    def _calculate_results(self) -> BacktestResult:
        """Calculate backtest results."""
        if len(self.trades) == 0:
            return BacktestResult(
                total_trades=0,
                winning_trades=0,
                losing_trades=0,
                win_rate=0,
                total_pnl=0,
                total_commission=0,
                total_slippage=0,
                max_drawdown=0,
                max_drawdown_pct=0,
                sharpe_ratio=0,
                profit_factor=0,
                avg_win=0,
                avg_loss=0,
                largest_win=0,
                largest_loss=0,
                trades=[],
                equity_curve=self.equity_curve
            )
        
        winning_trades = [t for t in self.trades if t.pnl > 0]
        losing_trades = [t for t in self.trades if t.pnl < 0]
        
        total_pnl = sum(t.pnl for t in self.trades)
        total_commission = sum(t.commission for t in self.trades)
        total_slippage = sum(t.slippage for t in self.trades)
        
        win_rate = len(winning_trades) / len(self.trades) if self.trades else 0
        
        avg_win = sum(t.pnl for t in winning_trades) / len(winning_trades) if winning_trades else 0
        avg_loss = sum(t.pnl for t in losing_trades) / len(losing_trades) if losing_trades else 0
        
        largest_win = max((t.pnl for t in self.trades), default=0)
        largest_loss = min((t.pnl for t in self.trades), default=0)
        
        # Profit factor
        gross_profit = sum(t.pnl for t in winning_trades) if winning_trades else 0
        gross_loss = abs(sum(t.pnl for t in losing_trades)) if losing_trades else 1
        profit_factor = gross_profit / gross_loss if gross_loss > 0 else 0
        
        # Max drawdown
        max_equity = self.initial_capital
        max_drawdown = 0
        max_drawdown_pct = 0
        
        for point in self.equity_curve:
            equity = point["equity"]
            if equity > max_equity:
                max_equity = equity
            drawdown = max_equity - equity
            drawdown_pct = (drawdown / max_equity * 100) if max_equity > 0 else 0
            
            if drawdown > max_drawdown:
                max_drawdown = drawdown
                max_drawdown_pct = drawdown_pct
        
        # Sharpe ratio (simplified - annualized)
        if len(self.daily_returns) > 1:
            import numpy as np
            returns_array = np.array(self.daily_returns)
            mean_return = np.mean(returns_array)
            std_return = np.std(returns_array)
            
            if std_return > 0:
                # Annualized Sharpe (assuming 252 trading days)
                sharpe_ratio = (mean_return / std_return) * np.sqrt(252)
            else:
                sharpe_ratio = 0
        else:
            sharpe_ratio = 0
        
        return BacktestResult(
            total_trades=len(self.trades),
            winning_trades=len(winning_trades),
            losing_trades=len(losing_trades),
            win_rate=win_rate,
            total_pnl=total_pnl,
            total_commission=total_commission,
            total_slippage=total_slippage,
            max_drawdown=max_drawdown,
            max_drawdown_pct=max_drawdown_pct,
            sharpe_ratio=sharpe_ratio,
            profit_factor=profit_factor,
            avg_win=avg_win,
            avg_loss=avg_loss,
            largest_win=largest_win,
            largest_loss=largest_loss,
            trades=self.trades,
            equity_curve=self.equity_curve
        )

