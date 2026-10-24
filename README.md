# Agentic RAG Trading System

A fully automated trading system using Interactive Brokers API with an Agentic RAG layer for intelligent decision support.

## ⚠️ Warning

**This system trades real money. Use at your own risk. Always start with paper trading and thoroughly test before going live.**

## Current state (2026-10)

Parts of this README below describe the original pre-NautilusTrader
design (`ib_layer/`, `risk_engine/`, ...) and are out of date. What the
system is now:

- **Execution**: NautilusTrader with the Interactive Brokers adapter;
  `DonchianTrendStrategy` (26 CME futures, Donchian 55/20) on a paper
  account via `runners/run_paper.py`, behind the hard risk engine,
  portfolio drawdown halt, notional caps and margin gate.
- **Research**: a pandas-only harness in `research/` and a
  pre-registration workflow — specs committed before they run, a trial
  ledger, deflated Sharpe, a one-time 2025-26 holdout. Start with
  [docs/RESEARCH_WORKFLOW.md](docs/RESEARCH_WORKFLOW.md); pre-registrations
  and results live in `docs/research/`.
- **LLM roles** (none of them can place or size an order on its own):
  the trade reviewer (`agentic/reviewer.py`, staged rollout), a research
  assistant that drafts hypotheses for human review
  (`runners/propose_hypotheses.py`), a deterministic event-risk calendar
  the reviewer reads (`risk/event_calendar.py`), and a daily summary of
  what the node did and what looks wrong (`monitoring/daily_summary.py`).

## Features

- **Hard Risk Engine**: Non-negotiable risk limits that cannot be overridden
- **Circuit Breaker**: Emergency shutdown mechanism for abnormal conditions
- **IB Integration**: Full Interactive Brokers API support with reconnection logic
- **Agentic RAG**: LLM-powered decision support with RAG (Retrieval Augmented Generation)
- **Comprehensive Logging**: All decisions logged with full context
- **Position Management**: Automatic stop loss, take profit, and position tracking
- **Database Persistence**: All trades and market data stored for analysis

## Architecture

The system is organized into 6 layers:

1. **IB Layer** (`ib_layer/`): Interactive Brokers API communication
2. **Risk Engine** (`risk_engine/`): Hard risk limits and circuit breaker
3. **Strategy Engine** (`strategy/`): Trading signal generation (Phase 2)
4. **Agentic RAG** (`agentic_rag/`): LLM decision support (Phase 3-4)
5. **Orchestrator** (`orchestrator/`): Main event loop
6. **Monitoring** (`monitoring/`): Dashboard and reporting (Phase 6)

## Installation

### Prerequisites

- Python 3.10 or higher
- Interactive Brokers TWS (Trader Workstation) or IB Gateway
- (Optional) OpenAI API key for LLM features (Phase 4)

### Setup

1. **Clone the repository**:
   ```bash
   git clone <repository-url>
   cd auto-trader
   ```

2. **Create virtual environment**:
   ```bash
   python -m venv venv
   source venv/bin/activate  # On Windows: venv\Scripts\activate
   ```

3. **Install dependencies**:
   ```bash
   pip install -r requirements.txt
   ```

4. **Configure the system**:
   - Copy `config.yaml` and adjust settings
   - Set environment variables if needed:
     ```bash
     export TRADING_MODE=paper
     export IB_HOST=127.0.0.1
     export IB_PORT=7497
     ```

5. **Set up Interactive Brokers**:
   - Install TWS or IB Gateway
   - Enable API connections in TWS settings
   - Start TWS/Gateway and ensure it's running on the configured port

6. **Initialize database**:
   The database will be created automatically on first run.

## Configuration

Edit `config.yaml` to configure:

- **Trading mode**: `paper` or `live`
- **Risk limits**: Daily loss, position size, leverage limits
- **IB connection**: Host, port, client ID
- **Strategy**: Active strategy and symbols
- **Agent settings**: LLM provider, model, temperature

See `config.yaml` for all available options.

## Usage

### Phase 1: Foundation ✅

- ✅ Project structure
- ✅ Database schema and persistence
- ✅ Risk engine with all hard limits
- ✅ Circuit breaker
- ✅ IB client with connection handling
- ✅ Order and position management
- ✅ Comprehensive logging

### Phase 2: Strategy Engine ✅

