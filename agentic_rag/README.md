# Agentic RAG Modul

Az Agentic RAG modul felelős az LLM-alapú intelligens döntéshozatalért trading jelek értékeléséhez.

## Áttekintés

Az Agentic RAG modul hat fő komponensből áll:
- **TradingAgent**: LLM-alapú trading agent
- **RAGStore**: Vector database és knowledge retrieval
- **ContextBuilder**: Kontextus építés LLM számára
- **FallbackRuleEngine**: Fallback rule engine LLM hiba esetén
- **RegimeDetector**: Market regime detektálás
- **SelfMonitor**: Agent teljesítmény monitoring

## Fő Komponensek

### 1. TradingAgent (`agent.py`)

LLM-alapú trading agent, amely trading jeleket értékel és APPROVE/REJECT/DOWNGRADE döntést hoz.

#### Főbb funkciók:

- **LLM integráció**: OpenAI/RouteLLM API hívások
- **Response caching**: 5 perces cache hasonló jelekhez
- **Rate limiting**: Maximum 20 hívás/perc
- **Timeout kezelés**: 10 másodperces timeout, fallback REJECT
- **Cost tracking**: Token és hívás számlálás
- **Fallback engine**: Rule-based fallback LLM hiba esetén

#### Használat:

```python
from agentic_rag.agent import TradingAgent
from agentic_rag.context_builder import ContextBuilder
from strategy.signal import Signal

# Agent inicializálása
agent = TradingAgent(
    context_builder=context_builder,
    llm_provider="openai",
    model="route-llm",
    temperature=0.1,
    max_tokens=1000,
    timeout_seconds=10,
    api_base_url="https://routellm.abacus.ai/v1"
)

# Döntés hozatala
decision = await agent.decide(
    signal=signal,
    context=context,
    market_state=market_state
)

print(f"Decision: {decision.status}")
print(f"Reasoning: {decision.reasoning}")
print(f"Confidence: {decision.confidence}")

# Döntés státuszok:
# - APPROVE: Jel jóváhagyva, teljes méret
# - REJECT: Jel elutasítva
# - DOWNGRADE: Jel jóváhagyva, de csökkentett mérettel
```

#### Agent Decision:

```python
@dataclass
class AgentDecision:
    status: Literal["APPROVE", "REJECT", "DOWNGRADE"]
    size_multiplier: float  # 0.0-1.0 (DOWNGRADE esetén)
    reasoning: str
    confidence: float  # 0-1
    warnings: List[str]
    llm_model: Optional[str]
    tokens_used: Optional[int]
    latency_ms: Optional[int]
```

### 2. RAGStore (`rag_store.py`)

Vector database (ChromaDB) a trading knowledge tárolásához és retrieval-hez.

#### Főbb funkciók:

- **Document storage**: Dokumentumok vektor reprezentációban
- **Semantic search**: Hasonló dokumentumok keresése
- **Hybrid search**: Semantic + keyword search
- **Metadata filtering**: Szűrés metadata alapján
- **Relevance scoring**: Relevancia pontszám számítás

#### Használat:

```python
from agentic_rag.rag_store import RAGStore

# RAG Store inicializálása
rag_store = RAGStore(
    collection_name="trading_knowledge",
    embedding_model="text-embedding-3-small",
    persist_directory="./data/rag_store",
    api_base_url="https://routellm.abacus.ai/v1"
)

# Dokumentum hozzáadása
rag_store.add_document(
    text="Never trade during high volatility periods",
    metadata={"type": "rule", "category": "risk"},
    doc_id="rule_001"
)

# Fájlból dokumentumok hozzáadása
rag_store.add_documents_from_file(
    file_path=Path("playbooks/risk_management.md"),
    doc_type="playbook"
)

# Playbook rules keresése
results = rag_store.retrieve_playbook_rules(
    symbol="TSLA",
    strategy_type="mean_reversion",
    query="risk management"
)

# Hasonló trade-ek keresése
results = rag_store.retrieve_similar_trades(
    signal_dict={"symbol": "TSLA", "direction": "LONG"}
)
```

### 3. ContextBuilder (`context_builder.py`)

Kontextus építés LLM döntéshozatalhoz.

#### Főbb funkciók:

- **Context gathering**: RAG store, database, market data összegyűjtése
- **Context compression**: Token limit-hez igazítás
- **Context summarization**: Emberi olvasható összefoglaló

#### Használat:

```python
from agentic_rag.context_builder import ContextBuilder

# Context Builder inicializálása
context_builder = ContextBuilder(
    rag_store=rag_store,
    db_manager=db_manager,
    max_context_tokens=2000
)

# Kontextus építése
context = context_builder.build_context(
    signal=signal,
    market_state=market_state,
    account_state=account_state
)

# Kontextus tartalmazza:
# - Signal adatok
# - Recent trades
# - Playbook rules
# - Similar past trades
# - Market regime
# - Account state

# Összefoglaló
summary = context_builder.summarize_context(context)
```

### 4. FallbackRuleEngine (`fallback_rule_engine.py`)

Rule-based fallback engine LLM hiba esetén.

#### Főbb szabályok:

