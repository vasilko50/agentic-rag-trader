# Agentic RAG Trading System - Implementation Prompt for Cursor

## Project Overview

Build a **fully automated trading system** using Interactive Brokers API with an **Agentic RAG layer** for intelligent decision support. The system must be production-ready, safe, and modular.

---

## Core Principles

1. **Safety First**: Hard-coded risk limits that LLM cannot override

2. **Modularity**: Clear separation between execution, strategy, and AI layers

3. **Auditability**: Every decision must be logged with full context

4. **Deterministic Core**: Critical trading logic must be testable and deterministic

5. **LLM as Advisor**: AI enhances decisions but doesn't replace hard rules

---

## System Architecture

### Layer 1: IB Connection & Execution Engine (`ib_layer/`)

**Purpose**: Handle all Interactive Brokers API communication

**Components**:

* `ib_client.py`: IB API wrapper

  * Connect to TWS/IB Gateway

  * Handle reconnection logic

  * Market data streaming (real-time bars, ticks, orderbook)

  * Historical data fetching

  * Account info (balance, positions, margin)

* `order_manager.py`: Order execution

  * Place orders (market, limit, bracket orders)

  * Modify/cancel orders

  * Track order status

  * Handle partial fills

  * Emergency position closing

* `position_manager.py`: Position tracking and management

  * Track all open positions (symbol, size, entry price, current P&L)

  * Monitor stop loss and take profit levels

  * Auto-exit positions based on time (e.g., close all 5 min before market close)

  * Trail stop losses (move stop to breakeven after 1R profit)

  * Calculate portfolio-level metrics (total exposure, correlation, diversification)

  * Position reconciliation with IB account (detect manual trades)

* `data_recorder.py`: Persist all data

  * Save market data to database

  * Log all orders and fills

  * Record account snapshots every N minutes

**Tech Stack**:

* `ib_insync` library (modern async IB API wrapper)

* SQLite or PostgreSQL for data storage

* Async/await pattern for non-blocking operations

**Key Requirements**:

* Graceful handling of connection drops with exponential backoff retry (max 5 retries, 2^N seconds delay)

* Rate limiting (IB has strict limits: 50 requests/second, respect historical data limits)

* Timezone handling (IB uses exchange local time, convert to UTC for storage)

* Paper trading mode flag (must be clearly visible in all logs)

* Connection health monitoring (heartbeat every 30 seconds)

* Automatic reconnection with state recovery (re-subscribe to market data, restore order tracking)

* Order state machine: PENDING → SUBMITTED → FILLED/PARTIALLY_FILLED → CANCELLED/REJECTED

* Slippage tracking: record difference between expected and actual fill price

---

### Layer 2: Hard Risk Engine (`risk_engine/`)

**Purpose**: Enforce non-negotiable risk rules

**Components**:

* `risk_limits.py`: Configuration class

  ```python
  class RiskLimits:
      MAX_DAILY_LOSS_PCT = 2.0          # % of account equity
      MAX_WEEKLY_LOSS_PCT = 5.0         # % of account equity (cumulative)
      MAX_POSITION_SIZE_PCT = 10.0      # % per symbol
      MAX_OPEN_POSITIONS = 5
      MAX_LEVERAGE = 2.0
      MIN_ACCOUNT_EQUITY = 10000        # USD
      MAX_CORRELATED_POSITIONS = 3      # Max positions in correlated assets (e.g., SPY+QQQ)
      MAX_RISK_PER_TRADE_PCT = 1.0      # Max risk (stop loss distance) per trade
      MIN_RISK_REWARD_RATIO = 2.0       # Minimum reward:risk ratio
      
      TRADING_HOURS = {
          "start": "09:35",  # avoid open volatility
          "end": "15:55"
      }
      
      BLACKOUT_DAYS = ["2024-12-25", "2025-01-01"]  # no trading
      NEWS_EVENT_DAYS = []  # Days with major events (FOMC, NFP, CPI) - reduce size by 50%
      
      # Position sizing
      POSITION_SIZING_METHOD = "ATR"  # "ATR" | "FIXED_PCT" | "KELLY"
      ATR_MULTIPLIER = 2.0  # For ATR-based sizing
      FIXED_RISK_PCT = 1.0  # For fixed % sizing
  ```

