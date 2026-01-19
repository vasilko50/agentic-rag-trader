"""
IB Client - Interactive Brokers API wrapper.
Handles connection, reconnection, market data, and account info.
"""

import asyncio
from datetime import datetime, timedelta
from typing import Dict, Any, Optional, List, Callable
from enum import Enum
import time
from loguru import logger

try:
    from ib_insync import IB, Stock, Contract, util
    IB_AVAILABLE = True
except ImportError:
    IB_AVAILABLE = False
    logger.warning("ib_insync not available - IB client will be mocked")


class ConnectionState(Enum):
    """IB connection state."""
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    RECONNECTING = "reconnecting"
    ERROR = "error"


class IBClient:
    """
    Interactive Brokers API client.
    Handles connection, reconnection, market data streaming, and account info.
    """
    
    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 7497,
        client_id: int = 1,
        paper_trading: bool = True
    ):
        """
        Initialize IB client.
        
        Args:
            host: TWS/IB Gateway host
            port: Port (7497 for paper, 7496 for live)
            client_id: Client ID
            paper_trading: Paper trading mode flag
        """
        if not IB_AVAILABLE:
            logger.warning("IB client running in mock mode (ib_insync not installed)")
            self.ib = None
        else:
            # Initialize IB with asyncio mode disabled to avoid event loop conflicts
            # ib_insync will use the existing asyncio event loop
            self.ib = IB()
            # Disable automatic event loop start to avoid conflicts
            # The event loop is already running in our asyncio context
            if hasattr(self.ib, 'client'):
                # Ensure we don't start a new event loop
                pass
        
        self.host = host
        self.port = port
        self.client_id = client_id
        self.paper_trading = paper_trading
        
        self.state = ConnectionState.DISCONNECTED
        self.reconnect_attempts = 0
        self.max_reconnect_attempts = 5
        self.last_heartbeat = None
        self.heartbeat_interval = 30  # seconds
        
        # Market data subscriptions
        self.subscribed_symbols: Dict[str, Contract] = {}
        self.market_data_callbacks: Dict[str, List[Callable]] = {}
        
        # Account state cache
        self.account_state_cache: Optional[Dict[str, Any]] = None
        self.account_state_cache_time = None
        self.account_state_cache_ttl = 5  # seconds
    
    async def connect(self) -> bool:
        """
        Connect to IB TWS/Gateway.
        
        Returns:
            True if connected successfully
        """
        if not IB_AVAILABLE:
            logger.warning("Mock mode: simulating IB connection")
            self.state = ConnectionState.CONNECTED
            self.last_heartbeat = datetime.utcnow()
            return True
        
        self.state = ConnectionState.CONNECTING
        
        try:
            await self.ib.connectAsync(
                host=self.host,
                port=self.port,
                clientId=self.client_id
            )
            
            self.state = ConnectionState.CONNECTED
            self.reconnect_attempts = 0
            self.last_heartbeat = datetime.utcnow()
            
            # Enable delayed market data (type 3) if real-time not available
            # This is needed for accounts without real-time API data subscription
            # Type 1 = Live, Type 2 = Frozen, Type 3 = Delayed, Type 4 = Delayed Frozen
            self.ib.reqMarketDataType(3)
            logger.info("Enabled delayed market data (type 3)")
            
            logger.info(f"Connected to IB {'Paper Trading' if self.paper_trading else 'Live Trading'}")
            
            # Start heartbeat monitoring
            asyncio.create_task(self._heartbeat_loop())
            
            return True
            
        except Exception as e:
            logger.error(f"Failed to connect to IB: {e}")
            self.state = ConnectionState.ERROR
            return False
    
    async def disconnect(self):
        """Disconnect from IB."""
        if self.ib and self.ib.isConnected():
            try:
                self.ib.disconnect()
                logger.info("Disconnected from IB")
            except Exception as e:
                logger.error(f"Error disconnecting from IB: {e}")
        
        self.state = ConnectionState.DISCONNECTED
        self.subscribed_symbols.clear()
        self.market_data_callbacks.clear()
    
    async def reconnect(self) -> bool:
        """
        Reconnect with exponential backoff.
        
        Returns:
            True if reconnected successfully
        """
        if self.reconnect_attempts >= self.max_reconnect_attempts:
            logger.error(f"Max reconnection attempts ({self.max_reconnect_attempts}) reached")
            self.state = ConnectionState.ERROR
            return False
        
        self.state = ConnectionState.RECONNECTING
        self.reconnect_attempts += 1
        
        # Exponential backoff: 2^N seconds
        delay = 2 ** self.reconnect_attempts
        logger.info(f"Reconnecting in {delay} seconds (attempt {self.reconnect_attempts}/{self.max_reconnect_attempts})")
        await asyncio.sleep(delay)
        
        # Disconnect first if needed
        if self.ib and self.ib.isConnected():
            try:
                self.ib.disconnect()
            except Exception:
                pass
        
        # Try to reconnect
        success = await self.connect()
        
        if success:
            # Reset reconnect attempts on successful connection
            self.reconnect_attempts = 0
            # Re-subscribe to market data
            for symbol, contract in self.subscribed_symbols.items():
                await self.subscribe_market_data(symbol, contract)
        else:
            # If reconnect failed, don't immediately try again
            # Let the main loop handle it
            self.state = ConnectionState.DISCONNECTED
        
        return success
    
    async def _heartbeat_loop(self):
        """Monitor connection health with heartbeat."""
        while self.state == ConnectionState.CONNECTED:
            try:
                await asyncio.sleep(self.heartbeat_interval)
                
                if not IB_AVAILABLE:
                    self.last_heartbeat = datetime.utcnow()
                    continue
                
                # Simple heartbeat - just check if connected
                # Don't call methods that might start event loops
                if not self.ib.isConnected():
                    logger.warning("IB connection lost, attempting reconnect")
                    # Don't call reconnect from heartbeat to avoid infinite loop
                    # Just update state and let the main loop handle reconnection
                    self.state = ConnectionState.DISCONNECTED
                    continue
                
                # Update heartbeat timestamp
                self.last_heartbeat = datetime.utcnow()
                    
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Error in heartbeat loop: {e}")
                await asyncio.sleep(5)
    
    def is_connected(self) -> bool:
        """Check if connected to IB."""
        if not IB_AVAILABLE:
            return self.state == ConnectionState.CONNECTED
        
        return self.state == ConnectionState.CONNECTED and self.ib.isConnected()
    
    async def get_account_state(self) -> Dict[str, Any]:
        """
        Get current account state.
        
        Returns:
            Account state dictionary with equity, cash, margin_used, daily_pnl, positions
        """
        # Check cache
        if (self.account_state_cache and 
            self.account_state_cache_time and
            (datetime.utcnow() - self.account_state_cache_time).total_seconds() < self.account_state_cache_ttl):
            return self.account_state_cache
        
        if not IB_AVAILABLE:
            # Mock data for testing
            return {
                "equity": 100000.0,
                "cash": 50000.0,
                "margin_used": 0.0,
                "daily_pnl": 0.0,
                "weekly_pnl": 0.0,
                "positions": {},
                "timestamp": datetime.utcnow()
            }
        
        if not self.is_connected():
            raise ConnectionError("Not connected to IB")
        
        try:
            # Get account values
            account_values = self.ib.accountValues()
            
            # Parse account values
            account_dict = {}
            for av in account_values:
                account_dict[av.tag] = av.value
            
            equity = float(account_dict.get("NetLiquidation", 0))
            cash = float(account_dict.get("CashBalance", 0))
            margin_used = float(account_dict.get("GrossPositionValue", 0)) - cash
            daily_pnl = float(account_dict.get("UnrealizedPnL", 0)) + float(account_dict.get("RealizedPnL", 0))
            
            # Get positions
            positions = {}
            ib_positions = self.ib.positions()
            for pos in ib_positions:
                symbol = pos.contract.symbol
                size = int(pos.position)
                avg_cost = float(pos.avgCost) if pos.avgCost else 0.0
                # Calculate market value: position size * average cost
                # Note: ib_insync Position object doesn't have marketValue attribute
                market_value = abs(size * avg_cost) if avg_cost else 0.0
                # Note: ib_insync Position object doesn't have unrealizedPNL attribute
                # We'll calculate it as 0 for now (could be improved by getting current market price)
                unrealized_pnl = 0.0
                
                positions[symbol] = {
                    "size": size,
                    "price": avg_cost,
                    "market_value": market_value,
                    "unrealized_pnl": unrealized_pnl
                }
            
            # Calculate weekly P&L (simplified - would need historical data)
            weekly_pnl = daily_pnl  # Placeholder
            
            state = {
                "equity": equity,
                "cash": cash,
                "margin_used": margin_used,
                "daily_pnl": daily_pnl,
                "weekly_pnl": weekly_pnl,
                "positions": positions,
                "timestamp": datetime.utcnow()
            }
            
            # Cache the result
            self.account_state_cache = state
            self.account_state_cache_time = datetime.utcnow()
            
            return state
            
        except Exception as e:
            logger.error(f"Failed to get account state: {e}")
            raise
    
    async def get_market_state(
        self,
        symbol: str,
        timeframe: str = "5min"
    ) -> Dict[str, Any]:
        """
        Get current market state for a symbol.
        
        Args:
            symbol: Trading symbol
            timeframe: Timeframe (e.g., "5min", "1min")
            
        Returns:
            Market state dictionary
        """
        if not IB_AVAILABLE:
            # Mock data
            return {
                "symbol": symbol,
                "price": 100.0,
                "bid": 99.95,
                "ask": 100.05,
                "volume": 1000000,
                "timestamp": datetime.utcnow()
            }
        
        if not self.is_connected():
            raise ConnectionError("Not connected to IB")
        
        try:
            contract = Stock(symbol, "SMART", "USD")
            
            # Request market data
            ticker = self.ib.reqMktData(contract, "", False, False)
            await asyncio.sleep(1.0)  # Wait longer for data (increased from 0.5 to 1.0)
            
            # Get last price (handle NaN values)
            import math
            price = ticker.last if ticker.last and not math.isnan(ticker.last) else (ticker.close if ticker.close and not math.isnan(ticker.close) else 0)
            bid = ticker.bid if ticker.bid and not math.isnan(ticker.bid) else 0
            ask = ticker.ask if ticker.ask and not math.isnan(ticker.ask) else 0
            volume = ticker.volume if ticker.volume and not math.isnan(ticker.volume) else 0
            
            # Log if we don't have valid price data
            if not price or price == 0:
                logger.warning(
                    f"Market state for {symbol}: No valid price data - "
                    f"last={ticker.last}, close={ticker.close}, bid={ticker.bid}, ask={ticker.ask}"
                )
            
            # Cancel market data
            self.ib.cancelMktData(contract)
            
            result = {
                "symbol": symbol,
                "price": float(price) if price else 0.0,
                "bid": float(bid) if bid else 0.0,
                "ask": float(ask) if ask else 0.0,
                "spread": float(ask - bid) if (ask and bid and ask > 0 and bid > 0) else 0.0,
                "volume": int(volume) if volume and not math.isnan(volume) else 0,
                "timestamp": datetime.utcnow()
            }
            
            logger.debug(f"Market state for {symbol}: price=${result['price']:.2f}, bid=${result['bid']:.2f}, ask=${result['ask']:.2f}")
            
            return result
            
        except Exception as e:
            logger.error(f"Failed to get market state for {symbol}: {e}")
            raise
    
    async def subscribe_market_data(
        self,
        symbol: str,
        callback: Optional[Callable] = None
    ):
        """
        Subscribe to real-time market data for a symbol.
        
        Args:
            symbol: Trading symbol
            callback: Callback function for market data updates
        """
        if not IB_AVAILABLE:
            logger.warning(f"Mock mode: subscribed to {symbol}")
            return
        
        if not self.is_connected():
            raise ConnectionError("Not connected to IB")
        
        try:
            contract = Stock(symbol, "SMART", "USD")
            self.subscribed_symbols[symbol] = contract
            
            if callback:
                if symbol not in self.market_data_callbacks:
                    self.market_data_callbacks[symbol] = []
                self.market_data_callbacks[symbol].append(callback)
            
            # Request market data
            ticker = self.ib.reqMktData(contract, "", False, False)
            
            # Set up update handler
            def on_update(ticker):
                data = {
                    "symbol": symbol,
                    "price": float(ticker.last) if ticker.last else None,
                    "bid": float(ticker.bid) if ticker.bid else None,
                    "ask": float(ticker.ask) if ticker.ask else None,
                    "volume": int(ticker.volume) if ticker.volume else None,
                    "timestamp": datetime.utcnow()
                }
                
                # Call callbacks
                if symbol in self.market_data_callbacks:
                    for cb in self.market_data_callbacks[symbol]:
                        try:
                            cb(data)
                        except Exception as e:
                            logger.error(f"Error in market data callback: {e}")
            
            ticker.updateEvent += on_update
            
            logger.info(f"Subscribed to market data for {symbol}")
            
        except Exception as e:
            logger.error(f"Failed to subscribe to market data for {symbol}: {e}")
            raise
    
    async def get_historical_data(
        self,
        symbol: str,
        duration: str = "1 D",
        bar_size: str = "5 mins"
    ) -> List[Dict[str, Any]]:
        """
        Get historical market data.
        
        Args:
            symbol: Trading symbol
            duration: Duration string (e.g., "1 D", "1 W", "1 M")
            bar_size: Bar size (e.g., "5 mins", "1 hour")
            
        Returns:
            List of bar dictionaries
        """
        if not IB_AVAILABLE:
            # Mock historical data
            return []
        
        if not self.is_connected():
            raise ConnectionError("Not connected to IB")
        
        try:
            contract = Stock(symbol, "SMART", "USD")
            
            # Use the async version of reqHistoricalData to properly integrate with asyncio
            # This avoids event loop conflicts
            try:
                bars = await asyncio.wait_for(
                    self.ib.reqHistoricalDataAsync(
                        contract,
                        endDateTime="",
                        durationStr=duration,
                        barSizeSetting=bar_size,
                        whatToShow="TRADES",
                        useRTH=True
                    ),
                    timeout=30.0
                )
            except asyncio.TimeoutError:
                logger.error(f"Timeout getting historical data for {symbol}")
                return []
            
            result = []
            for bar in bars:
                result.append({
                    "timestamp": bar.date,
                    "open": float(bar.open),
                    "high": float(bar.high),
                    "low": float(bar.low),
                    "close": float(bar.close),
                    "volume": int(bar.volume)
                })
            
            return result
            
        except RuntimeError as e:
            if "event loop" in str(e).lower():
                # Event loop conflict - return empty list, system can continue without historical data
                logger.warning(f"Event loop conflict for historical data ({symbol}), skipping: {e}")
                return []
            raise
        except Exception as e:
            logger.error(f"Failed to get historical data for {symbol}: {e}")
            # Return empty list instead of raising to allow system to continue
            return []

