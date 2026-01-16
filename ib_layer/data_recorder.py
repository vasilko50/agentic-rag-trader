"""
Data recorder - persists all trading data to database.
"""

from datetime import datetime
from typing import Dict, Any, Optional
from loguru import logger

from database.db_manager import DatabaseManager
from database.schema import Trade, MarketData, AccountSnapshot, RejectedSignal, AgentDecision


class DataRecorder:
    """Records all trading data to database."""
    
    def __init__(self, db_manager: DatabaseManager):
        """
        Initialize data recorder.
        
        Args:
            db_manager: DatabaseManager instance
        """
        self.db = db_manager
    
    def record_market_data(
        self,
        symbol: str,
        open_price: float,
        high: float,
        low: float,
        close: float,
        volume: int,
        vwap: Optional[float] = None,
        bid: Optional[float] = None,
        ask: Optional[float] = None,
        timestamp: Optional[datetime] = None
    ):
        """
        Record market data (OHLCV).
        
        Args:
            symbol: Trading symbol
            open_price: Open price
            high: High price
            low: Low price
            close: Close price
            volume: Volume
            vwap: Volume-weighted average price
            bid: Best bid price
            ask: Best ask price
            timestamp: Timestamp (defaults to now)
        """
        if timestamp is None:
            timestamp = datetime.utcnow()
        
        spread = ask - bid if (ask and bid) else None
        
        market_data = MarketData(
            timestamp=timestamp,
            symbol=symbol,
            open=open_price,
            high=high,
            low=low,
            close=close,
            volume=volume,
            vwap=vwap,
            bid=bid,
            ask=ask,
            spread=spread
        )
        
        try:
            with self.db.get_session() as session:
                session.add(market_data)
            logger.debug(f"Recorded market data for {symbol}")
        except Exception as e:
            logger.error(f"Failed to record market data: {e}")
    
    def record_trade(
        self,
        symbol: str,
        direction: str,
        entry_price: float,
        size: int,
        strategy_name: Optional[str] = None,
        signal_confidence: Optional[float] = None,
        agent_status: Optional[str] = None,
        agent_reasoning: Optional[str] = None,
        agent_confidence: Optional[float] = None,
        risk_reward_ratio: Optional[float] = None,
        entry_order_id: Optional[str] = None,
        timestamp: Optional[datetime] = None
    ) -> int:
        """
        Record a new trade (entry).
        
        Args:
            symbol: Trading symbol
            direction: "LONG" or "SHORT"
            entry_price: Entry price
            size: Position size
            strategy_name: Strategy name
            signal_confidence: Signal confidence (0-1)
            agent_status: Agent decision status
            agent_reasoning: Agent reasoning
            agent_confidence: Agent confidence
            risk_reward_ratio: Risk-reward ratio
            entry_order_id: IB order ID
            timestamp: Timestamp (defaults to now)
            
        Returns:
            Trade ID
        """
        if timestamp is None:
            timestamp = datetime.utcnow()
        
        trade = Trade(
            timestamp=timestamp,
            symbol=symbol,
            direction=direction,
            entry_price=entry_price,
            size=size,
            strategy_name=strategy_name,
            signal_confidence=signal_confidence,
            agent_status=agent_status,
            agent_reasoning=agent_reasoning,
            agent_confidence=agent_confidence,
            risk_reward_ratio=risk_reward_ratio,
            entry_order_id=entry_order_id
        )
        
        try:
            with self.db.get_session() as session:
                session.add(trade)
                session.flush()
                trade_id = trade.id
            logger.info(f"Recorded trade entry: {symbol} {direction} {size} @ {entry_price}")
            return trade_id
        except Exception as e:
            logger.error(f"Failed to record trade: {e}")
            return -1
    
    def update_trade_exit(
        self,
        trade_id: int,
        exit_price: float,
        pnl: float,
        exit_reason: str,
        exit_order_id: Optional[str] = None,
        slippage: Optional[float] = None,
        commission: Optional[float] = None,
        max_favorable_excursion: Optional[float] = None,
        max_adverse_excursion: Optional[float] = None,
        exit_timestamp: Optional[datetime] = None
    ):
        """
        Update trade with exit information.
        
        Args:
            trade_id: Trade ID
            exit_price: Exit price
            pnl: Trade P&L
            exit_reason: Exit reason (STOP_LOSS, TAKE_PROFIT, MANUAL, TIME_BASED)
            exit_order_id: IB order ID for exit
            slippage: Slippage amount
            commission: Commission paid
            max_favorable_excursion: Best price reached
            max_adverse_excursion: Worst price reached
            exit_timestamp: Exit timestamp
        """
        try:
            with self.db.get_session() as session:
                trade = session.query(Trade).filter(Trade.id == trade_id).first()
                if trade:
                    trade.exit_price = exit_price
                    trade.pnl = pnl
                    trade.exit_reason = exit_reason
                    trade.exit_order_id = exit_order_id
                    trade.slippage = slippage
                    trade.commission = commission
                    trade.max_favorable_excursion = max_favorable_excursion
                    trade.max_adverse_excursion = max_adverse_excursion
                    
                    if exit_timestamp and trade.timestamp:
                        duration = (exit_timestamp - trade.timestamp).total_seconds()
                        trade.hold_duration_seconds = int(duration)
                    
                    logger.info(f"Updated trade {trade_id} exit: {exit_reason} @ {exit_price}, P&L: ${pnl:.2f}")
                else:
                    logger.warning(f"Trade {trade_id} not found for exit update")
        except Exception as e:
            logger.error(f"Failed to update trade exit: {e}")
    
    def record_account_snapshot(
        self,
        equity: float,
        cash: float,
        margin_used: float,
        daily_pnl: float,
        open_positions: int,
        timestamp: Optional[datetime] = None
    ):
        """
        Record account snapshot.
        
        Args:
            equity: Account equity
            cash: Available cash
            margin_used: Margin used
            daily_pnl: Daily P&L
            open_positions: Number of open positions
            timestamp: Timestamp (defaults to now)
        """
        if timestamp is None:
            timestamp = datetime.utcnow()
        
        snapshot = AccountSnapshot(
            timestamp=timestamp,
            equity=equity,
            cash=cash,
            margin_used=margin_used,
            daily_pnl=daily_pnl,
            open_positions=open_positions
        )
        
        try:
            with self.db.get_session() as session:
                session.add(snapshot)
            logger.debug(f"Recorded account snapshot: equity=${equity:.2f}, daily_pnl=${daily_pnl:.2f}")
        except Exception as e:
            logger.error(f"Failed to record account snapshot: {e}")
    
    def record_rejected_signal(
        self,
        symbol: str,
        direction: str,
        entry_price: float,
        stop_loss: float,
        take_profit: float,
        size: int,
        rejection_reason: str,
        rejection_details: Optional[str] = None,
        strategy_name: Optional[str] = None,
        signal_confidence: Optional[float] = None,
        hypothetical_pnl: Optional[float] = None,
        timestamp: Optional[datetime] = None
    ):
        """
        Record a rejected signal.
        
        Args:
            symbol: Trading symbol
            direction: "LONG" or "SHORT"
            entry_price: Entry price
            stop_loss: Stop loss price
            take_profit: Take profit price
            size: Position size
            rejection_reason: Reason for rejection
            rejection_details: Detailed explanation
            strategy_name: Strategy name
            signal_confidence: Signal confidence
            hypothetical_pnl: What would have happened if executed
            timestamp: Timestamp (defaults to now)
        """
        if timestamp is None:
            timestamp = datetime.utcnow()
        
        rejected = RejectedSignal(
            timestamp=timestamp,
            symbol=symbol,
            direction=direction,
            entry_price=entry_price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            size=size,
            rejection_reason=rejection_reason,
            rejection_details=rejection_details,
            strategy_name=strategy_name,
            signal_confidence=signal_confidence,
            hypothetical_pnl=hypothetical_pnl
        )
        
        try:
            with self.db.get_session() as session:
                session.add(rejected)
            logger.debug(f"Recorded rejected signal: {symbol} {direction} - {rejection_reason}")
        except Exception as e:
            logger.error(f"Failed to record rejected signal: {e}")
    
    def record_agent_decision(
        self,
        signal_id: str,
        status: str,
        reasoning: Optional[str] = None,
        context_summary: Optional[str] = None,
        llm_model: Optional[str] = None,
        tokens_used: Optional[int] = None,
        latency_ms: Optional[int] = None,
        timestamp: Optional[datetime] = None
    ):
        """
        Record an agent decision.
        
        Args:
            signal_id: Signal ID
            status: Decision status (APPROVE, REJECT, DOWNGRADE)
            reasoning: Agent reasoning
            context_summary: Summary of context used
            llm_model: LLM model used
            tokens_used: Number of tokens used
            latency_ms: Latency in milliseconds
            timestamp: Timestamp (defaults to now)
        """
        if timestamp is None:
            timestamp = datetime.utcnow()
        
        decision = AgentDecision(
            timestamp=timestamp,
            signal_id=signal_id,
            status=status,
            reasoning=reasoning,
            context_summary=context_summary,
            llm_model=llm_model,
            tokens_used=tokens_used,
            latency_ms=latency_ms
        )
        
        try:
            with self.db.get_session() as session:
                session.add(decision)
            logger.debug(f"Recorded agent decision: {signal_id} - {status}")
        except Exception as e:
            logger.error(f"Failed to record agent decision: {e}")

