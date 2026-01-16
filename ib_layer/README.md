# IB Layer Modul

Az IB Layer modul felelős az Interactive Brokers API-val való kommunikációért, rendelések végrehajtásáért, pozíciók kezeléséért és adatok rögzítéséért.

## Áttekintés

Az IB Layer modul négy fő komponensből áll:
- **IBClient**: IB API kapcsolat és piaci adatok
- **OrderManager**: Rendelések végrehajtása és követése
- **PositionManager**: Nyitott pozíciók kezelése
- **DataRecorder**: Adatok rögzítése az adatbázisba

## Fő Komponensek

### 1. IBClient (`ib_client.py`)

Az Interactive Brokers API wrapper osztály, amely kezeli a kapcsolatot, újracsatlakozást, piaci adatokat és számla információkat.

#### Főbb funkciók:

- **Kapcsolat kezelés**: Csatlakozás, újracsatlakozás exponenciális backoff-fal
- **Heartbeat monitoring**: Kapcsolat állapot ellenőrzése
- **Market data**: Valós idejű piaci adatok lekérése
- **Historical data**: Történelmi OHLCV adatok
- **Account state**: Számla állapot lekérése
- **Mock mode**: Tesztelés IB nélkül

#### Használat:

```python
from ib_layer.ib_client import IBClient

# IB Client inicializálása
ib_client = IBClient(
    host="127.0.0.1",
    port=7497,  # 7497 paper, 7496 live
    client_id=1,
    paper_trading=True
)

# Kapcsolódás
if await ib_client.connect():
    print("Connected to IB")
    
    # Számla állapot
    account_state = await ib_client.get_account_state()
    print(f"Equity: ${account_state['equity']}")
    
    # Piaci adatok
    market_state = await ib_client.get_market_state("TSLA")
    print(f"TSLA price: ${market_state['price']}")
    
    # Történelmi adatok
    historical = await ib_client.get_historical_data(
        symbol="TSLA",
        duration="5 D",
        bar_size="5 mins"
    )
    
    # Kapcsolat bontása
    await ib_client.disconnect()
```

#### Főbb metódusok:

- `connect()`: Csatlakozás IB-hez
- `disconnect()`: Kapcsolat bontása
- `reconnect()`: Újracsatlakozás exponenciális backoff-fal
- `is_connected()`: Kapcsolat állapot ellenőrzése
- `get_account_state()`: Számla állapot lekérése
- `get_market_state(symbol)`: Piaci adatok lekérése
- `get_historical_data()`: Történelmi adatok lekérése
- `subscribe_market_data()`: Valós idejű piaci adatok feliratkozás

#### Kapcsolat állapotok:

- `DISCONNECTED`: Nincs kapcsolat
- `CONNECTING`: Csatlakozás folyamatban
- `CONNECTED`: Csatlakozva
- `RECONNECTING`: Újracsatlakozás folyamatban
- `ERROR`: Hiba állapot

#### Újracsatlakozás:

Az IBClient automatikusan újracsatlakozik exponenciális backoff-fal:
- 1. próbálkozás: 2 másodperc várakozás
- 2. próbálkozás: 4 másodperc várakozás
- 3. próbálkozás: 8 másodperc várakozás
- Maximum 5 próbálkozás

### 2. OrderManager (`order_manager.py`)

A rendelések végrehajtását és követését kezeli.

#### Főbb funkciók:

- **Market orders**: Azonnali végrehajtás
- **Limit orders**: Limit áron végrehajtás
- **Bracket orders**: Entry + Stop Loss + Take Profit együtt
- **Order tracking**: Aktív rendelések követése
- **Order status**: Rendelés státusz ellenőrzése

#### Használat:

```python
from ib_layer.order_manager import OrderManager

# Order Manager inicializálása
order_manager = OrderManager(ib_client)

# Market order
result = await order_manager.place_market_order(
    symbol="TSLA",
    quantity=10,
    action="BUY"
)

if result.success:
    print(f"Order placed: {result.order_id}")

# Bracket order (ajánlott)
result = await order_manager.place_bracket_order(
    symbol="TSLA",
    quantity=10,
    entry_price=250.0,
    stop_loss=245.0,
    take_profit=260.0,
    action="BUY"
)

# Rendelés státusz ellenőrzése
status = await order_manager.get_order_status(result.order_id)
```

