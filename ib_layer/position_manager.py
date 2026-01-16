"""
Position Manager - tracks and manages open positions.
"""

from datetime import datetime, time
from typing import Dict, Any, Optional, List
from dataclasses import dataclass
from loguru import logger


@dataclass
class Position:
    """Position information."""
    symbol: str
    size: int  # Positive for long, negative for short
    entry_price: float
    current_price: float
    stop_loss: Optional[float] = None
    take_profit: Optional[float] = None
    unrealized_pnl: float = 0.0
    entry_time: Optional[datetime] = None
    max_favorable_excursion: Optional[float] = None
    max_adverse_excursion: Optional[float] = None


class PositionManager:
    """Manages open positions."""
    
    def __init__(self, ib_client, data_recorder):
        """
        Initialize position manager.
        
        Args:
            ib_client: IBClient instance
            data_recorder: DataRecorder instance
        """
        self.ib_client = ib_client
        self.data_recorder = data_recorder
        self.positions: Dict[str, Position] = {}
        self.trade_ids: Dict[str, int] = {}  # symbol -> trade_id
    
    async def update_positions(self):
        """Update positions from IB account state."""
        try:
            account_state = await self.ib_client.get_account_state()
            ib_positions = account_state.get("positions", {})
            
            # Update existing positions
            for symbol, pos_info in ib_positions.items():
                size = int(pos_info.get("size", 0))
                
                if size == 0:
                    # Position closed
                    if symbol in self.positions:
                        await self._close_position(symbol, pos_info.get("price", 0))
                    continue
                
                # Update or create position
                if symbol in self.positions:
                    self.positions[symbol].size = size
                    self.positions[symbol].current_price = pos_info.get("price", 0)
                    self.positions[symbol].unrealized_pnl = pos_info.get("unrealized_pnl", 0)
                else:
                    # New position (detected from IB, might be manual trade)
                    self.positions[symbol] = Position(
                        symbol=symbol,
                        size=size,
                        entry_price=pos_info.get("price", 0),
                        current_price=pos_info.get("price", 0),
                        entry_time=datetime.utcnow()
                    )
                    logger.warning(f"Detected new position in {symbol} (possibly manual trade)")
            
            # Check for positions that closed
            for symbol in list(self.positions.keys()):
                if symbol not in ib_positions or ib_positions[symbol].get("size", 0) == 0:
                    if symbol in self.positions:
                        await self._close_position(symbol, self.positions[symbol].current_price)
                        
        except Exception as e:
            logger.error(f"Failed to update positions: {e}")
    
    async def add_position(
        self,
        symbol: str,
        size: int,
        entry_price: float,
        stop_loss: Optional[float] = None,
        take_profit: Optional[float] = None,
        trade_id: Optional[int] = None
    ):
        """
        Add a new position.
        
        Args:
            symbol: Trading symbol
            size: Position size (positive for long, negative for short)
            entry_price: Entry price
            stop_loss: Stop loss price
            take_profit: Take profit price
            trade_id: Trade ID from database
        """
        position = Position(
            symbol=symbol,
            size=size,
            entry_price=entry_price,
            current_price=entry_price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            entry_time=datetime.utcnow(),
            max_favorable_excursion=entry_price,
            max_adverse_excursion=entry_price
        )
        
        self.positions[symbol] = position
        
        if trade_id:
            self.trade_ids[symbol] = trade_id
        
        logger.info(f"Added position: {symbol} {size} @ {entry_price}")
    
    async def _close_position(self, symbol: str, exit_price: float):
        """Close a position."""
        if symbol not in self.positions:
            return
        
        position = self.positions[symbol]
        
        # Calculate P&L
        if position.size > 0:  # Long
            pnl = (exit_price - position.entry_price) * position.size
        else:  # Short
            pnl = (position.entry_price - exit_price) * abs(position.size)
        
        # Update trade in database
        if symbol in self.trade_ids:
            trade_id = self.trade_ids[symbol]
            self.data_recorder.update_trade_exit(
                trade_id=trade_id,
                exit_price=exit_price,
                pnl=pnl,
                exit_reason="MANUAL",  # Could be improved to detect actual reason
                max_favorable_excursion=position.max_favorable_excursion,
                max_adverse_excursion=position.max_adverse_excursion
            )
        
        logger.info(f"Closed position: {symbol} @ {exit_price}, P&L: ${pnl:.2f}")
        
        # Remove from tracking
        del self.positions[symbol]
        if symbol in self.trade_ids:
            del self.trade_ids[symbol]
    
    def get_positions(self) -> Dict[str, Position]:
        """Get all open positions."""
        return self.positions.copy()
    
    def get_position(self, symbol: str) -> Optional[Position]:
        """Get position for a symbol."""
        return self.positions.get(symbol)
    
    def get_total_exposure(self) -> float:
        """Calculate total position exposure."""
        return sum(
            abs(pos.size * pos.current_price)
            for pos in self.positions.values()
        )
    
    def get_portfolio_pnl(self) -> float:
        """Calculate total unrealized P&L."""
        return sum(
            pos.unrealized_pnl
            for pos in self.positions.values()
        )
    
    async def check_stop_losses_and_targets(self, market_data: Dict[str, Dict[str, Any]]):
        """
        Check if any positions hit stop loss or take profit.
        
        Args:
            market_data: Dictionary of {symbol: {price, ...}}
        """
        positions_to_close = []
        
        for symbol, position in self.positions.items():
            if symbol not in market_data:
                continue
            
            current_price = market_data[symbol].get("price", position.current_price)
            position.current_price = current_price
            
            # Update MFE/MAE
            if position.size > 0:  # Long
                if position.max_favorable_excursion is None or current_price > position.max_favorable_excursion:
                    position.max_favorable_excursion = current_price
                if position.max_adverse_excursion is None or current_price < position.max_adverse_excursion:
                    position.max_adverse_excursion = current_price
                
                # Check stop loss
                if position.stop_loss and current_price <= position.stop_loss:
                    positions_to_close.append((symbol, "STOP_LOSS", current_price))
                
                # Check take profit
                if position.take_profit and current_price >= position.take_profit:
                    positions_to_close.append((symbol, "TAKE_PROFIT", current_price))
            else:  # Short
                if position.max_favorable_excursion is None or current_price < position.max_favorable_excursion:
                    position.max_favorable_excursion = current_price
                if position.max_adverse_excursion is None or current_price > position.max_adverse_excursion:
                    position.max_adverse_excursion = current_price
                
                # Check stop loss
                if position.stop_loss and current_price >= position.stop_loss:
                    positions_to_close.append((symbol, "STOP_LOSS", current_price))
                
                # Check take profit
                if position.take_profit and current_price <= position.take_profit:
                    positions_to_close.append((symbol, "TAKE_PROFIT", current_price))
        
        # Close positions that hit stops/targets
        for symbol, reason, price in positions_to_close:
            await self._close_position(symbol, price)
            logger.info(f"Position {symbol} closed: {reason} @ {price}")
    
    async def close_positions_before_market_close(self, minutes_before: int = 5):
        """
        Close all positions N minutes before market close.
        
        Args:
            minutes_before: Minutes before market close to start closing
        """
        # This would need market hours from config
        # For now, just a placeholder
        pass