- ✅ Signal data structure
- ✅ BaseStrategy abstract class
- ✅ Technical indicators (RSI, Bollinger Bands, ATR, MACD, EMA, SMA)
- ✅ Mean Reversion Strategy implementation
- ✅ Backtester framework
- ✅ Position sizing logic
- ✅ Unit tests for strategies

### Phase 3: RAG Setup ✅

- ✅ ChromaDB vector database setup
- ✅ Initial playbook documents (general rules, symbol-specific, risk management)
- ✅ RAG store with embeddings and retrieval
- ✅ Hybrid search (semantic + keyword)
- ✅ Metadata filtering
- ✅ Context builder for LLM
- ✅ Relevance scoring and threshold filtering

### Phase 4: Agent Integration ✅

- ✅ AgentDecision data structure
- ✅ TradingAgent with LLM integration (OpenAI)
- ✅ System prompt and structured JSON output
- ✅ LLM response caching (5-minute TTL)
- ✅ Fallback rule engine (when LLM unavailable)
- ✅ Rate limiting (max 20 calls/minute)
- ✅ Cost tracking (tokens, calls)
- ✅ Timeout handling (10s default, failsafe to REJECT)
- ✅ Regime detector (LLM + heuristics)
- ✅ Self monitor for performance tracking
- ✅ Unit tests for all components

### Phase 5: Orchestration ✅

- ✅ Trading loop connecting all layers
- ✅ Main entry point with initialization
- ✅ Comprehensive error handling
- ✅ Graceful shutdown (SIGINT/SIGTERM)
- ✅ Emergency shutdown procedure
- ✅ Health checks
- ✅ Full pipeline integration (IB → Risk → Strategy → Agent → Execution)
- ✅ Account snapshot recording
- ✅ Position management integration

### Phase 6: Monitoring Dashboard ✅

- ✅ Streamlit real-time dashboard
- ✅ Key metrics display (equity, P&L, win rate, positions)
- ✅ Account equity chart with daily P&L
- ✅ P&L distribution histogram
- ✅ Recent trades table with agent reasoning
- ✅ Agent statistics (approval rate, rejection rate, latency)
- ✅ System health monitoring
- ✅ Daily report generation (markdown)
- ✅ Performance metrics calculation
- ✅ Agent value-add analysis
- ✅ Risk metrics and suggestions

### Phase 7-8: Hardening & Deployment ✅

- ✅ Stress testing scripts (connection drops, LLM timeouts, rapid moves)
- ✅ Safety checklist validator
- ✅ Deployment script with full setup
- ✅ Comprehensive documentation (Deployment, Performance, Security)
- ✅ Database optimization and backup procedures
- ✅ Security best practices guide
- ✅ Performance optimization guide
- ✅ Emergency procedures documentation

### Running Tests

```bash
# Run all tests
pytest

# Run specific test file
pytest tests/test_risk_engine.py

# Run with coverage
pytest --cov=risk_engine --cov-report=html
```

### Running the System

#### Start Full Trading System

```bash
python orchestrator/main.py
```

Or use the example script:
```bash
python examples/run_trading_system.py
```

This will:
1. Load configuration
2. Initialize all components (IB, Risk, Strategy, Agent, RAG)
3. Connect to IB (or run in mock mode)
4. Start the trading loop
5. Process signals and execute trades

**Note**: Make sure TWS/IB Gateway is running if you want real IB connection. Otherwise, it runs in mock mode.

#### Run Dashboard

```bash
# Start Streamlit dashboard
python examples/run_dashboard.py

# Or directly
streamlit run monitoring/dashboard.py
```

Dashboard will be available at: http://localhost:8501

#### Generate Daily Report

```bash
# Generate today's report
python monitoring/daily_report.py

# Generate report for specific date
python monitoring/daily_report.py --date 2024-12-28

# Print report to stdout
python monitoring/daily_report.py --print
```

#### Other Usage Examples

#### Run Backtest

```bash
python examples/run_backtest.py
```

This will run a backtest of the mean reversion strategy on sample data.

#### Test Strategy

```python
from strategy.mean_reversion_strategy import MeanReversionStrategy
from strategy.signal import Signal

strategy = MeanReversionStrategy(symbols=["SPY"])

# Generate signal (requires historical data)
signal = strategy.generate_signal(
    symbol="SPY",
    market_data={"price": 100.0, "volume": 1000000},
    account_state={"equity": 100000, "positions": {}},
    historical_data=[...]  # List of price bars
)
```

#### Other Examples

