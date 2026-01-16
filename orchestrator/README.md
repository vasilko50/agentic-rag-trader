# Orchestrator Modul

Az orchestrator modul a trading rendszer központi koordinátora, amely összekapcsolja az összes többi modult és irányítja a fő trading loop-ot.

## Áttekintés

Az orchestrator modul három fő komponensből áll:
- **Config**: Konfiguráció kezelés YAML fájlból és környezeti változókból
- **TradingLoop**: Fő trading loop, amely koordinálja az összes réteget
- **Logger**: Strukturált logging beállítás

## Fő Komponensek

### 1. Config (`config.py`)

A konfiguráció kezelő osztály, amely betölti a beállításokat a `config.yaml` fájlból és környezeti változókból.

#### Főbb osztályok:

- **Config**: Fő konfigurációs osztály
- **IBConfig**: Interactive Brokers kapcsolat beállítások
- **RiskConfig**: Kockázatkezelési beállítások
- **StrategyConfig**: Stratégia beállítások
- **AgentConfig**: LLM agent beállítások
- **DatabaseConfig**: Adatbázis beállítások
- **LoggingConfig**: Logging beállítások

#### Használat:

```python
from orchestrator.config import Config

# Konfiguráció betöltése
config = Config.load_from_file()

# Vagy egyedi útvonallal
config = Config.load_from_file(Path("custom_config.yaml"))

# Paper trading mód ellenőrzése
if config.is_paper_trading():
    print("Paper trading mode")

# IB port lekérése
port = config.get_ib_port()
```

#### Környezeti változók felülírása:

A következő környezeti változók felülírhatják a YAML beállításokat:
- `TRADING_MODE`: paper | live
- `IB_HOST`: IB szerver címe
- `IB_PORT`: IB port
- `IB_CLIENT_ID`: IB kliens ID
- `DB_PATH`: Adatbázis útvonal

### 2. TradingLoop (`trading_loop.py`)

A fő trading loop, amely koordinálja az összes rendszerréteget.

#### Működés:

1. **Kapcsolódás IB-hez**: Csatlakozik az Interactive Brokers API-hoz
2. **Account State**: Lekéri a számla állapotát
3. **Pozíciók frissítése**: Frissíti a nyitott pozíciókat
4. **Kockázat ellenőrzés**: Ellenőrzi a napi veszteségi limiteket és circuit breaker-t
5. **Account Snapshot**: Rögzíti a számla pillanatképét
6. **Jel generálás**: A stratégia generál jeleket
7. **Kockázat validálás**: Hard risk check a jelre
8. **Agent döntés**: LLM agent döntést hoz
9. **Rendelés végrehajtás**: Bracket order elhelyezése

#### Használat:

```python
from orchestrator.trading_loop import TradingLoop

# Trading loop létrehozása (komponensek inicializálása után)
trading_loop = TradingLoop(
    ib_client=ib_client,
    order_manager=order_manager,
    position_manager=position_manager,
    data_recorder=data_recorder,
    risk_checker=risk_checker,
    circuit_breaker=circuit_breaker,
    strategy=strategy,
    context_builder=context_builder,
    agent=agent,
    config=config
)

# Loop indítása
await trading_loop.start()
```

#### Főbb metódusok:

- `start()`: Elindítja a trading loop-ot
- `stop()`: Leállítja a trading loop-ot
- `_trading_loop()`: Fő trading loop logika
- `_get_historical_data()`: Történelmi adatok lekérése
- `_close_all_positions()`: Összes pozíció bezárása
- `_emergency_shutdown()`: Vészleállítás
- `_graceful_shutdown()`: Graceful leállítás

### 3. Logger (`logger.py`)

Strukturált logging beállítás loguru-val.

#### Funkciók:

- Konzol logging színes formátummal
- Külön log fájlok:
  - `trades.log`: Trade és order események
  - `agent.log`: Agent és LLM események
  - `risk.log`: Risk és circuit breaker események
  - `system.log`: Összes rendszer esemény
- Automatikus rotáció (10 MB)
- 30 napos megőrzés

#### Használat:

```python
from orchestrator.logger import setup_logging
from orchestrator.config import LoggingConfig

# Logging beállítás
logging_config = LoggingConfig(
    level="INFO",
    directory="./logs"
)
setup_logging(logging_config)

# Logging használata
from loguru import logger
logger.info("System started")
logger.error("Error occurred")
```

### 4. Main (`main.py`)

A rendszer fő belépési pontja.

#### Működés:

1. Konfiguráció betöltése
2. Logging inicializálása
3. Összes komponens inicializálása:
   - Database
   - IB Client
   - Risk Engine
   - Strategy
   - RAG Store
   - Agent
4. Trading loop létrehozása és indítása

#### Futtatás:

```bash
python orchestrator/main.py
```

Vagy:

```python
from orchestrator.main import main
import asyncio

asyncio.run(main())
```

## Trading Loop Folyamat

```
┌─────────────────────────────────────┐
│  1. Connect to IB                   │
└──────────────┬──────────────────────┘
               │
┌──────────────▼──────────────────────┐
│  2. Get Account State              │
└──────────────┬──────────────────────┘
               │
┌──────────────▼──────────────────────┐
│  3. Update Positions               │
└──────────────┬──────────────────────┘
               │
┌──────────────▼──────────────────────┐
│  4. Risk Checks                     │
│     - Daily loss limit              │
│     - Circuit breaker               │
└──────────────┬──────────────────────┘
               │
┌──────────────▼──────────────────────┐
│  5. Record Account Snapshot         │
└──────────────┬──────────────────────┘
               │
┌──────────────▼──────────────────────┐
│  6. Generate Signal (Strategy)      │
└──────────────┬──────────────────────┘
               │
┌──────────────▼──────────────────────┐
│  7. Risk Validation                 │
└──────────────┬──────────────────────┘
               │
┌──────────────▼──────────────────────┐
│  8. Agent Decision (LLM)            │
└──────────────┬──────────────────────┘
               │
┌──────────────▼──────────────────────┐
│  9. Final Risk Check                │
└──────────────┬──────────────────────┘
               │
┌──────────────▼──────────────────────┐
│  10. Execute Order                  │
└─────────────────────────────────────┘
```

## Hibakezelés

- **IB kapcsolat hiba**: Újracsatlakozási kísérlet exponenciális backoff-fal
- **LLM timeout**: Fallback rule engine használata
- **Risk limit elérve**: Trading leállítása, pozíciók bezárása
- **Circuit breaker**: Vészleállítás, összes pozíció bezárása
- **Graceful shutdown**: SIGINT/SIGTERM kezelése

## Függőségek

- `pydantic`: Konfiguráció validálás
- `pyyaml`: YAML fájl olvasás
- `python-dotenv`: Környezeti változók
- `loguru`: Logging
- `asyncio`: Aszinkron műveletek

## Konfiguráció Példa

```yaml
mode: paper
ib:
  host: 127.0.0.1
  port: 4002
  client_id: 1
risk:
  max_daily_loss_pct: 2.0
  max_position_size_pct: 5.0
strategy:
  active: mean_reversion
  symbols: ["TSLA", "NVDA"]
agent:
  llm_provider: openai
  model: route-llm
  api_base_url: https://routellm.abacus.ai/v1
```

## Hibakeresés

- Log fájlok ellenőrzése: `./logs/`
- Konzol logging: INFO szinten látható minden fontos esemény
- Health check: Database és IB kapcsolat ellenőrzése inicializáláskor
