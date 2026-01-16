"""
Database schema definitions for the trading system.
Creates all tables with proper indexes.
"""

from sqlalchemy import (
    create_engine, Column, Integer, String, Float, DateTime, Text, Index
)
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.sql import func
from datetime import datetime

Base = declarative_base()


class Trade(Base):
    """Trades table - stores all executed trades."""
    __tablename__ = "trades"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    timestamp = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    symbol = Column(String(20), nullable=False, index=True)
    direction = Column(String(10), nullable=False)  # LONG or SHORT
    entry_price = Column(Float, nullable=False)
    exit_price = Column(Float)
    size = Column(Integer, nullable=False)
    pnl = Column(Float)
    strategy_name = Column(String(50))
    signal_confidence = Column(Float)
    agent_status = Column(String(20))  # APPROVE, REJECT, DOWNGRADE
    agent_reasoning = Column(Text)
    agent_confidence = Column(Float)
    risk_reward_ratio = Column(Float)
    hold_duration_seconds = Column(Integer)
    slippage = Column(Float)  # Difference between expected and actual fill price
    commission = Column(Float)  # Trading fees
    entry_order_id = Column(String(50))
    exit_order_id = Column(String(50))
    exit_reason = Column(String(20))  # STOP_LOSS, TAKE_PROFIT, MANUAL, TIME_BASED
    max_favorable_excursion = Column(Float)  # Best price reached during trade
    max_adverse_excursion = Column(Float)  # Worst price reached during trade
    
    __table_args__ = (
        Index("idx_trades_symbol_time", "symbol", "timestamp"),
        Index("idx_trades_strategy", "strategy_name"),
    )


class MarketData(Base):
    """Market data table - stores OHLCV data."""
    __tablename__ = "market_data"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    timestamp = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    symbol = Column(String(20), nullable=False, index=True)
    open = Column(Float, nullable=False)
    high = Column(Float, nullable=False)
    low = Column(Float, nullable=False)
    close = Column(Float, nullable=False)
    volume = Column(Integer, nullable=False)
    vwap = Column(Float)  # Volume-weighted average price
    bid = Column(Float)  # Best bid price
    ask = Column(Float)  # Best ask price
    spread = Column(Float)  # ask - bid
    
    __table_args__ = (
        Index("idx_market_data_symbol_time", "symbol", "timestamp"),
    )


class AccountSnapshot(Base):
    """Account snapshots table - periodic account state records."""
    __tablename__ = "account_snapshots"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    timestamp = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    equity = Column(Float, nullable=False)
    cash = Column(Float, nullable=False)
    margin_used = Column(Float, nullable=False)
    daily_pnl = Column(Float, nullable=False)
    open_positions = Column(Integer, nullable=False)


class AgentDecision(Base):
    """Agent decisions table - stores LLM decision records."""
    __tablename__ = "agent_decisions"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    timestamp = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    signal_id = Column(String(50), index=True)
    status = Column(String(20), nullable=False)  # APPROVE, REJECT, DOWNGRADE
    reasoning = Column(Text)
    context_summary = Column(Text)
    llm_model = Column(String(50))
    tokens_used = Column(Integer)
    latency_ms = Column(Integer)


class RejectedSignal(Base):
    """Rejected signals table - stores signals that were rejected."""
    __tablename__ = "rejected_signals"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    timestamp = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    symbol = Column(String(20), nullable=False, index=True)
    direction = Column(String(10), nullable=False)
    entry_price = Column(Float, nullable=False)
    stop_loss = Column(Float, nullable=False)
    take_profit = Column(Float, nullable=False)
    size = Column(Integer, nullable=False)
    rejection_reason = Column(String(50), nullable=False)  # RISK_LIMIT, AGENT_REJECT, etc.
    rejection_details = Column(Text)
    strategy_name = Column(String(50))
    signal_confidence = Column(Float)
    hypothetical_pnl = Column(Float)  # What would have happened if executed


def create_tables(engine):
    """
    Create all database tables.
    
    Args:
        engine: SQLAlchemy engine
    """
    Base.metadata.create_all(engine)


def drop_tables(engine):
    """
    Drop all database tables (use with caution!).
    
    Args:
        engine: SQLAlchemy engine
    """
    Base.metadata.drop_all(engine)

