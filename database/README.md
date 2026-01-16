# Database Modul

A database modul felelős az adatbázis kezeléséért és az összes trading adat perzisztálásáért.

## Áttekintés

A database modul két fő komponensből áll:
- **Schema**: Adatbázis séma definíciók SQLAlchemy-vel
- **DatabaseManager**: Adatbázis kapcsolat és session kezelés

## Fő Komponensek

### 1. Schema (`schema.py`)

Az adatbázis sémát definiálja, amely tartalmazza az összes táblát és indexet.

#### Táblák:

1. **Trade**: Végrehajtott trade-ek
   - `id`: Primary key
   - `timestamp`: Trade időpontja
   - `symbol`: Szimbólum
   - `direction`: LONG vagy SHORT
   - `entry_price`, `exit_price`: Belépési/kilépési ár
   - `size`: Pozíció méret
   - `pnl`: Profit/Loss
   - `strategy_name`: Stratégia neve
   - `agent_status`: Agent döntés (APPROVE/REJECT/DOWNGRADE)
   - `agent_reasoning`: Agent indoklás
   - `risk_reward_ratio`: Risk-reward arány
   - `hold_duration_seconds`: Tartási idő
   - `slippage`, `commission`: Költségek
   - `max_favorable_excursion`: Legjobb ár elérése
   - `max_adverse_excursion`: Legrosszabb ár elérése

2. **MarketData**: OHLCV piaci adatok
   - `id`: Primary key
   - `timestamp`: Időpont
   - `symbol`: Szimbólum
   - `open`, `high`, `low`, `close`: OHLC árak
   - `volume`: Volumen
   - `vwap`: Volume-weighted average price
   - `bid`, `ask`: Bid/Ask árak
   - `spread`: Spread (ask - bid)

3. **AccountSnapshot**: Számla pillanatképek
   - `id`: Primary key
   - `timestamp`: Időpont
   - `equity`: Számla equity
   - `cash`: Készpénz
   - `margin_used`: Használt margin
   - `daily_pnl`: Napi P&L
   - `open_positions`: Nyitott pozíciók száma

4. **AgentDecision**: Agent döntések
   - `id`: Primary key
   - `timestamp`: Időpont
   - `signal_id`: Signal ID
   - `status`: APPROVE/REJECT/DOWNGRADE
   - `reasoning`: Indoklás
   - `context_summary`: Kontextus összefoglaló
   - `llm_model`: Használt LLM modell
   - `tokens_used`: Felhasznált tokenek
   - `latency_ms`: Késleltetés milliszekundumban

5. **RejectedSignal**: Elutasított jelek
   - `id`: Primary key
   - `timestamp`: Időpont
   - `symbol`: Szimbólum
   - `direction`: LONG vagy SHORT
   - `entry_price`, `stop_loss`, `take_profit`: Árak
   - `size`: Pozíció méret
   - `rejection_reason`: Elutasítás oka
   - `rejection_details`: Részletek
   - `hypothetical_pnl`: Hipotetikus P&L (ha végrehajtva lett volna)

#### Indexek:

- `idx_trades_symbol_time`: Trade-ek szimbólum és idő szerint
- `idx_trades_strategy`: Trade-ek stratégia szerint
- `idx_market_data_symbol_time`: Market data szimbólum és idő szerint
- `idx_agent_decisions_timestamp`: Agent döntések idő szerint

#### Használat:

```python
from database.schema import Trade, MarketData, create_tables
from sqlalchemy import create_engine

# Engine létrehozása
engine = create_engine("sqlite:///./data/trading.db")

# Táblák létrehozása
create_tables(engine)
```

### 2. DatabaseManager (`db_manager.py`)

Az adatbázis kapcsolat és session kezelés osztálya.

#### Főbb funkciók:

- SQLite és PostgreSQL támogatás
- Session management context manager-rel
- Health check
- Automatikus tábla létrehozás

#### Használat:

```python
from database.db_manager import DatabaseManager

# Database manager inicializálása
db_manager = DatabaseManager(
    db_path="./data/trading.db",
    db_type="sqlite"
)

# Health check
if not db_manager.health_check():
    raise RuntimeError("Database connection failed")

# Session használata (ajánlott)
with db_manager.get_session() as session:
    # Adatbázis műveletek
    trade = Trade(
        symbol="TSLA",
        direction="LONG",
        entry_price=250.0,
        size=10
    )
    session.add(trade)
    # Commit automatikusan történik

# Vagy közvetlen session
session = db_manager.get_session_direct()
try:
    # Műveletek
    session.commit()
finally:
    session.close()
```

#### Főbb metódusok:

- `get_session()`: Context manager session (ajánlott)
- `get_session_direct()`: Közvetlen session (manuális kezelés)
- `health_check()`: Adatbázis elérhetőség ellenőrzése

## Adatbázis Műveletek Példák

### Trade rögzítése:

