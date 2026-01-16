# Risk Engine Modul

A Risk Engine modul felelős a kockázatkezelésért és a hard risk limit-ek betartatásáért. Ez a rendszer legfontosabb biztonsági rétege.

## Áttekintés

A Risk Engine modul három fő komponensből áll:
- **RiskLimits**: Kockázati limit-ek konfigurációja
- **RiskChecker**: Trading jelek validálása kockázati limit-ek ellen
- **CircuitBreaker**: Vészleállítás mechanizmus rendellenes feltételek esetén

## Fő Komponensek

### 1. RiskLimits (`risk_limits.py`)

A kockázati limit-ek konfiguráció osztálya. Ezek **hard limit-ek**, amelyeket **soha nem lehet felülírni** LLM-mel vagy külső konfigurációval.

#### Főbb limit-ek:

- **Veszteségi limit-ek**:
  - `MAX_DAILY_LOSS_PCT`: Maximum napi veszteség % (alapértelmezett: 2.0%)
  - `MAX_WEEKLY_LOSS_PCT`: Maximum heti veszteség % (alapértelmezett: 5.0%)

- **Pozíció limit-ek**:
  - `MAX_POSITION_SIZE_PCT`: Maximum pozíció méret % számla equity-ből (alapértelmezett: 10.0%)
  - `MAX_OPEN_POSITIONS`: Maximum nyitott pozíciók száma (alapértelmezett: 5)
  - `MAX_LEVERAGE`: Maximum leverage (alapértelmezett: 2.0)
  - `MIN_ACCOUNT_EQUITY`: Minimum számla equity USD-ben (alapértelmezett: $10,000)
  - `MAX_CORRELATED_POSITIONS`: Maximum korrelált pozíciók (alapértelmezett: 3)

- **Trade limit-ek**:
  - `MAX_RISK_PER_TRADE_PCT`: Maximum kockázat trade-enként % (alapértelmezett: 1.0%)
  - `MIN_RISK_REWARD_RATIO`: Minimum risk-reward arány (alapértelmezett: 2.0)

- **Trading hours**:
  - `TRADING_HOURS_START`: Trading kezdés (alapértelmezett: "09:35")
  - `TRADING_HOURS_END`: Trading vége (alapértelmezett: "15:55")
  - `TRADING_HOURS_TIMEZONE`: Időzóna (alapértelmezett: "America/New_York")

- **Blackout days**: Nincs trading ezeken a napokon
- **News event days**: Csökkentett pozíció méret ezeken a napokon

#### Használat:

```python
from risk_engine.risk_limits import RiskLimits
from orchestrator.config import RiskConfig, Config

# Konfigurációból
config = Config.load_from_file()
risk_limits = RiskLimits.from_config(config.risk)

# Vagy közvetlenül
risk_limits = RiskLimits(
    MAX_DAILY_LOSS_PCT=2.0,
    MAX_POSITION_SIZE_PCT=5.0,
    MAX_OPEN_POSITIONS=5
)
```

### 2. RiskChecker (`risk_checker.py`)

A trading jelek validálását végzi a kockázati limit-ek ellen. **Minden ellenőrzés szinkron és gyors (<10ms)**.

#### Főbb ellenőrzések:

1. **Trading hours**: Trading órák ellenőrzése
2. **Blackout days**: Blackout napok ellenőrzése
3. **Account health**: Számla állapot ellenőrzése
4. **Daily loss limit**: Napi veszteségi limit ellenőrzése
5. **Weekly loss limit**: Heti veszteségi limit ellenőrzése
6. **Open positions count**: Nyitott pozíciók száma ellenőrzése
7. **Position size**: Pozíció méret ellenőrzése
8. **Risk-reward ratio**: Risk-reward arány ellenőrzése
9. **Risk per trade**: Trade-enkénti kockázat ellenőrzése
10. **Leverage**: Leverage ellenőrzése

#### Használat:

