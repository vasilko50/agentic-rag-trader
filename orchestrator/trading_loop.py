"""
Trading Loop - Main event loop that coordinates all layers.
"""

import asyncio
import signal
import time
from datetime import datetime, timezone, timedelta
from typing import Optional, Dict, Any
from loguru import logger

from ib_layer.ib_client import IBClient
from ib_layer.order_manager import OrderManager
from ib_layer.position_manager import PositionManager
from ib_layer.data_recorder import DataRecorder
from risk_engine.risk_checker import RiskChecker
from risk_engine.risk_limits import RiskLimits
from risk_engine.circuit_breaker import CircuitBreaker
from strategy.base_strategy import BaseStrategy
from strategy.signal import Signal
from agentic_rag.context_builder import ContextBuilder
from agentic_rag.agent import TradingAgent
from database.db_manager import DatabaseManager


class TradingLoop:
    """
    Main trading loop that coordinates all system layers.
    """
    
    def __init__(
        self,
        ib_client: IBClient,
        order_manager: OrderManager,
        position_manager: PositionManager,
        data_recorder: DataRecorder,
        risk_checker: RiskChecker,
        circuit_breaker: CircuitBreaker,
        strategy: BaseStrategy,
        context_builder: ContextBuilder,
        agent: TradingAgent,
        config: Any
    ):
        """
        Initialize trading loop.
        
        Args:
            ib_client: IB client instance
            order_manager: Order manager instance
            position_manager: Position manager instance
            data_recorder: Data recorder instance
            risk_checker: Risk checker instance
            circuit_breaker: Circuit breaker instance
            strategy: Trading strategy instance
            context_builder: Context builder instance
            agent: Trading agent instance
            config: Configuration object
        """
        self.ib_client = ib_client
        self.order_manager = order_manager
        self.position_manager = position_manager
        self.data_recorder = data_recorder
        self.risk_checker = risk_checker
        self.circuit_breaker = circuit_breaker
        self.strategy = strategy
        self.context_builder = context_builder
        self.agent = agent
        self.config = config
        
        self.shutdown_flag = False
        self.loop_running = False
        
        # Cooldown tracking for symbols (after failed orders)
        self._symbol_cooldowns: Dict[str, datetime] = {}
        self._cooldown_seconds = 60  # Wait 60 seconds after failed order
        
        # Blacklist for symbols that cannot be traded (e.g., no KID, no trading permission)
        self._blacklisted_symbols: set = set()
        
        # Setup signal handlers
        signal.signal(signal.SIGINT, self._signal_handler)
        signal.signal(signal.SIGTERM, self._signal_handler)
    
    def _signal_handler(self, signum, frame):
        """Handle shutdown signals."""
        logger.info(f"Received signal {signum}, initiating graceful shutdown...")
        self.shutdown_flag = True
    
    async def start(self):
        """Start the trading loop."""
        logger.info("Starting trading loop...")
        
        # Connect to IB
        if not await self.ib_client.connect():
            logger.error("Failed to connect to IB, cannot start trading loop")
            return False
        
        self.loop_running = True
        
        try:
            await self._trading_loop()
        except Exception as e:
            logger.critical(f"Trading loop crashed: {e}", exc_info=True)
        finally:
            await self._graceful_shutdown()
        
        return True
    
    async def _trading_loop(self):
        """Main trading loop."""
        logger.info("Trading loop started")
        
        while not self.shutdown_flag:
            try:
                # 1. Get account state (with timeout)
                try:
                    account_state = await asyncio.wait_for(
                        self.ib_client.get_account_state(),
                        timeout=30.0  # Increased timeout for RouteLLM
                    )
                except asyncio.TimeoutError:
                    logger.error("Timeout getting account state")
                    await asyncio.sleep(5)
                    continue
                except Exception as e:
                    logger.error(f"Error getting account state: {e}")
                    await asyncio.sleep(5)
                    continue
                
                # 2. Update positions
                await self.position_manager.update_positions()
                
                # Merge position manager positions into account_state
                # This ensures the strategy sees the latest positions (including just-added ones)
                if "positions" not in account_state:
                    account_state["positions"] = {}
                
                position_manager_positions = self.position_manager.get_positions()
                if position_manager_positions:
                    # Convert Position objects to dict format expected by account_state
                    for symbol, position in position_manager_positions.items():
                        account_state["positions"][symbol] = {
                            "size": position.size,
                            "price": position.current_price,
                            "market_value": abs(position.size * position.current_price),
                            "unrealized_pnl": position.unrealized_pnl
                        }
                
                # 3. Hard risk checks
                if self.risk_checker.check_daily_loss_limit(
                    account_state.get("equity", 0),
                    account_state.get("daily_pnl", 0)
                ).is_valid is False:
                    logger.warning("Daily loss limit hit, stopping trading")
                    await self._close_all_positions()
                    break
                
                if self.circuit_breaker.should_halt(account_state):
                    logger.critical("Circuit breaker triggered!")
                    await self._emergency_shutdown()
                    break
                
                # 4. Record account snapshot
                self.data_recorder.record_account_snapshot(
                    equity=account_state.get("equity", 0),
                    cash=account_state.get("cash", 0),
                    margin_used=account_state.get("margin_used", 0),
                    daily_pnl=account_state.get("daily_pnl", 0),
                    open_positions=len([
                        p for p in account_state.get("positions", {}).values()
                        if p.get("size", 0) != 0
                    ])
                )
                
                # 5. Generate signal from strategy
                signal = None
                for symbol in self.strategy.symbols:
                    try:
                        # Check if symbol is on cooldown (after failed order)
                        # Check if symbol is blacklisted (no trading permission, KID issues, etc.)
                        if symbol in self._blacklisted_symbols:
                            continue  # Skip blacklisted symbols silently
                        
                        if symbol in self._symbol_cooldowns:
                            cooldown_until = self._symbol_cooldowns[symbol]
                            if datetime.now(timezone.utc) < cooldown_until:
                                remaining = (cooldown_until - datetime.now(timezone.utc)).seconds
                                logger.debug(f"{symbol} on cooldown for {remaining}s after failed order")
                                continue
                            else:
                                # Cooldown expired, remove it
                                del self._symbol_cooldowns[symbol]
                        
                        # Check if we already have a position in this symbol
                        existing_position = self.position_manager.get_position(symbol)
                        if existing_position and existing_position.size != 0:
                            logger.debug(f"Already have position in {symbol}, skipping signal generation")
                            continue
                        
                        # Check if there's a pending order for this symbol
                        pending_orders = [
                            o for o in self.order_manager.active_orders.values()
                            if o.get("symbol") == symbol and o.get("status") not in ["FILLED", "CANCELLED", "REJECTED"]
                        ]
                        if pending_orders:
                            logger.debug(f"Pending order exists for {symbol}, skipping signal generation")
                            continue
                        
                        # Get historical data for symbol
                        historical_data = await self._get_historical_data(symbol)
                        
                        if not historical_data:
                            logger.warning(f"No historical data for {symbol}, skipping signal generation")
                            continue
                        
                        if len(historical_data) < 20:  # Need at least 20 bars for indicators
                            logger.warning(f"Insufficient historical data for {symbol} ({len(historical_data)} bars), need at least 20")
                            continue
                        
                        logger.info(f"Got {len(historical_data)} bars of historical data for {symbol}")
                        
                        # Get current market state for symbol
                        symbol_market_state = await self.ib_client.get_market_state(symbol)
                        
                        # If market state doesn't have valid price (paper trading without subscription),
                        # use the last close price from historical data as fallback
                        if not symbol_market_state or symbol_market_state.get("price", 0) == 0:
                            if historical_data and len(historical_data) > 0:
                                # Use last bar's close price as current price
                                last_bar = historical_data[-1]
                                fallback_price = last_bar.get("close", 0)
                                if fallback_price > 0:
                                    logger.info(f"No valid market state for {symbol}, using historical close price: ${fallback_price:.2f}")
                                    # Create a market state dict with the historical price
                                    symbol_market_state = {
                                        "symbol": symbol,
                                        "price": fallback_price,
                                        "bid": fallback_price * 0.9999,  # Approximate
                                        "ask": fallback_price * 1.0001,  # Approximate
                                        "volume": last_bar.get("volume", 0),
                                        "timestamp": datetime.now(timezone.utc)
                                    }
                                else:
                                    logger.warning(f"No valid market state or historical price for {symbol}, skipping")
                                    continue
                            else:
                                logger.warning(f"No valid market state or historical data for {symbol}, skipping")
                                continue
                        
                        price = symbol_market_state.get('price', 0)
                        logger.info(f"Market state for {symbol}: price=${price:.2f}")
                        
                        # Generate signal
                        try:
                            signal = self.strategy.generate_signal(
                                symbol=symbol,
                                market_data=symbol_market_state,
                                account_state=account_state,
                                historical_data=historical_data
                            )
                        except Exception as e:
                            logger.error(f"Error in strategy.generate_signal for {symbol}: {e}", exc_info=True)
                            signal = None
                        
                        if signal:
                            logger.info(f"Signal generated for {symbol}: {signal.direction} @ ${signal.entry_price:.2f}")
                            break  # Found a signal
                        else:
                            # Log periodically why no signal (every 30 seconds per symbol)
                            import time
                            log_key = f'_last_no_signal_log_{symbol}'
                            if not hasattr(self, log_key) or time.time() - getattr(self, log_key, 0) > 30:
                                logger.info(f"No signal generated for {symbol} (conditions not met)")
                                setattr(self, log_key, time.time())
                    except Exception as e:
                        logger.error(f"Error generating signal for {symbol}: {e}", exc_info=True)
                        continue
                
                if signal is None:
                    # Log periodically that we're waiting for signals (every 30 seconds)
                    import time
                    if not hasattr(self, '_last_signal_wait_log') or time.time() - self._last_signal_wait_log > 30:
                        logger.debug("No signals generated, waiting for trading opportunities...")
                        self._last_signal_wait_log = time.time()
                    await asyncio.sleep(5)  # Wait longer if no signal (reduce CPU usage)
                    continue
                
                logger.info(f"Signal generated: {signal.symbol} {signal.direction} @ {signal.entry_price}")
                
                # 6. Pre-validate with hard rules
                risk_check_result = self.risk_checker.validate_signal(
                    signal.to_dict(),
                    account_state
                )
                
                if not risk_check_result.is_valid:
                    logger.info(f"Signal rejected by risk engine: {risk_check_result.reason}")
                    self.data_recorder.record_rejected_signal(
                        symbol=signal.symbol,
                        direction=signal.direction,
                        entry_price=signal.entry_price,
                        stop_loss=signal.stop_loss,
                        take_profit=signal.take_profit,
                        size=signal.size,
                        rejection_reason="RISK_LIMIT",
                        rejection_details=risk_check_result.reason,
                        strategy_name=signal.strategy_name,
                        signal_confidence=signal.confidence
                    )
                    continue
                
                # 7. Agentic RAG decision (with timeout and fallback)
                context = None
                try:
                    context = self.context_builder.build_context(
                        signal, symbol_market_state, account_state
                    )
                    agent_decision = await asyncio.wait_for(
                        self.agent.decide(signal, context, symbol_market_state),
                        timeout=30.0  # Increased timeout for RouteLLM
                    )
                except asyncio.TimeoutError:
                    logger.warning("LLM timeout (30s), using fallback rule engine")
                    if context is None:
                        context = self.context_builder.build_context(
                            signal, symbol_market_state, account_state
                        )
                    agent_decision = self.agent.fallback_engine.decide(
                        signal, context, symbol_market_state
                    )
                except Exception as e:
                    logger.error(f"Agent error: {e}, using fallback")
                    if context is None:
                        context = self.context_builder.build_context(
                            signal, symbol_market_state, account_state
                        )
                    agent_decision = self.agent.fallback_engine.decide(
                        signal, context, symbol_market_state
                    )
                
                # Record agent decision
                self.data_recorder.record_agent_decision(
                    signal_id=f"{signal.symbol}_{signal.timestamp.isoformat()}",
                    status=agent_decision.status,
                    reasoning=agent_decision.reasoning,
                    context_summary=self.context_builder.summarize_context(context),
                    llm_model=agent_decision.llm_model,
                    tokens_used=agent_decision.tokens_used,
                    latency_ms=agent_decision.latency_ms
                )
                
                logger.info(f"Agent decision: {agent_decision.status} (confidence: {agent_decision.confidence:.2f})")
                
                if agent_decision.status == "REJECT":
                    logger.info(f"Signal rejected by agent: {agent_decision.reasoning}")
                    self.data_recorder.record_rejected_signal(
                        symbol=signal.symbol,
                        direction=signal.direction,
                        entry_price=signal.entry_price,
                        stop_loss=signal.stop_loss,
                        take_profit=signal.take_profit,
                        size=signal.size,
                        rejection_reason="AGENT_REJECT",
                        rejection_details=agent_decision.reasoning,
                        strategy_name=signal.strategy_name,
                        signal_confidence=signal.confidence
                    )
                    continue
                
                # 8. Adjust signal based on agent decision
                adjusted_signal = self._apply_agent_decision(signal, agent_decision)
                
                # 9. Final risk check (paranoid double-check)
                final_risk_check = self.risk_checker.validate_signal(
                    adjusted_signal.to_dict(),
                    account_state
                )
                
                if not final_risk_check.is_valid:
                    logger.warning(f"Adjusted signal failed final risk check: {final_risk_check.reason}")
                    continue
                
                # 10. Execute order (with retry logic)
                try:
                    order_result = await self.order_manager.place_bracket_order(
                        symbol=adjusted_signal.symbol,
                        quantity=adjusted_signal.size,
                        entry_price=adjusted_signal.entry_price,
                        stop_loss=adjusted_signal.stop_loss,
                        take_profit=adjusted_signal.take_profit,
                        action="BUY" if adjusted_signal.direction == "LONG" else "SELL"
                    )
                    
                    if order_result.success:
                        # Record trade
                        trade_id = self.data_recorder.record_trade(
                            symbol=adjusted_signal.symbol,
                            direction=adjusted_signal.direction,
                            entry_price=adjusted_signal.entry_price,
                            size=adjusted_signal.size,
                            strategy_name=adjusted_signal.strategy_name,
                            signal_confidence=adjusted_signal.confidence,
                            agent_status=agent_decision.status,
                            agent_reasoning=agent_decision.reasoning,
                            agent_confidence=agent_decision.confidence,
                            risk_reward_ratio=adjusted_signal.risk_reward_ratio,
                            entry_order_id=order_result.order_id
                        )
                        
                        # Add to position manager
                        await self.position_manager.add_position(
                            symbol=adjusted_signal.symbol,
                            size=adjusted_signal.size if adjusted_signal.direction == "LONG" else -adjusted_signal.size,
                            entry_price=adjusted_signal.entry_price,
                            stop_loss=adjusted_signal.stop_loss,
                            take_profit=adjusted_signal.take_profit,
                            trade_id=trade_id
                        )
                        
                        logger.info(
                            f"Trade executed: {adjusted_signal.symbol} {adjusted_signal.direction} "
                            f"{adjusted_signal.size} @ {adjusted_signal.entry_price} "
                            f"(Order ID: {order_result.order_id})"
                        )
                    else:
                        logger.error(f"Order placement failed: {order_result.error}")
                        
                        # Check if error is due to trading permission (KID, no permission, etc.)
                        error_msg = order_result.error or ""
                        if any(keyword in error_msg for keyword in ["No Trading Permission", "KID", "Ineligible", "does not have a KID"]):
                            # Permanently blacklist this symbol
                            self._blacklisted_symbols.add(adjusted_signal.symbol)
                            logger.warning(
                                f"Symbol {adjusted_signal.symbol} blacklisted due to trading permission issue: {error_msg[:100]}"
                            )
                            # Record as rejected signal
                            self.data_recorder.record_rejected_signal(
                                symbol=adjusted_signal.symbol,
                                direction=adjusted_signal.direction,
                                entry_price=adjusted_signal.entry_price,
                                stop_loss=adjusted_signal.stop_loss,
                                take_profit=adjusted_signal.take_profit,
                                size=adjusted_signal.size,
                                rejection_reason="NO_TRADING_PERMISSION",
                                rejection_details=error_msg,
                                strategy_name=adjusted_signal.strategy_name,
                                signal_confidence=adjusted_signal.confidence
                            )
                        else:
                            # Record circuit breaker rejection for other errors
                            self.circuit_breaker.record_order_rejection()
                            # Set cooldown for this symbol
                            self._symbol_cooldowns[adjusted_signal.symbol] = datetime.now(timezone.utc) + timedelta(seconds=self._cooldown_seconds)
                            logger.warning(f"{adjusted_signal.symbol} on cooldown for {self._cooldown_seconds}s after failed order")
                        
                except Exception as e:
                    logger.error(f"Order execution error: {e}")
                    # Don't continue loop, retry might be needed
                
                await asyncio.sleep(1)  # Rate limiting
                
            except KeyboardInterrupt:
                logger.info("Shutdown requested by user")
                self.shutdown_flag = True
                break
            except Exception as e:
                logger.critical(f"Unexpected error in trading loop: {e}", exc_info=True)
                await asyncio.sleep(10)  # Wait before retrying
        
        logger.info("Trading loop ended")
    
    async def _get_market_state(self) -> Dict[str, Any]:
        """Get market state for all symbols."""
        market_states = {}
        
        for symbol in self.strategy.symbols:
            try:
                state = await self.ib_client.get_market_state(symbol)
                market_states[symbol] = state
            except Exception as e:
                logger.error(f"Failed to get market state for {symbol}: {e}")
        
        return market_states
    
    async def _get_historical_data(self, symbol: str, bars: int = 50) -> list:
        """
        Get historical data for symbol.
        
        Args:
            symbol: Trading symbol
            bars: Number of bars to retrieve
            
        Returns:
            List of price bars
        """
        try:
            # Calculate duration based on timeframe
            timeframe = self.config.strategy.timeframe if hasattr(self.config, 'strategy') else "5min"
            
            # Map timeframe to duration and bar size
            duration_map = {
                "1min": "1 D",
                "5min": "5 D",
                "15min": "15 D",
                "1hour": "1 M"
            }
            bar_size_map = {
                "1min": "1 min",
                "5min": "5 mins",
                "15min": "15 mins",
                "1hour": "1 hour"
            }
            duration = duration_map.get(timeframe, "5 D")
            bar_size = bar_size_map.get(timeframe, "5 mins")
            
            historical_data = await self.ib_client.get_historical_data(
                symbol=symbol,
                duration=duration,
                bar_size=bar_size
            )
            
            if historical_data:
                logger.info(f"Retrieved {len(historical_data)} bars of historical data for {symbol}")
            else:
                logger.warning(f"No historical data returned for {symbol}")
            
            return historical_data[-bars:] if len(historical_data) > bars else historical_data
            
        except Exception as e:
            logger.error(f"Failed to get historical data for {symbol}: {e}")
            return []
    
    def _apply_agent_decision(
        self,
        signal: Any,
        agent_decision: Any
    ) -> Any:
        """
        Apply agent decision to signal (adjust size if DOWNGRADE).
        
        Args:
            signal: Original signal
            agent_decision: Agent decision
            
        Returns:
            Adjusted signal
        """
        if agent_decision.status == "DOWNGRADE":
            # Reduce size
            adjusted_size = int(signal.size * agent_decision.size_multiplier)
            adjusted_size = max(1, adjusted_size)  # At least 1 share
            
            # Create new signal with adjusted size
            from strategy.signal import Signal
            adjusted_signal = Signal(
                symbol=signal.symbol,
                direction=signal.direction,
                entry_price=signal.entry_price,
                stop_loss=signal.stop_loss,
                take_profit=signal.take_profit,
                size=adjusted_size,
                confidence=signal.confidence * agent_decision.size_multiplier,
                reason=f"{signal.reason} (Agent downgrade: {agent_decision.reasoning})",
                timestamp=signal.timestamp,
                strategy_name=signal.strategy_name,
                risk_reward_ratio=signal.risk_reward_ratio,
                max_loss_dollars=0,  # Will be recalculated
                entry_conditions=signal.entry_conditions,
                urgency=signal.urgency
            )
            
            logger.info(f"Agent downgrade: Reduced size from {signal.size} to {adjusted_size}")
            return adjusted_signal
        
        return signal  # No adjustment needed
    
    async def _close_all_positions(self):
        """Close all open positions."""
        logger.info("Closing all positions...")
        try:
            results = await self.order_manager.close_all_positions()
            logger.info(f"Closed {len(results)} positions")
        except Exception as e:
            logger.error(f"Error closing positions: {e}")
    
    async def _emergency_shutdown(self):
        """Emergency shutdown procedure."""
        logger.critical("EMERGENCY SHUTDOWN INITIATED")
        
        # Close all positions
        await self._close_all_positions()
        
        # Disconnect from IB
        await self.ib_client.disconnect()
        
        logger.critical("Emergency shutdown complete")
    
    async def _graceful_shutdown(self):
        """Graceful shutdown procedure."""
        logger.info("Initiating graceful shutdown...")
        
        self.shutdown_flag = True
        self.loop_running = False
        
        # Close all positions
        await self._close_all_positions()
        
        # Disconnect from IB
        await self.ib_client.disconnect()
        
        # Save state if needed
        logger.info("Graceful shutdown complete")
    
    def stop(self):
        """Stop the trading loop (called externally)."""
        logger.info("Stop requested")
        self.shutdown_flag = True

