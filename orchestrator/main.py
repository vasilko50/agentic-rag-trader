"""
Main entry point for the trading system.
"""

import asyncio
import sys
from pathlib import Path
from loguru import logger

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from orchestrator.config import Config
from orchestrator.logger import setup_logging
from database.db_manager import DatabaseManager
from ib_layer.ib_client import IBClient
from ib_layer.order_manager import OrderManager
from ib_layer.position_manager import PositionManager
from ib_layer.data_recorder import DataRecorder
from risk_engine.risk_limits import RiskLimits
from risk_engine.risk_checker import RiskChecker
from risk_engine.circuit_breaker import CircuitBreaker
from strategy.mean_reversion_strategy import MeanReversionStrategy
from agentic_rag.rag_store import RAGStore
from agentic_rag.context_builder import ContextBuilder
from agentic_rag.agent import TradingAgent
from orchestrator.trading_loop import TradingLoop


def initialize_system(config: Config):
    """
    Initialize all system components.
    
    Args:
        config: Configuration object
        
    Returns:
        Dictionary of initialized components
    """
    logger.info("Initializing trading system components...")
    
    # Database
    logger.info("Initializing database...")
    db_manager = DatabaseManager(
        db_path=config.database.path,
        db_type=config.database.type
    )
    
    if not db_manager.health_check():
        raise RuntimeError("Database health check failed")
    
    # Data recorder
    data_recorder = DataRecorder(db_manager)
    
    # IB Client
    logger.info("Initializing IB client...")
    ib_client = IBClient(
        host=config.ib.host,
        port=config.get_ib_port(),
        client_id=config.ib.client_id,
        paper_trading=config.is_paper_trading()
    )
    
    # Order manager
    order_manager = OrderManager(ib_client)
    
    # Position manager
    position_manager = PositionManager(ib_client, data_recorder)
    
    # Risk engine
    logger.info("Initializing risk engine...")
    risk_limits = RiskLimits.from_config(config.risk)
    risk_checker = RiskChecker(risk_limits)
    circuit_breaker = CircuitBreaker()
    
    # Strategy
    logger.info("Initializing strategy...")
    # Use config values if provided, otherwise use defaults
    strategy = MeanReversionStrategy(
        symbols=config.strategy.symbols,
        rsi_period=config.strategy.rsi_period if config.strategy.rsi_period else 14,
        rsi_oversold=config.strategy.rsi_oversold if config.strategy.rsi_oversold is not None else 30.0,
        rsi_overbought=config.strategy.rsi_overbought if config.strategy.rsi_overbought is not None else 70.0,
        bb_period=config.strategy.bb_period if config.strategy.bb_period else 20,
        bb_std=config.strategy.bb_std if config.strategy.bb_std is not None else 2.0,
        atr_period=config.strategy.atr_period if config.strategy.atr_period else 14,
        risk_reward_ratio=config.strategy.risk_reward_ratio if config.strategy.risk_reward_ratio is not None else 2.0,
        risk_pct=config.strategy.risk_pct if config.strategy.risk_pct is not None else 1.0,
        max_position_size_pct=config.risk.max_position_size_pct
    )
    
    # RAG Store
    logger.info("Initializing RAG store...")
    rag_store = RAGStore(
        collection_name="trading_knowledge",
        embedding_model=config.agent.rag.embedding_model,
        persist_directory="./data/rag_store",
        api_base_url=config.agent.api_base_url
    )
    
    # Load playbooks if not already loaded
    playbook_dir = Path("playbooks")
    if playbook_dir.exists():
        for file in playbook_dir.glob("*.md"):
            rag_store.add_documents_from_file(file, doc_type="playbook")
    
    # Context builder
    context_builder = ContextBuilder(rag_store=rag_store, db_manager=db_manager)
    
    # Agent
    logger.info("Initializing trading agent...")
    agent = TradingAgent(
        context_builder=context_builder,
        llm_provider=config.agent.llm_provider,
        model=config.agent.model,
        temperature=config.agent.temperature,
        max_tokens=config.agent.max_tokens,
        timeout_seconds=config.agent.timeout_seconds,
        api_base_url=config.agent.api_base_url
    )
    
    return {
        "db_manager": db_manager,
        "data_recorder": data_recorder,
        "ib_client": ib_client,
        "order_manager": order_manager,
        "position_manager": position_manager,
        "risk_checker": risk_checker,
        "circuit_breaker": circuit_breaker,
        "strategy": strategy,
        "rag_store": rag_store,
        "context_builder": context_builder,
        "agent": agent
    }


async def main():
    """Main entry point."""
    print("="*60)
    print("AGENTIC RAG TRADING SYSTEM")
    print("="*60)
    
    try:
        # Load configuration
        logger.info("Loading configuration...")
        config = Config.load_from_file()
        print(f"Mode: {'PAPER TRADING' if config.is_paper_trading() else 'LIVE TRADING'}")
        print("="*60)
        
        # Setup logging
        setup_logging(config.logging)
        logger.info("Logging initialized")
        
        # Initialize all components
        components = initialize_system(config)
        
        # Create trading loop
        logger.info("Creating trading loop...")
        trading_loop = TradingLoop(
            ib_client=components["ib_client"],
            order_manager=components["order_manager"],
            position_manager=components["position_manager"],
            data_recorder=components["data_recorder"],
            risk_checker=components["risk_checker"],
            circuit_breaker=components["circuit_breaker"],
            strategy=components["strategy"],
            context_builder=components["context_builder"],
            agent=components["agent"],
            config=config
        )
        
        # Start trading loop
        logger.info("Starting trading loop...")
        success = await trading_loop.start()
        
        if success:
            logger.info("Trading loop completed successfully")
        else:
            logger.error("Trading loop failed to start")
            return 1
        
        return 0
        
    except KeyboardInterrupt:
        logger.info("Shutdown requested by user")
        return 0
    except Exception as e:
        logger.critical(f"Fatal error: {e}", exc_info=True)
        return 1


if __name__ == "__main__":
    exit_code = asyncio.run(main())
    sys.exit(exit_code)

