"""
Configuration management for the trading system.
Loads configuration from YAML file and environment variables.
"""

import os
import yaml
from pathlib import Path
from typing import Any, Dict, Optional
from pydantic import BaseModel, Field
from dotenv import load_dotenv

# Load environment variables
load_dotenv()


class IBConfig(BaseModel):
    """Interactive Brokers connection configuration."""
    host: str = "127.0.0.1"
    port: int = 7497
    client_id: int = 1


class TradingHoursConfig(BaseModel):
    """Trading hours configuration."""
    start: str = "09:35"
    end: str = "15:55"
    timezone: str = "America/New_York"


class PositionSizingConfig(BaseModel):
    """Position sizing configuration."""
    method: str = "ATR"  # "ATR" | "FIXED_PCT" | "KELLY"
    atr_multiplier: float = 2.0
    fixed_risk_pct: float = 1.0


class RiskConfig(BaseModel):
    """Risk management configuration."""
    max_daily_loss_pct: float = 2.0
    max_weekly_loss_pct: float = 5.0
    max_position_size_pct: float = 10.0
    max_open_positions: int = 5
    max_leverage: float = 2.0
    min_account_equity: float = 10000
    max_correlated_positions: int = 3
    max_risk_per_trade_pct: float = 1.0
    min_risk_reward_ratio: float = 2.0
    trading_hours: TradingHoursConfig = Field(default_factory=TradingHoursConfig)
    blackout_days: list[str] = Field(default_factory=list)
    news_event_days: list[str] = Field(default_factory=list)
    position_sizing: PositionSizingConfig = Field(default_factory=PositionSizingConfig)


class RAGConfig(BaseModel):
    """RAG configuration."""
    embedding_model: str = "text-embedding-3-small"
    vector_db: str = "chromadb"
    top_k: int = 5


class AgentConfig(BaseModel):
    """Agent configuration."""
    llm_provider: str = "openai"
    model: str = "gpt-4-turbo-preview"
    temperature: float = 0.1
    max_tokens: int = 1000
    timeout_seconds: int = 10
    api_base_url: Optional[str] = None  # For OpenAI-compatible APIs (e.g., RouteLLM)
    rag: RAGConfig = Field(default_factory=RAGConfig)


class StrategyConfig(BaseModel):
    """Strategy configuration."""
    active: str = "mean_reversion"
    symbols: list[str] = Field(default_factory=lambda: ["SPY"])
    timeframe: str = "5min"
    # Mean reversion strategy parameters (optional)
    rsi_oversold: Optional[float] = None
    rsi_overbought: Optional[float] = None
    rsi_period: Optional[int] = None
    bb_period: Optional[int] = None
    bb_std: Optional[float] = None
    atr_period: Optional[int] = None
    risk_reward_ratio: Optional[float] = None
    risk_pct: Optional[float] = None
    bb_touch_tolerance_pct: Optional[float] = None


class DatabaseConfig(BaseModel):
    """Database configuration."""
    type: str = "sqlite"
    path: str = "./data/trading.db"


class LoggingConfig(BaseModel):
    """Logging configuration."""
    level: str = "INFO"
    directory: str = "./logs"


class EmailAlertsConfig(BaseModel):
    """Email alert configuration."""
    enabled: bool = False
    smtp_server: str = "smtp.gmail.com"
    smtp_port: int = 587
    recipients: list[str] = Field(default_factory=list)


class AlertThresholdsConfig(BaseModel):
    """Alert threshold configuration."""
    daily_loss_pct: float = 1.5
    circuit_breaker: bool = True
    llm_failure_rate: float = 0.2


class MonitoringConfig(BaseModel):
    """Monitoring configuration.

    Previously present in config.yaml but not modeled here, so pydantic
    silently dropped the whole section (BaseModel's default
    `extra="ignore"`) — the YAML values had no effect at all.
    """
    dashboard_port: int = 8501
    enable_email_reports: bool = False
    email_alerts: EmailAlertsConfig = Field(default_factory=EmailAlertsConfig)
    alert_thresholds: AlertThresholdsConfig = Field(default_factory=AlertThresholdsConfig)


class PerformanceConfig(BaseModel):
    """Performance/caching configuration.

    Previously present in config.yaml but not modeled here (silently
    dropped, same as MonitoringConfig above).
    """
    market_data_cache_seconds: int = 5
    agent_cache_seconds: int = 300
    max_concurrent_orders: int = 3
    order_timeout_seconds: int = 30


class BacktestingConfig(BaseModel):
    """Backtesting / data catalog configuration.

    Previously present in config.yaml but not modeled here, so pydantic
    silently dropped it (BaseModel's default `extra="ignore"`) and every
    consumer (the old backtester, the catalog backfill script) had to
    hardcode its own defaults instead of reading this section.
    """
    commission_per_trade: float = 1.0
    slippage_bps: float = 5.0
    start_date: str = "2023-01-01"
    end_date: str = "2024-12-31"
    initial_capital: float = 100000


class Config(BaseModel):
    """Main configuration class."""
    mode: str = "paper"  # paper | live
    ib: IBConfig = Field(default_factory=IBConfig)
    risk: RiskConfig = Field(default_factory=RiskConfig)
    strategy: StrategyConfig = Field(default_factory=StrategyConfig)
    agent: AgentConfig = Field(default_factory=AgentConfig)
    database: DatabaseConfig = Field(default_factory=DatabaseConfig)
    backtesting: BacktestingConfig = Field(default_factory=BacktestingConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)
    monitoring: MonitoringConfig = Field(default_factory=MonitoringConfig)
    performance: PerformanceConfig = Field(default_factory=PerformanceConfig)

    @classmethod
    def load_from_file(cls, config_path: Optional[Path] = None) -> "Config":
        """
        Load configuration from YAML file.
        
        Args:
            config_path: Path to config file. Defaults to ./config.yaml
            
        Returns:
            Config instance
        """
        if config_path is None:
            config_path = Path("config.yaml")
        
        if not config_path.exists():
            raise FileNotFoundError(f"Config file not found: {config_path}")
        
        with open(config_path, "r") as f:
            config_dict = yaml.safe_load(f)
        
        # Override with environment variables if present
        config_dict = cls._override_with_env(config_dict)
        
        return cls(**config_dict)
    
    @staticmethod
    def _override_with_env(config_dict: Dict[str, Any]) -> Dict[str, Any]:
        """Override config values with environment variables."""
        # IB config
        if "IB_HOST" in os.environ:
            config_dict.setdefault("ib", {})["host"] = os.environ["IB_HOST"]
        if "IB_PORT" in os.environ:
            config_dict.setdefault("ib", {})["port"] = int(os.environ["IB_PORT"])
        if "IB_CLIENT_ID" in os.environ:
            config_dict.setdefault("ib", {})["client_id"] = int(os.environ["IB_CLIENT_ID"])
        
        # Mode
        if "TRADING_MODE" in os.environ:
            config_dict["mode"] = os.environ["TRADING_MODE"]
        
        # Database path
        if "DB_PATH" in os.environ:
            config_dict.setdefault("database", {})["path"] = os.environ["DB_PATH"]
        
        return config_dict
    
    def is_paper_trading(self) -> bool:
        """Check if system is in paper trading mode."""
        return self.mode.lower() == "paper"
    
    def get_ib_port(self) -> int:
        """Get IB port from config (or default based on trading mode)."""
        # Use port from config if specified, otherwise use defaults
        if hasattr(self.ib, 'port') and self.ib.port:
            return self.ib.port
        # Fallback to defaults
        if self.is_paper_trading():
            return 7497  # Paper trading port
        return 7496  # Live trading port