1. **Test IB connection**:
   ```python
   from ib_layer.ib_client import IBClient
   from orchestrator.config import Config
   
   config = Config.load_from_file()
   client = IBClient(
       host=config.ib.host,
       port=config.get_ib_port(),
       client_id=config.ib.client_id,
       paper_trading=config.is_paper_trading()
   )
   
   # Connect
   await client.connect()
   
   # Get account state
   state = await client.get_account_state()
   print(state)
   ```

2. **Test risk engine**:
   ```python
   from risk_engine.risk_limits import RiskLimits
   from risk_engine.risk_checker import RiskChecker
   from orchestrator.config import Config
   
   config = Config.load_from_file()
   limits = RiskLimits.from_config(config.risk)
   checker = RiskChecker(limits)
   
   # Validate a signal
   signal = {
       "symbol": "SPY",
       "direction": "LONG",
       "entry_price": 100.0,
       "stop_loss": 95.0,
       "take_profit": 110.0,
       "size": 100
   }
   
   account_state = {
       "equity": 100000,
       "daily_pnl": 0,
       "weekly_pnl": 0,
       "cash": 100000,
       "margin_used": 0,
       "positions": {}
   }
   
   result = checker.validate_signal(signal, account_state)
   print(f"Valid: {result.is_valid}, Reason: {result.reason}")
   ```

## Project Structure

```
auto-trader/
├── config.yaml              # Main configuration
├── requirements.txt         # Python dependencies
├── README.md               # This file
├── orchestrator/           # Main orchestration
│   ├── config.py          # Configuration management
│   ├── logger.py          # Logging setup
│   └── main.py            # Entry point (Phase 5)
├── database/               # Database layer
│   ├── schema.py          # Database schema
│   └── db_manager.py      # Database manager
├── risk_engine/           # Risk management
│   ├── risk_limits.py     # Risk limits config
│   ├── risk_checker.py    # Risk validation
│   └── circuit_breaker.py  # Circuit breaker
├── ib_layer/              # IB API layer
│   ├── ib_client.py       # IB client
│   ├── order_manager.py   # Order execution
│   ├── position_manager.py # Position tracking
│   └── data_recorder.py   # Data persistence
├── strategy/              # Strategy engine
│   ├── base_strategy.py  # Abstract base class
│   ├── signal.py         # Signal data structure
│   ├── indicators.py     # Technical indicators
│   └── mean_reversion_strategy.py  # Mean reversion strategy
├── backtesting/          # Backtesting framework
│   └── backtester.py     # Backtester engine
├── agentic_rag/           # RAG layer
│   ├── rag_store.py      # Vector database and retrieval
│   └── context_builder.py # Context gathering for LLM
├── playbooks/            # Trading playbook documents
│   ├── general_rules.md
│   ├── symbol_specific.md
│   └── risk_management.md
├── monitoring/            # Monitoring (Phase 6)
├── tests/                 # Unit tests
│   └── test_risk_engine.py
├── data/                  # Database files
└── logs/                  # Log files
```

## Safety Features

- **Hard Risk Limits**: Cannot be overridden by LLM or external config
- **Circuit Breaker**: Automatic shutdown on abnormal conditions
- **Fail-Safe Defaults**: LLM failures default to REJECT
- **Comprehensive Logging**: Every decision logged with full context
- **Paper Trading Mode**: Test without real money

## Development Roadmap

- **Phase 1** (Week 1): Foundation ✅
- **Phase 2** (Week 2): Strategy implementation ✅
- **Phase 3** (Week 3): RAG setup ✅
- **Phase 4** (Week 4): Agent integration ✅
- **Phase 5** (Week 5): Orchestration ✅
- **Phase 6** (Week 6): Monitoring dashboard ✅
- **Phase 7-8** (Week 7-8): Hardening and live deployment ✅

## Testing

Before going live, ensure:

- [ ] Paper trading successful for 2+ weeks
- [ ] All risk limits tested and working
- [ ] Circuit breaker triggers correctly
- [ ] LLM timeout/failure handled gracefully
- [ ] Database backups configured
- [ ] Emergency shutdown procedure documented

See `prompt.md` for the complete safety checklist.

## License

[Add your license here]

## Disclaimer

This software is provided "as is" without warranty of any kind. Trading involves substantial risk of loss. Past performance is not indicative of future results. Use at your own risk.

## Support

For issues and questions, please [open an issue](link-to-issues).