* `risk_checker.py`: Validation logic

  * `check_daily_loss_limit()`: Stop trading if hit

  * `check_position_size()`: Validate order size

  * `check_leverage()`: Ensure within limits

  * `check_trading_hours()`: Time-based restrictions

  * `check_account_health()`: Margin, equity checks

* `circuit_breaker.py`: Emergency shutdown

  * Detect rapid consecutive losses (3 losses in a row OR 5 losses in last 10 trades)

  * Detect abnormal order rejection rate (>50% rejections in last hour)

  * Detect connection instability (>3 disconnects in 10 minutes)

  * Detect unusual market conditions (VIX spike >30%, flash crash detection)

  * Auto-close all positions if critical threshold hit

  * Manual override flag (human can force shutdown via config file or API)

  * Circuit breaker state persistence (survives system restart)

**Key Requirements**:

* All checks must be **synchronous and fast** (<10ms)

* No external API calls in risk checks

* Fail-safe: if uncertain, reject the trade

* Log every rejection with reason

---

### Layer 3: Strategy Engine (`strategy/`)

**Purpose**: Generate trading signals using deterministic logic

**Components**:

* `base_strategy.py`: Abstract base class

  ```python
  class BaseStrategy(ABC):
      @abstractmethod
      def generate_signal(self, market_data, account_state):
          """Returns: Signal object or None"""
          pass
  ```

* `signal.py`: Signal data structure

  ```python
  @dataclass
  class Signal:
      symbol: str
      direction: Literal["LONG", "SHORT"]
      entry_price: float
      stop_loss: float
      take_profit: float
      size: int  # contracts/shares
      confidence: float  # 0-1
      reason: str  # human-readable explanation
      timestamp: datetime
      strategy_name: str  # Which strategy generated this
      risk_reward_ratio: float  # (take_profit - entry) / (entry - stop_loss)
      max_loss_dollars: float  # Maximum loss if stop hit
      entry_conditions: Dict[str, Any]  # Technical indicators that triggered entry
      urgency: Literal["LOW", "MEDIUM", "HIGH"]  # How time-sensitive is this signal
  ```

* Example strategies (implement at least one):

  * `mean_reversion_strategy.py`: RSI + Bollinger Bands

  * `trend_following_strategy.py`: Moving average crossover

  * `breakout_strategy.py`: Volume + price breakout

* `strategy_selector.py`: Choose which strategy to run based on market regime

**Key Requirements**:

* Strategies must be **backtestable** (pure functions where possible)

* No LLM calls in this layer

* Clear entry/exit logic

* Position sizing based on ATR or fixed % risk

---

### Layer 4: Agentic RAG Layer (`agentic_rag/`)

**Purpose**: Intelligent decision support using LLM + RAG

**Components**:

* `rag_store.py`: Vector database for knowledge

  * Store and retrieve:

    * Trading playbook documents (markdown files)

    * Past trade journals with outcomes

    * Market regime descriptions

    * News summaries

  * Use: ChromaDB or FAISS for embeddings

  * Embedding model: OpenAI `text-embedding-3-small` or local model

  * **Hybrid Search**: Combine semantic search (embeddings) with keyword search (BM25) for better relevance

  * **Metadata Filtering**: Filter by symbol, date range, trade outcome when retrieving

  * **Relevance Scoring**: Return similarity scores, only use results above threshold (e.g., >0.7)

  * **Context Window Management**: Limit retrieved context to fit LLM token limits (e.g., max 2000 tokens)

* `context_builder.py`: Gather context for LLM

  ```python
  def build_context(signal, market_state, account_state):
      return {
          "signal": signal.to_dict(),
          "current_positions": account_state.positions,
          "daily_pnl": account_state.daily_pnl,
          "recent_trades": get_last_n_trades(10),
          "market_regime": detect_regime(market_state),
          "relevant_news": rag_retrieve_news(signal.symbol),
          "playbook_rules": rag_retrieve_playbook(signal.symbol, signal.direction),
          "similar_past_trades": rag_retrieve_similar_trades(signal)
      }
  ```