#### Order típusok:

- **MarketOrder**: Azonnali végrehajtás piaci áron
- **LimitOrder**: Limit áron végrehajtás
- **BracketOrder**: Entry + Stop Loss + Take Profit együtt (ajánlott)

#### Order státuszok:

- `PENDING`: Függőben
- `SUBMITTED`: Elküldve
- `FILLED`: Végrehajtva
- `PARTIALLY_FILLED`: Részben végrehajtva
- `CANCELLED`: Törölve
- `REJECTED`: Elutasítva

#### Bracket Order:

A bracket order egy speciális rendelés típus, amely három rendelést tartalmaz:
1. **Entry order**: Belépési rendelés (limit vagy market)
2. **Stop loss order**: Stop loss rendelés (automatikusan aktiválódik)
3. **Take profit order**: Take profit rendelés (automatikusan aktiválódik)

**Előnyök:**
- Automatikus stop loss és take profit kezelés
- IB szinten kezelt, nem kell manuálisan követni
- Megbízhatóbb mint manuális kezelés

### 3. PositionManager (`position_manager.py`)

A nyitott pozíciók kezelését és követését végzi.

#### Főbb funkciók:

- **Pozíció követés**: Nyitott pozíciók nyilvántartása
- **Stop loss/take profit**: Automatikus ellenőrzés
- **P&L számítás**: Realizált és realizálatlan P&L
- **Pozíció frissítés**: IB-ből származó pozíciók szinkronizálása

#### Használat:

```python
from ib_layer.position_manager import PositionManager

# Position Manager inicializálása
position_manager = PositionManager(ib_client, data_recorder)

# Pozíció hozzáadása
await position_manager.add_position(
    symbol="TSLA",
    size=10,  # Pozitív = long, negatív = short
    entry_price=250.0,
    stop_loss=245.0,
    take_profit=260.0,
    trade_id=123
)

# Pozíciók frissítése IB-ből
await position_manager.update_positions()

# Pozíciók lekérése
positions = position_manager.get_positions()
for symbol, position in positions.items():
    print(f"{symbol}: {position.size} @ {position.current_price}")
    print(f"  P&L: ${position.unrealized_pnl}")

# Stop loss/take profit ellenőrzés
market_data = {"TSLA": {"price": 255.0}}
await position_manager.check_stop_losses_and_targets(market_data)
```

#### Position osztály:

```python
@dataclass
class Position:
    symbol: str
    size: int  # Pozitív = long, negatív = short
    entry_price: float
    current_price: float
    stop_loss: Optional[float]
    take_profit: Optional[float]
    unrealized_pnl: float
    entry_time: Optional[datetime]
    max_favorable_excursion: Optional[float]  # Legjobb ár
    max_adverse_excursion: Optional[float]   # Legrosszabb ár
```

#### Főbb metódusok:

- `add_position()`: Új pozíció hozzáadása
- `update_positions()`: Pozíciók frissítése IB-ből
- `get_positions()`: Összes pozíció lekérése
- `get_position(symbol)`: Egy pozíció lekérése
- `check_stop_losses_and_targets()`: Stop loss/take profit ellenőrzés
- `get_total_exposure()`: Összes pozíció értéke
- `get_portfolio_pnl()`: Összes realizálatlan P&L

### 4. DataRecorder (`data_recorder.py`)

Az összes trading adat rögzítését végzi az adatbázisba.

#### Főbb funkciók:

- **Trade rögzítés**: Végrehajtott trade-ek mentése
- **Market data rögzítés**: OHLCV adatok mentése
- **Account snapshot**: Számla pillanatképek
- **Agent decisions**: Agent döntések mentése
- **Rejected signals**: Elutasított jelek mentése

#### Használat:

```python
from ib_layer.data_recorder import DataRecorder

# Data Recorder inicializálása
data_recorder = DataRecorder(db_manager)

# Trade rögzítése
trade_id = data_recorder.record_trade(
    symbol="TSLA",
    direction="LONG",
    entry_price=250.0,
    size=10,
    strategy_name="mean_reversion",
    agent_status="APPROVE",
    agent_reasoning="Good entry point",
    risk_reward_ratio=2.0
)

# Trade kilépés frissítése
data_recorder.update_trade_exit(
    trade_id=trade_id,
    exit_price=255.0,
    pnl=50.0,
    exit_reason="TAKE_PROFIT"
)

# Market data rögzítése
data_recorder.record_market_data(
    symbol="TSLA",
    open_price=250.0,
    high=252.0,
    low=249.0,
    close=251.0,
    volume=1000000,
    bid=250.99,
    ask=251.01
)

# Account snapshot
data_recorder.record_account_snapshot(
    equity=100000.0,
    cash=50000.0,
    margin_used=50000.0,
    daily_pnl=100.0,
    open_positions=2
)

# Agent decision rögzítése
data_recorder.record_agent_decision(
    signal_id="TSLA_2024-01-01T10:00:00",
    status="APPROVE",
    reasoning="Strong signal",
    llm_model="gpt-4",
    tokens_used=500,
    latency_ms=1200
)

# Elutasított jel rögzítése
data_recorder.record_rejected_signal(
    symbol="TSLA",
    direction="LONG",
    entry_price=250.0,
    stop_loss=245.0,
    take_profit=260.0,
    size=10,
    rejection_reason="RISK_LIMIT",
    rejection_details="Position size too large"
)
```

#### Főbb metódusok:

- `record_trade()`: Trade belépés rögzítése
- `update_trade_exit()`: Trade kilépés frissítése
- `record_market_data()`: Piaci adatok rögzítése
- `record_account_snapshot()`: Számla pillanatkép
- `record_agent_decision()`: Agent döntés rögzítése
- `record_rejected_signal()`: Elutasított jel rögzítése

## Mock Mode

Ha az `ib_insync` nincs telepítve, a modul mock módban működik:

- **IBClient**: Szimulált kapcsolat és adatok
- **OrderManager**: Szimulált rendelések
- **PositionManager**: Memóriában tárolt pozíciók
- **DataRecorder**: Valós adatbázis műveletek (működik)

Ez hasznos teszteléshez IB kapcsolat nélkül.

## Hibakezelés

### Kapcsolat hibák:

```python
# Újracsatlakozás automatikus
if not ib_client.is_connected():
    await ib_client.reconnect()
```

### Rendelés hibák:

```python
result = await order_manager.place_bracket_order(...)
if not result.success:
    logger.error(f"Order failed: {result.error}")
    # Retry logika vagy fallback
```

### Pozíció hibák:

```python
try:
    await position_manager.update_positions()
except Exception as e:
    logger.error(f"Failed to update positions: {e}")
    # Fallback vagy újrapróbálkozás
```

## Best Practices

1. **Mindig használj bracket order-t**: Automatikus stop loss/take profit
2. **Pozíciók frissítése**: Rendszeresen frissítsd a pozíciókat IB-ből
3. **Adatok rögzítése**: Minden trade-et és market data-t rögzíts
4. **Hibakezelés**: Mindig kezeld a hibákat és újracsatlakozást
5. **Mock mode tesztelés**: Teszteld mock módban IB nélkül

## Függőségek

- `ib_insync>=0.9.86`: Interactive Brokers API wrapper
- `asyncio`: Aszinkron műveletek (beépített)
- `loguru`: Logging

## Konfiguráció

```yaml
ib:
  host: 127.0.0.1
  port: 4002  # Paper: 4002 (TWS), 7497 (Gateway)
  client_id: 1
```

## Portok

- **Paper Trading TWS**: 7497 (alapértelmezett)
- **Paper Trading Gateway**: 7497
- **Live Trading TWS**: 7496
- **Live Trading Gateway**: 7496

## Tippek

1. **TWS/Gateway beállítás**: Engedélyezd az API kapcsolatokat a TWS/Gateway beállításaiban
2. **Client ID**: Minden kapcsolatnak egyedi client ID-ja kell
3. **Paper trading**: Mindig teszteld paper trading módban először
4. **Market data**: Bizonyos market data előfizetés szükséges lehet
5. **Rate limiting**: IB rate limit-eket tartsd be