```python
from risk_engine.risk_checker import RiskChecker
from risk_engine.risk_limits import RiskLimits

# Risk Checker inicializálása
risk_limits = RiskLimits.from_config(config.risk)
risk_checker = RiskChecker(risk_limits)

# Napi veszteségi limit ellenőrzés
result = risk_checker.check_daily_loss_limit(
    account_equity=100000,
    daily_pnl=-1500  # Negatív = veszteség
)

if not result.is_valid:
    print(f"Daily loss limit hit: {result.reason}")

# Jel validálása (fő metódus)
signal = {
    "symbol": "TSLA",
    "direction": "LONG",
    "entry_price": 250.0,
    "stop_loss": 245.0,
    "take_profit": 260.0,
    "size": 10
}

account_state = {
    "equity": 100000,
    "daily_pnl": 0,
    "weekly_pnl": 0,
    "cash": 100000,
    "margin_used": 0,
    "positions": {}
}

result = risk_checker.validate_signal(signal, account_state)

if result.is_valid:
    print("Signal passed risk checks")
    if result.warnings:
        print(f"Warnings: {result.warnings}")
else:
    print(f"Signal rejected: {result.reason}")
```

#### Egyedi ellenőrzések:

```python
# Trading hours ellenőrzés
result = risk_checker.check_trading_hours()
if not result.is_valid:
    print(f"Outside trading hours: {result.reason}")

# Pozíció méret ellenőrzés
result = risk_checker.check_position_size(
    symbol="TSLA",
    size=10,
    price=250.0,
    account_equity=100000,
    current_positions={}
)

# Leverage ellenőrzés
result = risk_checker.check_leverage(
    account_equity=100000,
    total_position_value=150000  # 1.5x leverage
)

# Risk-reward ratio ellenőrzés
result = risk_checker.check_risk_reward_ratio(
    entry_price=250.0,
    stop_loss=245.0,
    take_profit=260.0,
    direction="LONG"
)
```

#### RiskCheckResult:

```python
@dataclass
class RiskCheckResult:
    is_valid: bool  # True ha minden ellenőrzés sikeres
    reason: str = ""  # Elutasítás oka
    warnings: List[str] = []  # Figyelmeztetések
```

### 3. CircuitBreaker (`circuit_breaker.py`)

Vészleállítás mechanizmus, amely rendellenes feltételek esetén automatikusan leállítja a trading-et.

#### Trigger feltételek:

1. **Consecutive losses**: 3 egymás utáni veszteség
2. **Losses in last 10 trades**: 5 veszteség az utolsó 10 trade-ből
3. **High order rejection rate**: >50% elutasítás az utolsó órában
4. **Connection instability**: >3 kapcsolat megszakítás 10 perc alatt
5. **Manual override**: Manuális leállítás

#### Használat:

```python
from risk_engine.circuit_breaker import CircuitBreaker

# Circuit Breaker inicializálása
circuit_breaker = CircuitBreaker(
    state_file=Path("data/circuit_breaker_state.json"),
    max_consecutive_losses=3,
    max_losses_in_10=5,
    max_rejection_rate=0.5,
    max_disconnects=3
)

# Trade rögzítése
circuit_breaker.record_trade(pnl=-100.0)  # Veszteség

# Rendelés elutasítás rögzítése
circuit_breaker.record_order_rejection()

# Kapcsolat megszakítás rögzítése
circuit_breaker.record_disconnect()

# Leállítás ellenőrzése
if circuit_breaker.should_halt(account_state):
    print("Circuit breaker triggered!")
    # Trading leállítása

# Manuális leállítás
circuit_breaker.set_manual_override(
    halted=True,
    reason="Market volatility too high"
)

# Állapot lekérése
status = circuit_breaker.get_status()
print(f"Halted: {status['is_halted']}")
print(f"Reason: {status['halt_reason']}")
print(f"Consecutive losses: {status['consecutive_losses']}")

# Reset (manuális)
circuit_breaker.reset()
```

#### Circuit Breaker State:

A circuit breaker állapota perzisztálva van JSON fájlba (`data/circuit_breaker_state.json`), így a rendszer újraindítása után is megmarad.

#### Főbb metódusok:

- `record_trade(pnl)`: Trade P&L rögzítése
- `record_order_rejection()`: Rendelés elutasítás rögzítése
- `record_disconnect()`: Kapcsolat megszakítás rögzítése
- `should_halt(account_state)`: Leállítás szükségességének ellenőrzése
- `set_manual_override(halted, reason)`: Manuális leállítás/folytatás
- `reset()`: Circuit breaker reset (manuális)
- `get_status()`: Jelenlegi állapot lekérése

## Risk Check Folyamat

