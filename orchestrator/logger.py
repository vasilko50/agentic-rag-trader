"""
Structured logging setup for the trading system.
"""

import sys
from pathlib import Path
from loguru import logger
from orchestrator.config import LoggingConfig


def setup_logging(config: LoggingConfig):
    """
    Set up structured logging.
    
    Args:
        config: LoggingConfig instance
    """
    # Remove default handler
    logger.remove()
    
    # Create log directory
    log_dir = Path(config.directory)
    log_dir.mkdir(parents=True, exist_ok=True)
    
    # Log format
    log_format = (
        "<green>{time:YYYY-MM-DD HH:mm:ss}</green> | "
        "<level>{level: <8}</level> | "
        "<cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> | "
        "<level>{message}</level>"
    )
    
    # Console handler
    logger.add(
        sys.stdout,
        format=log_format,
        level=config.level,
        colorize=True
    )
    
    # Separate log files
    logger.add(
        log_dir / "trades.log",
        format=log_format,
        level="INFO",
        rotation="10 MB",
        retention="30 days",
        filter=lambda record: "trade" in record["message"].lower() or "order" in record["message"].lower()
    )
    
    logger.add(
        log_dir / "agent.log",
        format=log_format,
        level="INFO",
        rotation="10 MB",
        retention="30 days",
        filter=lambda record: "agent" in record["message"].lower() or "llm" in record["message"].lower()
    )
    
    logger.add(
        log_dir / "risk.log",
        format=log_format,
        level="WARNING",
        rotation="10 MB",
        retention="30 days",
        filter=lambda record: "risk" in record["message"].lower() or "circuit" in record["message"].lower()
    )
    
    logger.add(
        log_dir / "system.log",
        format=log_format,
        level=config.level,
        rotation="10 MB",
        retention="30 days"
    )
    
    logger.info("Logging initialized")