- **VIX check**: VIX > 30 → REJECT
- **Risk-reward ratio**: < 2.0 → REJECT
- **Daily loss**: > 1.5% → WARNING, > 2.0% → REJECT
- **Position count**: >= 5 → REJECT
- **Market regime**: High volatility → WARNING

#### Használat:

```python
from agentic_rag.fallback_rule_engine import FallbackRuleEngine

# Fallback engine inicializálása
fallback_engine = FallbackRuleEngine(vix_threshold=30.0)

# Döntés hozatala
decision = fallback_engine.decide(
    signal=signal,
    context=context,
    market_state=market_state
)
```

### 5. RegimeDetector (`regime_detector.py`)

Market regime detektálás LLM + heurisztikák alapján.

#### Regime típusok:

- `trending_bullish`: Felfelé trend
- `trending_bearish`: Lefelé trend
- `range_bound_low_vol`: Oldalirányú, alacsony volatilitás
- `range_bound_high_vol`: Oldalirányú, magas volatilitás
- `news_driven`: Hírek által vezérelt
- `illiquid`: Alacsony likviditás

#### Használat:

```python
from agentic_rag.regime_detector import RegimeDetector

# Regime Detector inicializálása
regime_detector = RegimeDetector(
    cache_duration_minutes=15,
    api_key=api_key
)

# Regime detektálás
regime = await regime_detector.detect_regime(
    market_data=market_data,
    historical_data=historical_data
)

print(f"Regime: {regime.regime}")
print(f"Confidence: {regime.confidence}")
print(f"Reasoning: {regime.reasoning}")
```

### 6. SelfMonitor (`self_monitor.py`)

Agent teljesítmény monitoring.

#### Főbb metrikák:

- **Decision statistics**: Approval/rejection/downgrade rates
- **Performance**: Approved vs rejected trades P&L
- **Agent value-add**: Agent hozzáadott érték
- **Flag for review**: Emberi review szükségesség

#### Használat:

```python
from agentic_rag.self_monitor import AgentSelfMonitor

# Self Monitor inicializálása
self_monitor = AgentSelfMonitor(db_manager=db_manager)

# Döntés rögzítése
self_monitor.record_decision(
    signal=signal,
    decision=decision,
    trade_id=trade_id
)

# Metrikák számítása
metrics = self_monitor.calculate_metrics(
    start_date=start_date,
    end_date=end_date
)

print(f"Approval rate: {metrics.approval_rate:.1%}")
print(f"Agent value-add: ${metrics.agent_value_add:,.2f}")

# Napi jelentés
report = self_monitor.generate_daily_report()
print(report)

# Review flag
if self_monitor.should_flag_for_review():
    print("Agent performance warrants review")
```

## Agent Döntés Folyamat

```
┌─────────────────────────────────────┐
│  Signal Received                    │
└──────────────┬──────────────────────┘
               │
┌──────────────▼──────────────────────┐
│  Build Context                      │
│  - RAG store retrieval              │
│  - Recent trades                    │
│  - Market regime                    │
└──────────────┬──────────────────────┘
               │
┌──────────────▼──────────────────────┐
│  Check Cache                        │
│  (5 min TTL)                        │
└──────────────┬──────────────────────┘
               │
        ┌──────┴──────┐
        │              │
    Cache Hit      Cache Miss
        │              │
        │      ┌───────▼────────┐
        │      │  Call LLM      │
        │      │  (with timeout)│
        │      └───────┬────────┘
        │              │
        │      ┌───────▼────────┐
        │      │  LLM Success?  │
        │      └───────┬────────┘
        │              │
        │      ┌───────▼────────┐
        │      │  Yes    No     │
        │      │   │      │     │
        │      │   │      └─────┼──► Fallback Engine
        │      │   │            │
        └──────┴───┴────────────┘
                 │
        ┌────────▼────────┐
        │  Agent Decision │
        └─────────────────┘
```

## Konfiguráció Példa

```yaml
agent:
  llm_provider: openai
  model: route-llm
  temperature: 0.1
  max_tokens: 1000
  timeout_seconds: 10
  api_base_url: https://routellm.abacus.ai/v1
  
  rag:
    embedding_model: text-embedding-3-small
    vector_db: chromadb
    top_k: 5
```

## Best Practices

1. **Cache használata**: Hasonló jelek cache-elése költséghatékony
2. **Timeout kezelés**: Mindig legyen timeout és fallback
3. **Rate limiting**: Tartsd be a rate limit-eket
4. **Cost tracking**: Kövesd a token és hívás költségeket
5. **Fallback**: Mindig legyen fallback engine LLM hiba esetén
6. **Context compression**: Tartsd a kontextust röviden
7. **Monitoring**: Kövesd az agent teljesítményét

## Függőségek

- `openai>=1.0`: OpenAI API
- `chromadb>=0.4`: Vector database
- `sentence-transformers>=2.2`: Embeddings (opcionális)

## Hibakezelés

```python
try:
    decision = await agent.decide(signal, context, market_state)
except asyncio.TimeoutError:
    # LLM timeout, fallback használata
    decision = agent.fallback_engine.decide(signal, context, market_state)
except Exception as e:
    # Egyéb hiba, fallback használata
    logger.error(f"Agent error: {e}")
    decision = agent.fallback_engine.decide(signal, context, market_state)
```