```
┌─────────────────────────────────────┐
│  Signal Received                    │
└──────────────┬──────────────────────┘
               │
┌──────────────▼──────────────────────┐
│  1. Trading Hours Check             │
└──────────────┬──────────────────────┘
               │
┌──────────────▼──────────────────────┐
│  2. Blackout Days Check             │
└──────────────┬──────────────────────┘
               │
┌──────────────▼──────────────────────┐
│  3. Account Health Check            │
└──────────────┬──────────────────────┘
               │
┌──────────────▼──────────────────────┐
│  4. Daily/Weekly Loss Limits        │
└──────────────┬──────────────────────┘
               │
┌──────────────▼──────────────────────┐
│  5. Position Count Check            │
└──────────────┬──────────────────────┘
               │
┌──────────────▼──────────────────────┐
│  6. Position Size Check             │
└──────────────┬──────────────────────┘
               │
┌──────────────▼──────────────────────┐
│  7. Risk-Reward Ratio Check         │
└──────────────┬──────────────────────┘
               │
┌──────────────▼──────────────────────┐
│  8. Risk Per Trade Check            │
└──────────────┬──────────────────────┘
               │
┌──────────────▼──────────────────────┐
│  9. Leverage Check                  │
└──────────────┬──────────────────────┘
               │
┌──────────────▼──────────────────────┐
│  Signal Valid / Invalid             │
└─────────────────────────────────────┘
```

## Konfiguráció Példa

```yaml
risk:
  max_daily_loss_pct: 2.0
  max_weekly_loss_pct: 5.0
  max_position_size_pct: 5.0
  max_open_positions: 5
  max_leverage: 3.0
  min_account_equity: 10000
  max_correlated_positions: 3
  max_risk_per_trade_pct: 1.0
  min_risk_reward_ratio: 2.0
  
  trading_hours:
    start: "09:35"
    end: "15:55"
    timezone: "America/New_York"
  
  blackout_days: ["2024-12-25", "2025-01-01"]
  news_event_days: []
  
  position_sizing:
    method: "ATR"
    atr_multiplier: 2.0
    fixed_risk_pct: 1.0
```

## Best Practices

1. **Soha ne módosítsd a hard limit-eket futás közben**: Ezek biztonsági limit-ek
2. **Mindig validáld a jeleket**: Minden jel menjen át a risk checker-en
3. **Circuit breaker figyelése**: Rendszeresen ellenőrizd a circuit breaker állapotát
4. **Trading hours**: Tartsd be a trading órákat
5. **Blackout days**: Ne trade-elj blackout napokon
6. **Position sizing**: Használj konzervatív pozíció méreteket
7. **Risk-reward ratio**: Minimum 2:1 risk-reward arányt tartsd be

## Hibakezelés

### Daily loss limit elérve:

```python
if not risk_checker.check_daily_loss_limit(equity, daily_pnl).is_valid:
    # Trading leállítása
    # Összes pozíció bezárása
    await close_all_positions()
    break
```

### Circuit breaker trigger:

```python
if circuit_breaker.should_halt(account_state):
    # Vészleállítás
    await emergency_shutdown()
    break
```

### Jel elutasítva:

```python
result = risk_checker.validate_signal(signal, account_state)
if not result.is_valid:
    # Jel elutasítva, rögzítés
    data_recorder.record_rejected_signal(
        ...,
        rejection_reason="RISK_LIMIT",
        rejection_details=result.reason
    )
    continue
```

## Teljesítmény

- **Risk checks**: <10ms (szinkron, gyors)
- **Circuit breaker**: <1ms (szinkron, gyors)
- **State persistence**: Aszinkron (nem blokkolja a trading loop-ot)

## Függőségek

- `pytz`: Időzóna kezelés
- `dataclasses`: Adatstruktúrák
- `pathlib`: Fájl kezelés
- `json`: State perzisztencia

## Fontos Megjegyzések

1. **Hard limit-ek**: Ezeket a limit-eket **soha nem lehet felülírni** LLM-mel vagy külső konfigurációval
2. **Fail-safe**: Ha bármi hiba történik, a rendszer **biztonságos állapotba** kerül (trading leáll)
3. **Circuit breaker**: Automatikusan aktiválódik rendellenes feltételek esetén
4. **State persistence**: A circuit breaker állapota perzisztálva van, így újraindítás után is megmarad