* `agent.py`: LLM-based decision agent

  * Use: OpenAI GPT-4 or Claude Sonnet

  * System prompt defines agent role:

    * "You are a risk-aware trading advisor"

    * "Analyze the proposed trade against the playbook"

    * "Consider market regime and recent performance"

    * "Output: APPROVE / REJECT / DOWNGRADE with reasoning"

  * Agent tools (function calling):

    * `retrieve_playbook(query)`: RAG search

    * `retrieve_news(symbol, hours_back)`: Recent news

    * `analyze_past_trades(filters)`: Historical performance

    * `calculate_correlation(symbol1, symbol2)`: Portfolio risk

  * Output schema:

    ```python
    @dataclass
    class AgentDecision:
        status: Literal["APPROVE", "REJECT", "DOWNGRADE"]
        size_multiplier: float  # 0.0 to 1.0
        reasoning: str
        confidence: float
        warnings: List[str]
    ```

* `regime_detector.py`: Market regime classification

  * Use LLM + recent data to classify:

    * "trending_bullish", "trending_bearish"

    * "range_bound_low_vol", "range_bound_high_vol"

    * "news_driven", "illiquid"

  * Cache regime for N minutes to avoid repeated LLM calls

* `self_monitor.py`: Agent monitors its own performance

  * Track: agent approval rate, approved trades P&L vs rejected trades hypothetical P&L

  * If agent consistently wrong → flag for human review

  * Daily summary report

**Key Requirements**:

* LLM calls must have **timeout** (max 10 seconds)

* If LLM fails/times out → default to REJECT (fail-safe)

* All LLM responses logged for audit

* Structured output (JSON mode) to avoid parsing errors

* Cost tracking (token usage, daily/monthly limits)

* **LLM Response Caching**: Cache similar signals (same symbol, similar price action) for 5 minutes to reduce latency and cost

* **Fallback Rule Engine**: If LLM unavailable, use simple rule-based filter (e.g., reject if VIX > 30, reject if within 30min of major news)

* **Async Processing**: Pre-fetch context for potential signals in parallel to reduce latency

* **Rate Limiting**: Max 20 LLM calls per minute to control costs

* **Context Compression**: Summarize long context (e.g., last 10 trades → top 3 most relevant)

---

### Layer 5: Orchestrator (`orchestrator/`)

**Purpose**: Main event loop that coordinates all layers

**Components**:

* `main.py`: Application entry point

  * Load configuration

  * Initialize all modules

  * Start event loop

  * Handle graceful shutdown