```python
from database.schema import Trade
from database.db_manager import DatabaseManager

db_manager = DatabaseManager("./data/trading.db", "sqlite")

with db_manager.get_session() as session:
    trade = Trade(
        timestamp=datetime.utcnow(),
        symbol="TSLA",
        direction="LONG",
        entry_price=250.0,
        exit_price=255.0,
        size=10,
        pnl=50.0,
        strategy_name="mean_reversion",
        agent_status="APPROVE",
        risk_reward_ratio=2.0
    )
    session.add(trade)
```

### Market data rögzítése:

```python
from database.schema import MarketData

with db_manager.get_session() as session:
    market_data = MarketData(
        timestamp=datetime.utcnow(),
        symbol="TSLA",
        open=250.0,
        high=252.0,
        low=249.0,
        close=251.0,
        volume=1000000,
        bid=250.99,
        ask=251.01
    )
    session.add(market_data)
```

### Adatok lekérdezése:

```python
from sqlalchemy import desc
from database.schema import Trade

with db_manager.get_session() as session:
    # Utolsó 10 trade
    recent_trades = session.query(Trade)\
        .order_by(desc(Trade.timestamp))\
        .limit(10)\
        .all()
    
    # Trade-ek szimbólum szerint
    tsla_trades = session.query(Trade)\
        .filter(Trade.symbol == "TSLA")\
        .all()
    
    # Profitábilis trade-ek
    profitable = session.query(Trade)\
        .filter(Trade.pnl > 0)\
        .all()
```

### Agent döntések lekérdezése:

```python
from database.schema import AgentDecision

with db_manager.get_session() as session:
    # Utolsó agent döntések
    decisions = session.query(AgentDecision)\
        .order_by(desc(AgentDecision.timestamp))\
        .limit(20)\
        .all()
    
    # APPROVE döntések
    approved = session.query(AgentDecision)\
        .filter(AgentDecision.status == "APPROVE")\
        .all()
```

## Adatbázis Típusok

### SQLite (alapértelmezett)

```python
db_manager = DatabaseManager(
    db_path="./data/trading.db",
    db_type="sqlite"
)
```

**Előnyök:**
- Nincs külön szerver szükséges
- Könnyű telepítés
- Jó teljesítmény kis adatmennyiséghez

**Hátrányok:**
- Korlátozott egyidejű írások
- Nincs hálózati hozzáférés

### PostgreSQL

```python
db_manager = DatabaseManager(
    db_path="postgresql://user:password@localhost/trading",
    db_type="postgresql"
)
```

**Előnyök:**
- Jobb teljesítmény nagy adatmennyiséghez
- Több egyidejű kapcsolat
- Hálózati hozzáférés

**Hátrányok:**
- Külön szerver szükséges
- Bonyolultabb telepítés

## Migráció és Karbantartás

### Táblák újralétrehozása:

```python
from database.schema import drop_tables, create_tables
from sqlalchemy import create_engine

engine = create_engine("sqlite:///./data/trading.db")

# Figyelem: Ez törli az összes adatot!
drop_tables(engine)
create_tables(engine)
```

### Backup:

```python
import shutil
from pathlib import Path

# SQLite backup (egyszerű másolás)
db_path = Path("./data/trading.db")
backup_path = Path("./backups/trading_backup.db")
shutil.copy(db_path, backup_path)
```

## Teljesítmény Optimalizálás

### Indexek használata:

A séma automatikusan létrehozza az indexeket:
- Trade-ek szimbólum és idő szerint
- Market data szimbólum és idő szerint
- Agent döntések idő szerint

### Batch műveletek:

```python
# Több rekord egyszerre
trades = [Trade(...), Trade(...), Trade(...)]
with db_manager.get_session() as session:
    session.add_all(trades)
```

### Lekérdezés optimalizálás:

```python
# Csak szükséges oszlopok
trades = session.query(Trade.symbol, Trade.pnl)\
    .filter(Trade.timestamp >= start_date)\
    .all()

# Limit használata
recent = session.query(Trade)\
    .order_by(desc(Trade.timestamp))\
    .limit(100)\
    .all()
```

## Hibakezelés

```python
try:
    with db_manager.get_session() as session:
        # Műveletek
        session.add(trade)
except Exception as e:
    logger.error(f"Database error: {e}")
    # Rollback automatikusan történik
```

## Függőségek

- `sqlalchemy>=2.0`: ORM és adatbázis absztrakció
- `sqlite3`: SQLite támogatás (beépített)
- `psycopg2`: PostgreSQL támogatás (opcionális)

## Best Practices

1. **Mindig használj context manager-t** (`get_session()`)
2. **Ne felejtsd el a commit-ot** (context manager automatikusan kezeli)
3. **Használj indexeket** nagy táblákhoz
4. **Regular backup-ok** fontosak
5. **Health check** indítás előtt
6. **Batch műveletek** nagy adatmennyiséghez
