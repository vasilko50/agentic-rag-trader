"""
Order Manager - handles order execution and tracking.
"""

import asyncio
from datetime import datetime
from typing import Dict, Any, Optional
from enum import Enum
from dataclasses import dataclass
from loguru import logger

try:
    from ib_insync import Order, LimitOrder, MarketOrder, StopOrder, BracketOrder
    IB_AVAILABLE = True
except ImportError:
    IB_AVAILABLE = False


class OrderStatus(Enum):
    """Order status."""
    PENDING = "pending"
    SUBMITTED = "submitted"
    FILLED = "filled"
    PARTIALLY_FILLED = "partially_filled"
    CANCELLED = "cancelled"
    REJECTED = "rejected"


@dataclass
class OrderResult:
    """Order execution result."""
    success: bool
    order_id: Optional[str] = None
    status: Optional[OrderStatus] = None
    filled_price: Optional[float] = None
    filled_size: Optional[int] = None
    error: Optional[str] = None


class OrderManager:
    """Manages order execution and tracking."""
    
    def __init__(self, ib_client):
        """
        Initialize order manager.
        
        Args:
            ib_client: IBClient instance
        """
        self.ib_client = ib_client
        self.active_orders: Dict[str, Dict[str, Any]] = {}  # order_id -> order info
    
    async def place_market_order(
        self,
        symbol: str,
        quantity: int,
        action: str,  # "BUY" or "SELL"
        order_id: Optional[str] = None
    ) -> OrderResult:
        """
        Place a market order.
        
        Args:
            symbol: Trading symbol
            quantity: Number of shares/contracts
            action: "BUY" or "SELL"
            order_id: Optional order ID
            
        Returns:
            OrderResult
        """
        if not IB_AVAILABLE:
            logger.warning(f"Mock mode: placing market order {action} {quantity} {symbol}")
            return OrderResult(
                success=True,
                order_id=order_id or f"MOCK_{datetime.utcnow().timestamp()}",
                status=OrderStatus.FILLED,
                filled_price=100.0,  # Mock price
                filled_size=quantity
            )
        
        if not self.ib_client.is_connected():
            return OrderResult(
                success=False,
                error="Not connected to IB"
            )
        
        try:
            from ib_insync import Stock, MarketOrder
            
            contract = Stock(symbol, "SMART", "USD")
            order = MarketOrder(action, quantity)
            
            if order_id:
                order.orderId = int(order_id)
            
            trade = self.ib_client.ib.placeOrder(contract, order)
            
            # Wait for order to be submitted
            await asyncio.sleep(0.5)
            
            order_id_str = str(trade.order.orderId)
            self.active_orders[order_id_str] = {
                "symbol": symbol,
                "action": action,
                "quantity": quantity,
                "order_type": "MARKET",
                "status": OrderStatus.SUBMITTED,
                "timestamp": datetime.utcnow()
            }
            
            logger.info(f"Placed market order: {action} {quantity} {symbol} (order_id: {order_id_str})")
            
            return OrderResult(
                success=True,
                order_id=order_id_str,
                status=OrderStatus.SUBMITTED
            )
            
        except Exception as e:
            logger.error(f"Failed to place market order: {e}")
            return OrderResult(
                success=False,
                error=str(e)
            )
    
    async def place_bracket_order(
        self,
        symbol: str,
        quantity: int,
        entry_price: float,
        stop_loss: float,
        take_profit: float,
        action: str = "BUY"
    ) -> OrderResult:
        """
        Place a bracket order (entry + stop loss + take profit).
        
        Args:
            symbol: Trading symbol
            quantity: Number of shares/contracts
            entry_price: Entry limit price
            stop_loss: Stop loss price
            take_profit: Take profit price
            action: "BUY" or "SELL"
            
        Returns:
            OrderResult
        """
        if not IB_AVAILABLE:
            logger.warning(f"Mock mode: placing bracket order {action} {quantity} {symbol}")
            return OrderResult(
                success=True,
                order_id=f"MOCK_{datetime.utcnow().timestamp()}",
                status=OrderStatus.FILLED,
                filled_price=entry_price,
                filled_size=quantity
            )
        
        if not self.ib_client.is_connected():
            return OrderResult(
                success=False,
                error="Not connected to IB"
            )
        
        try:
            from ib_insync import Stock, LimitOrder, StopOrder
            
            contract = Stock(symbol, "SMART", "USD")
            
            # Create parent order (entry) with explicit GTC to avoid preset conflicts
            parent = LimitOrder(action, quantity, entry_price)
            parent.tif = "GTC"  # Good Till Cancelled - prevents DAY preset override
            parent.transmit = True  # Transmit immediately
            
            # Determine exit action (opposite of entry)
            exit_action = "SELL" if action == "BUY" else "BUY"
            
            # Place parent order first
            parent_trade = self.ib_client.ib.placeOrder(contract, parent)
            
            # Wait for IB to assign orderId to parent
            await asyncio.sleep(0.3)
            
            # Get parent orderId from the trade
            parent_order_id = parent_trade.order.orderId  # Keep as int for IB API
            parent_order_id_str = str(parent_order_id)
            logger.info(f"Parent order placed with orderId: {parent_order_id_str}")
            
            # Create stop loss order with parentId (must be int)
            stop_order = StopOrder(exit_action, quantity, stop_loss)
            stop_order.tif = "GTC"  # Good Till Cancelled
            stop_order.parentId = parent_order_id
            
            # Create take profit order with parentId (must be int)
            take_profit_order = LimitOrder(exit_action, quantity, take_profit)
            take_profit_order.tif = "GTC"  # Good Till Cancelled
            take_profit_order.parentId = parent_order_id
            
            # Place stop and take profit orders
            self.ib_client.ib.placeOrder(contract, stop_order)
            self.ib_client.ib.placeOrder(contract, take_profit_order)
            
            logger.info(f"Placed bracket order: parent={parent_order_id_str}, stopLoss and takeProfit linked")
            
            # Wait for all orders to be submitted and check status
            # Check order status multiple times with increasing delays
            # IB may take time to update order status after cancellation
            order_status = None
            for attempt in range(5):  # More attempts
                await asyncio.sleep(0.5 + attempt * 0.3)  # 0.5s, 0.8s, 1.1s, 1.4s, 1.7s
                try:
                    # Refresh order status
                    self.ib_client.ib.reqAllOpenOrders()
                    await asyncio.sleep(0.2)  # Give time for status update
                    
                    # First check the original trade object (it gets updated)
                    order_status = parent_trade.orderStatus.status
                    
                    # Also look in openTrades
                    for t in self.ib_client.ib.openTrades():
                        if t.order.orderId == parent_order_id:
                            order_status = t.orderStatus.status
                            break
                    
                    logger.debug(f"Order {parent_order_id_str} status check #{attempt + 1}: {order_status}")
                    
                    if order_status in ['Cancelled', 'Rejected', 'Inactive']:
                        # Get error message from log entries if available
                        error_msg = f"Order was {order_status}"
                        if parent_trade.log:
                            last_log = parent_trade.log[-1]
                            if last_log.message:
                                error_msg = last_log.message
                        logger.warning(f"Bracket order {parent_order_id_str} was {order_status}: {error_msg}")
                        return OrderResult(
                            success=False,
                            error=error_msg,
                            order_id=parent_order_id_str,
                            status=OrderStatus.REJECTED if order_status == 'Rejected' else OrderStatus.CANCELLED
                        )
                    elif order_status in ['Filled', 'PartiallyFilled', 'Submitted', 'PreSubmitted']:
                        # Order is active or filled, good to go
                        break
                except Exception as e:
                    logger.debug(f"Could not check order status (attempt {attempt + 1}): {e}")
            
            # Final check - if still no valid status, check parent_trade one more time
            if order_status is None or order_status in ['PendingSubmit']:
                order_status = parent_trade.orderStatus.status
                if order_status in ['Cancelled', 'Rejected', 'Inactive']:
                    error_msg = f"Order was {order_status}"
                    # Try to get error message from log entries (check all logs, not just last)
                    if parent_trade.log:
                        for log_entry in reversed(parent_trade.log):  # Check from most recent to oldest
                            if log_entry.message and len(log_entry.message) > len(error_msg):
                                error_msg = log_entry.message
                                break
                    logger.warning(f"Bracket order {parent_order_id_str} final check: {order_status}")
                    return OrderResult(
                        success=False,
                        error=error_msg,
                        order_id=parent_order_id_str,
                        status=OrderStatus.REJECTED if order_status == 'Rejected' else OrderStatus.CANCELLED
                    )
            
            # Additional check: if order_status is Inactive/Cancelled/Rejected after loop, return error
            if order_status in ['Cancelled', 'Rejected', 'Inactive']:
                error_msg = f"Order was {order_status}"
                # Try to get full error message from log entries
                if parent_trade.log:
                    for log_entry in reversed(parent_trade.log):
                        if log_entry.message and ("KID" in log_entry.message or "No Trading Permission" in log_entry.message or "Ineligible" in log_entry.message):
                            error_msg = log_entry.message
                            break
                        elif log_entry.message and len(log_entry.message) > len(error_msg):
                            error_msg = log_entry.message
                logger.warning(f"Bracket order {parent_order_id_str} final check: {order_status} - {error_msg[:100]}")
                return OrderResult(
                    success=False,
                    error=error_msg,
                    order_id=parent_order_id_str,
                    status=OrderStatus.REJECTED if order_status == 'Rejected' else OrderStatus.CANCELLED
                )
            
            # Order is submitted (or filled), record it
            self.active_orders[parent_order_id_str] = {
                "symbol": symbol,
                "action": action,
                "quantity": quantity,
                "order_type": "BRACKET",
                "entry_price": entry_price,
                "stop_loss": stop_loss,
                "take_profit": take_profit,
                "status": OrderStatus.SUBMITTED,
                "timestamp": datetime.utcnow()
            }
            
            logger.info(f"Placed bracket order: {action} {quantity} {symbol} @ {entry_price} (SL: {stop_loss}, TP: {take_profit})")
            
            return OrderResult(
                success=True,
                order_id=parent_order_id_str,
                status=OrderStatus.SUBMITTED
            )
            
        except Exception as e:
            logger.error(f"Failed to place bracket order: {e}")
            return OrderResult(
                success=False,
                error=str(e)
            )
    
    async def cancel_order(self, order_id: str) -> bool:
        """
        Cancel an active order.
        
        Args:
            order_id: Order ID
            
        Returns:
            True if cancelled successfully
        """
        if not IB_AVAILABLE:
            logger.warning(f"Mock mode: cancelling order {order_id}")
            if order_id in self.active_orders:
                self.active_orders[order_id]["status"] = OrderStatus.CANCELLED
            return True
        
        if not self.ib_client.is_connected():
            return False
        
        try:
            # Find the order
            order = self.ib_client.ib.reqAllOpenOrders()
            for o in order:
                if str(o.order.orderId) == order_id:
                    self.ib_client.ib.cancelOrder(o.order)
                    
                    if order_id in self.active_orders:
                        self.active_orders[order_id]["status"] = OrderStatus.CANCELLED
                    
                    logger.info(f"Cancelled order {order_id}")
                    return True
            
            logger.warning(f"Order {order_id} not found")
            return False
            
        except Exception as e:
            logger.error(f"Failed to cancel order {order_id}: {e}")
            return False
    
    async def close_all_positions(self) -> Dict[str, OrderResult]:
        """
        Close all open positions (emergency shutdown).
        
        Returns:
            Dictionary of order results by symbol
        """
        if not self.ib_client.is_connected():
            return {}
        
        try:
            account_state = await self.ib_client.get_account_state()
            positions = account_state.get("positions", {})
            
            results = {}
            
            for symbol, pos_info in positions.items():
                size = pos_info.get("size", 0)
                if size == 0:
                    continue
                
                # Determine action (opposite of current position)
                action = "SELL" if size > 0 else "BUY"
                quantity = abs(size)
                
                result = await self.place_market_order(symbol, quantity, action)
                results[symbol] = result
            
            logger.info(f"Closed {len(results)} positions")
            return results
            
        except Exception as e:
            logger.error(f"Failed to close all positions: {e}")
            return {}
    
    def get_order_status(self, order_id: str) -> Optional[OrderStatus]:
        """
        Get order status.
        
        Args:
            order_id: Order ID
            
        Returns:
            OrderStatus or None if not found
        """
        if order_id in self.active_orders:
            return self.active_orders[order_id].get("status")
        return None