* `trading_loop.py`: Core logic

  ```python
  async def trading_loop():
      while market_open and not shutdown_flag:
          try:
              # 1. Get market data (with timeout)
              try:
                  market_state = await asyncio.wait_for(
                      ib_client.get_market_state(), 
                      timeout=5.0
                  )
                  account_state = await asyncio.wait_for(
                      ib_client.get_account_state(),
                      timeout=5.0
                  )
              except asyncio.TimeoutError:
                  logger.error("Timeout getting market/account state")
                  await asyncio.sleep(5)
                  continue
              except Exception as e:
                  logger.error(f"Error getting state: {e}")
                  await asyncio.sleep(5)
                  continue
              
              # 2. Hard risk checks
              if risk_engine.is_daily_limit_hit(account_state):
                  logger.warning("Daily loss limit hit, stopping trading")
                  await close_all_positions()
                  break
              
              if circuit_breaker.should_halt(account_state):
                  logger.critical("Circuit breaker triggered!")
                  await emergency_shutdown()
                  break
              
              # 3. Generate signal from strategy
              try:
                  signal = strategy.generate_signal(market_state, account_state)
              except Exception as e:
                  logger.error(f"Strategy error: {e}")
                  await asyncio.sleep(1)
                  continue
              
              if signal is None:
                  await asyncio.sleep(1)
                  continue
              
              # 4. Pre-validate with hard rules
              risk_check_result = risk_engine.validate_signal(signal, account_state)
              if not risk_check_result.is_valid:
                  logger.info(f"Signal rejected by risk engine: {risk_check_result.reason}")
                  log_rejected_signal(signal, risk_check_result)
                  continue
              
              # 5. Agentic RAG decision (with timeout and fallback)
              try:
                  context = context_builder.build_context(signal, market_state, account_state)
                  agent_decision = await asyncio.wait_for(
                      agent.decide(signal, context),
                      timeout=10.0
                  )
              except asyncio.TimeoutError:
                  logger.warning("LLM timeout, using fallback rule engine")
                  agent_decision = fallback_rule_engine.decide(signal, context)
              except Exception as e:
                  logger.error(f"Agent error: {e}, defaulting to REJECT")
                  agent_decision = AgentDecision(status="REJECT", reasoning=f"Error: {e}")
              
              logger.info(f"Agent decision: {agent_decision}")
              
              if agent_decision.status == "REJECT":
                  log_rejected_trade(signal, agent_decision)
                  continue
              
              # 6. Adjust signal based on agent
              adjusted_signal = apply_agent_decision(signal, agent_decision)
              
              # 7. Final risk check (paranoid double-check)
              final_risk_check = risk_engine.validate_signal(adjusted_signal, account_state)
              if not final_risk_check.is_valid:
                  logger.warning(f"Adjusted signal failed final risk check: {final_risk_check.reason}")
                  continue
              
              # 8. Execute order (with retry logic)
              try:
                  order = build_bracket_order(adjusted_signal)
                  order_result = await order_manager.place_order(order)
                  if order_result.success:
                      log_trade_execution(adjusted_signal, agent_decision, order)
                  else:
                      logger.error(f"Order placement failed: {order_result.error}")
              except Exception as e:
                  logger.error(f"Order execution error: {e}")
                  # Don't continue loop, retry might be needed
              
              await asyncio.sleep(1)  # Rate limiting
              
          except KeyboardInterrupt:
              logger.info("Shutdown requested by user")
              await graceful_shutdown()
              break
          except Exception as e:
              logger.critical(f"Unexpected error in trading loop: {e}", exc_info=True)
              await asyncio.sleep(10)  # Wait before retrying
  ```

* `logger.py`: Structured logging

  * Log levels: DEBUG, INFO, WARNING, ERROR, CRITICAL

  * Separate log files:

    * `trades.log`: All trade decisions

    * `agent.log`: LLM interactions

    * `risk.log`: Risk violations

    * `system.log`: Technical issues

  * JSON format for easy parsing

* `config.py`: Configuration management

  * Load from `config.yaml` or environment variables

  * Separate configs for paper/live trading

  * API keys, database URLs, risk limits

**Key Requirements**:

* Async/await throughout for performance

* Proper exception handling (don't crash on single error)

* Graceful shutdown (close positions, save state)

* Health checks (is IB connected? is DB accessible?)

---

### Layer 6: Monitoring & Reporting (`monitoring/`)

**Purpose**: Observability and performance tracking

**Components**:

* `dashboard.py`: Real-time web dashboard

  * Use: Streamlit or Dash

  * Show:

    * Current positions, P&L

    * Today's trades with agent reasoning

    * Risk metrics (daily loss, position sizes)

    * Agent approval/rejection stats

    * System health (connection status, error rate)

* `daily_report.py`: End-of-day summary

  * Generate markdown report:

    * Performance metrics

    * All trades with outcomes

    * Agent decision quality analysis

    * Risk limit usage

    * Suggestions for playbook updates

  * Email or save to file

* `backtester.py`: Historical simulation

  * Replay past data through the system

  * Test strategy + agent decisions

  * Compare: strategy-only vs strategy+agent

  * Output: Sharpe ratio, max drawdown, win rate

**Key Requirements**:

* Dashboard updates in real-time (WebSocket or polling)

* Reports must be human-readable

* Backtester must use exact same code as live system

---

## Data Models & Database Schema

### Tables

**trades**

```sql
CREATE TABLE trades (
    id INTEGER PRIMARY KEY,
    timestamp DATETIME,
    symbol TEXT,
    direction TEXT,
    entry_price REAL,
    exit_price REAL,
    size INTEGER,
    pnl REAL,
    strategy_name TEXT,
    signal_confidence REAL,
    agent_status TEXT,
    agent_reasoning TEXT,
    agent_confidence REAL,
    risk_reward_ratio REAL,
    hold_duration_seconds INTEGER,
    slippage REAL,  -- Difference between expected and actual fill price
    commission REAL,  -- Trading fees
    entry_order_id TEXT,  -- IB order ID
    exit_order_id TEXT,  -- IB order ID for exit
    exit_reason TEXT,  -- "STOP_LOSS" | "TAKE_PROFIT" | "MANUAL" | "TIME_BASED"
    max_favorable_excursion REAL,  -- Best price reached during trade
    max_adverse_excursion REAL  -- Worst price reached during trade
);
```

**market_data**

```sql
CREATE TABLE market_data (
    id INTEGER PRIMARY KEY,
    timestamp DATETIME,
    symbol TEXT,
    open REAL,
    high REAL,
    low REAL,
    close REAL,
    volume INTEGER,
    vwap REAL,  -- Volume-weighted average price
    bid REAL,  -- Best bid price
    ask REAL,  -- Best ask price
    spread REAL  -- ask - bid
);

-- Index for fast queries
CREATE INDEX idx_market_data_symbol_time ON market_data(symbol, timestamp);
```

**account_snapshots**

```sql
CREATE TABLE account_snapshots (
    id INTEGER PRIMARY KEY,
    timestamp DATETIME,
    equity REAL,
    cash REAL,
    margin_used REAL,
    daily_pnl REAL,
    open_positions INTEGER
);
```

**agent_decisions**

```sql
CREATE TABLE agent_decisions (
    id INTEGER PRIMARY KEY,
    timestamp DATETIME,
    signal_id TEXT,
    status TEXT,
    reasoning TEXT,
    context_summary TEXT,
    llm_model TEXT,
    tokens_used INTEGER,
    latency_ms INTEGER
);

**rejected_signals**

```sql
CREATE TABLE rejected_signals (
    id INTEGER PRIMARY KEY,
    timestamp DATETIME,
    symbol TEXT,
    direction TEXT,
    entry_price REAL,
    stop_loss REAL,
    take_profit REAL,
    size INTEGER,
    rejection_reason TEXT,  -- "RISK_LIMIT" | "AGENT_REJECT" | "CIRCUIT_BREAKER" | etc.
    rejection_details TEXT,  -- Detailed explanation
    strategy_name TEXT,
    signal_confidence REAL,
    hypothetical_pnl REAL  -- What would have happened if executed (for analysis)
);
```

---

## RAG Knowledge Base Structure

### Playbook Documents (markdown files in `playbooks/`)

**Example: `playbooks/general_rules.md`**

```markdown
# General Trading Rules

## Risk Management
- Never risk more than 1% of account per trade
- Maximum 3 correlated positions at once
- Always use stop losses

## Market Conditions
- Avoid trading first 5 minutes after market open
- Reduce size by 50% on major news days (FOMC, NFP, CPI)
- No trading during low liquidity (lunch hour 12:00-13:00 ET)

## Strategy-Specific
### Mean Reversion
- Only trade when VIX < 20
- Minimum 2:1 reward-risk ratio
- Exit at 50% profit if held > 2 hours

### Trend Following
- Only enter on pullbacks, not breakouts
- Trail stop after 1R profit
```

**Example: `playbooks/symbol_specific.md`**

```markdown
# Symbol-Specific Rules

## SPY (S&P 500 ETF)
- Most liquid, can trade larger size
- Watch ES futures for leading indication
- Respect 9:30-9:35 ET opening range

## TSLA
- High volatility, reduce position size by 50%
- Avoid holding overnight
- Watch Elon Musk Twitter for sudden moves
```

### Trade Journal Entries

After each trade, append to `journal/YYYY-MM.md`:

```markdown
## 2024-12-28 14:23 - SPY Long

**Signal**: Mean reversion, RSI oversold
**Entry**: 485.20, **Exit**: 486.50, **P&L**: +$130
**Agent Decision**: APPROVE (confidence: 0.85)
**Agent Reasoning**: "Playbook allows mean reversion in current low-vol regime. No major news today. Recent similar trades 70% win rate."

**Outcome**: ✅ Win
**Lessons**: Entry timing was good, but could have held for target instead of early exit.
```

---

## Configuration Files

### `config.yaml`

```yaml
# Trading mode
mode: paper  # paper | live

# IB Connection
ib:
  host: 127.0.0.1
  port: 7497  # 7497 for paper, 7496 for live
  client_id: 1

# Risk Limits
risk:
  max_daily_loss_pct: 2.0
  max_position_size_pct: 10.0
  max_open_positions: 5
  max_leverage: 2.0
  min_account_equity: 10000
  
  trading_hours:
    start: "09:35"
    end: "15:55"
    timezone: "America/New_York"

# Strategy
strategy:
  active: mean_reversion  # which strategy to use
  symbols: ["SPY", "QQQ", "IWM"]
  timeframe: "5min"

# Agentic RAG
agent:
  llm_provider: openai  # openai | anthropic
  model: gpt-4-turbo-preview
  temperature: 0.1
  max_tokens: 1000
  timeout_seconds: 10
  
  rag:
    embedding_model: text-embedding-3-small
    vector_db: chromadb
    top_k: 5

# Logging
logging:
  level: INFO
  directory: ./logs

# Database
database:
  type: sqlite
  path: ./data/trading.db

# Monitoring
monitoring:
  dashboard_port: 8501
  enable_email_reports: false
  email_alerts:
    enabled: false
    smtp_server: smtp.gmail.com
    smtp_port: 587
    recipients: []
  alert_thresholds:
    daily_loss_pct: 1.5  # Alert when 75% of daily limit reached
    circuit_breaker: true  # Alert when circuit breaker triggers
    llm_failure_rate: 0.2  # Alert if >20% LLM calls fail

# Performance
performance:
  market_data_cache_seconds: 5  # Cache market data for N seconds
  agent_cache_seconds: 300  # Cache agent decisions for similar signals
  max_concurrent_orders: 3  # Max orders in flight at once
  order_timeout_seconds: 30  # Cancel order if not filled in N seconds

# Backtesting
backtesting:
  commission_per_trade: 1.0  # USD
  slippage_bps: 5  # Basis points (0.05%)
  start_date: "2023-01-01"
  end_date: "2024-12-31"
  initial_capital: 100000
```

---

## Implementation Steps

### Phase 1: Foundation (Week 1)

1. Set up project structure and virtual environment

2. Implement `ib_layer/` with basic connection and data fetching
   - `ib_client.py`: Connection, reconnection, market data
   - `order_manager.py`: Basic order placement
   - `position_manager.py`: Position tracking
   - `data_recorder.py`: Database persistence

3. Create database schema and `data_recorder.py`
   - All tables with proper indexes
   - Migration scripts (if using SQLAlchemy)

4. Implement `risk_engine/` with all hard limits
   - `risk_limits.py`: Configuration
   - `risk_checker.py`: All validation functions
   - `circuit_breaker.py`: Emergency shutdown logic

5. Write unit tests for risk checks
   - Test all edge cases
   - Test circuit breaker triggers
   - Mock IB client for testing

### Phase 2: Strategy (Week 2)

1. Implement one simple strategy (e.g., mean reversion)

2. Create backtester framework

3. Backtest strategy on historical data

4. Implement `order_manager.py` for paper trading

5. Run strategy in paper mode for 3 days, verify orders

### Phase 3: RAG Setup (Week 3)

1. Set up vector database (ChromaDB)

2. Create initial playbook documents

3. Implement `rag_store.py` with embedding and retrieval

4. Test RAG retrieval quality manually

### Phase 4: Agent Integration (Week 4)

1. Implement `agent.py` with LLM integration

2. Create `context_builder.py`

3. Define agent system prompt and tools

4. Test agent decisions on historical signals (offline)

5. Measure agent decision quality vs outcomes

### Phase 5: Orchestration (Week 5)

1. Implement `trading_loop.py` connecting all layers

2. Add comprehensive logging

3. Implement circuit breaker logic

4. Test full system in paper mode for 1 week

5. Monitor for bugs, edge cases, LLM failures

### Phase 6: Monitoring (Week 6)

1. Build Streamlit dashboard

2. Implement daily report generation

3. Add agent self-monitoring metrics

4. Create alerting for critical issues (email/SMS)

### Phase 7: Hardening (Week 7-8)

1. Stress test: connection drops, rapid market moves, LLM timeouts

2. Add retry logic and fallbacks

3. Optimize performance (reduce latency)

4. Security audit (API keys, database access)

5. Write comprehensive documentation

### Phase 8: Live Deployment (Week 9+)

1. Run paper trading for 2+ weeks with real-time monitoring

2. Analyze all trades and agent decisions

3. Tune risk limits and agent prompts based on results

4. Start live trading with **minimal size** (1/10th of target)

5. Gradually increase size over weeks if performance good

---

## Testing Strategy

### Unit Tests

* Risk engine: test all limit checks with edge cases

* Strategy: test signal generation with known data

* Order manager: test order construction and validation

### Integration Tests

* IB connection: test reconnection after disconnect

* RAG: test retrieval quality and relevance

* Agent: test decision consistency and timeout handling

### Simulation Tests

* Backtest on 1+ year of historical data

* Paper trade for minimum 2 weeks before live

* Stress test: simulate flash crash, connection loss, LLM outage

### Monitoring Tests

* Verify all logs are written correctly

* Test dashboard updates in real-time

* Ensure daily reports generate successfully

---

## Safety Checklist Before Live Trading

* \[ \] Paper trading successful for 2+ weeks

* \[ \] All risk limits tested and working

* \[ \] Circuit breaker triggers correctly

* \[ \] LLM timeout/failure handled gracefully

* \[ \] Database backups configured

* \[ \] Logs are comprehensive and parseable

* \[ \] Dashboard shows accurate real-time data

* \[ \] Emergency shutdown procedure documented

* \[ \] IB API rate limits respected

* \[ \] Playbook documents comprehensive

* \[ \] Agent decision quality measured and acceptable

* \[ \] Backtests show positive expectancy

* \[ \] Maximum loss per day/week clearly defined

* \[ \] You can explain every line of code

* \[ \] You have tested manually stopping/restarting the system

* \[ \] Position reconciliation works (IB positions match local DB)

* \[ \] Fallback rule engine tested and working

* \[ \] LLM caching reduces costs by >50%

* \[ \] All error paths tested (network failure, LLM timeout, IB disconnect)

* \[ \] State recovery after crash tested (system can resume from saved state)

* \[ \] Alerting system tested (receive alerts for critical events)

* \[ \] Database backups automated and tested restore process

* \[ \] Performance benchmarks met (risk checks <10ms, LLM calls <10s)

* \[ \] Code review completed by second person (if possible)

---

## Key Libraries & Dependencies

```
# Core
python >= 3.10
ib_insync >= 0.9.86
asyncio

# Data & ML
pandas >= 2.0
numpy >= 1.24
scikit-learn >= 1.3

# LLM & RAG
openai >= 1.0
anthropic >= 0.7
chromadb >= 0.4
sentence-transformers >= 2.2

# Database
sqlalchemy >= 2.0
sqlite3 (built-in)

# Monitoring
streamlit >= 1.28
plotly >= 5.17

# Utilities
pydantic >= 2.0
pyyaml >= 6.0
python-dotenv >= 1.0
loguru >= 0.7

# Testing
pytest >= 7.4
pytest-asyncio >= 0.21
pytest-mock >= 3.11

# Time & Date
pytz >= 2023.3
python-dateutil >= 2.8

# Networking
aiohttp >= 3.9  # For async HTTP requests (if needed for news API)

# Data Validation
pydantic >= 2.0  # Already listed, but important for type safety
```

---

## Prompt for Cursor

**Copy this entire document into Cursor and add:**

```
Using the architecture and specifications above, implement a complete Agentic RAG Trading System.

Start with Phase 1 (Foundation):
1. Create the project structure with all folders
2. Implement ib_layer/ib_client.py with connection handling
3. Implement risk_engine/risk_limits.py and risk_checker.py
4. Set up the database schema
5. Write unit tests for the risk engine

Generate complete, production-ready code with:
- Comprehensive error handling
- Type hints throughout
- Docstrings for all functions/classes
- Logging at appropriate levels
- Configuration via config.yaml
- README.md with setup instructions

After Phase 1 is complete and tested, I will ask you to proceed to Phase 2.

Focus on code quality, safety, and maintainability. This system will trade real money.
```

---

## Additional Components & Best Practices

### Error Handling & Resilience

* **Retry Logic**: All external API calls (IB, LLM) must have exponential backoff retry (max 3 retries)

* **Graceful Degradation**: If LLM fails, use rule-based fallback. If IB disconnects, pause trading but don't crash.

* **State Persistence**: Save critical state (open orders, positions) to disk every minute. Recover on restart.

* **Dead Letter Queue**: Failed orders that can't be retried should be logged for manual review.

### Performance Optimization

* **Async Market Data**: Use websockets/streaming for real-time data instead of polling

* **Batch Database Writes**: Buffer market data writes, flush every 5 seconds (not every tick)

* **Connection Pooling**: Reuse database connections, don't create new ones per query

* **Lazy Loading**: Only load RAG context when signal is generated, not continuously

### Security

* **API Key Management**: Store API keys in environment variables or encrypted config, never in code

* **Database Encryption**: Encrypt sensitive data (account numbers, API keys) at rest

* **Access Control**: Implement read-only mode for dashboard, separate credentials for live trading

* **Audit Trail**: Log all configuration changes, risk limit modifications, manual overrides

### Testing Enhancements

* **Mock IB Client**: Create mock IB client for unit tests (don't require TWS running)

* **LLM Mock**: Mock LLM responses for consistent testing

* **Integration Test Suite**: Test full pipeline with simulated market data

* **Chaos Engineering**: Randomly inject failures (network drops, LLM timeouts) to test resilience

### Monitoring Enhancements

* **Metrics Collection**: Track key metrics (latency, error rates, P&L) in time-series format

* **Alerting Rules**: 
  - Alert if system down > 5 minutes
  - Alert if daily loss > 1.5% (75% of limit)
  - Alert if LLM failure rate > 20%
  - Alert if order rejection rate > 30%

* **Performance Dashboard**: Show latency percentiles (p50, p95, p99) for all operations

* **Cost Tracking**: Daily/monthly LLM API cost tracking and alerts

### Data Quality

* **Market Data Validation**: Check for gaps, outliers, suspicious price movements

* **Order Fill Validation**: Verify fill prices are within reasonable range (not flash crash prices)

* **Account Reconciliation**: Daily reconciliation of positions/balance between IB and local DB

---

## Additional Notes

### LLM Provider Choice

* **OpenAI GPT-4**: Best function calling, structured outputs

* **Anthropic Claude**: Better reasoning, longer context

* **Local models**: Cheaper but less reliable for critical decisions

### Recommended Starting Strategy

Start with **mean reversion on SPY** because:

* High liquidity (tight spreads, easy fills)

* Lower volatility than individual stocks

* Well-studied, predictable patterns

* Easy to backtest with abundant data

### Agent Prompt Engineering Tips

* Be specific about risk tolerance

* Provide examples of good/bad trades

* Emphasize "when in doubt, reject"

* Ask for confidence scores

* Request structured reasoning (pros/cons lists)

### Common Pitfalls to Avoid

1. **Overfitting**: Agent learns noise from small sample

2. **Latency**: LLM calls add 1-5 seconds, miss fast moves

3. **Cost**: GPT-4 calls add up, optimize context size

4. **Hallucination**: LLM invents facts, always verify with data

5. **Complexity**: Start simple, add features gradually

---

## Success Metrics

After 1 month of live trading, evaluate:

* **Sharpe Ratio** > 1.5 (risk-adjusted returns)

* **Max Drawdown** < 10% (capital preservation)

* **Win Rate** > 50% (strategy effectiveness)

* **Agent Value-Add**: Compare P&L of agent-approved vs agent-rejected trades

* **System Uptime** > 99% (reliability)

* **Zero Critical Bugs** (safety)

If metrics not met → return to paper trading, analyze, improve.

---

## Future Enhancements (Post-MVP)

* Multi-strategy portfolio (trend + mean reversion)

* Options trading (spreads, covered calls)

* Multi-asset (stocks + futures + forex)

* Reinforcement learning for position sizing

* Sentiment analysis from Twitter/Reddit

* Automated playbook updates (agent learns from mistakes)

* Multi-agent system (one agent per strategy)

* Voice interface for manual overrides

---

**Good luck! Trade safely and start small. 🚀**