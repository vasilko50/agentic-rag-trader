# Strategy Modul

A Strategy modul felelős a trading jelek generálásáért technikai mutatók alapján.

## Áttekintés

A Strategy modul négy fő komponensből áll:
- **BaseStrategy**: Absztrakt alaposztály minden stratégia számára
- **MeanReversionStrategy**: Mean reversion stratégia implementáció
- **Indicators**: Technikai mutatók számítási függvények
- **Signal**: Trading jel adatstruktúra

## Fő Komponensek

### 1. BaseStrategy (`base_strategy.py`)

Absztrakt alaposztály, amelyet minden trading stratégia örököl.

#### Főbb metódusok:

- `generate_signal()`: Trading jel generálása (absztrakt, implementálni kell)
- `should_exit_position()`: Pozíció kilépés ellenőrzése
- `get_position_size()`: Pozíció méret számítása
- `get_required_historical_bars()`: Szükséges történelmi bárok száma

#### Használat:

```python
from strategy.base_strategy import BaseStrategy
from strategy.signal import Signal

class MyStrategy(BaseStrategy):
    def generate_signal(
        self,
        symbol: str,
        market_data: Dict[str, Any],
        account_state: Dict[str, Any],
        historical_data: Optional[list] = None
    ) -> Optional[Signal]:
        # Implementáld a jel generálás logikát
        if conditions_met:
            return Signal(...)
        return None
```

### 2. MeanReversionStrategy (`mean_reversion_strategy.py`)

Mean reversion stratégia implementáció RSI és Bollinger Bands alapján.

#### Entry feltételek:

- **LONG**: 
  - RSI < oversold threshold (alapértelmezett: 30)
  - Ár érinti az alsó Bollinger Band-ot
- **SHORT**:
  - RSI > overbought threshold (alapértelmezett: 70)
  - Ár érinti a felső Bollinger Band-ot

#### Exit feltételek:

- **Stop Loss**: 2x ATR az entry-től
- **Take Profit**: 2:1 risk-reward arány

#### Használat:

```python
from strategy.mean_reversion_strategy import MeanReversionStrategy

# Stratégia inicializálása
strategy = MeanReversionStrategy(
    symbols=["TSLA", "NVDA"],
    rsi_period=14,
    rsi_oversold=30.0,
    rsi_overbought=70.0,
    bb_period=20,
    bb_std=2.0,
    atr_period=14,
    risk_reward_ratio=2.0,
    risk_pct=1.0,
    max_position_size_pct=5.0
)

# Jel generálása
signal = strategy.generate_signal(
    symbol="TSLA",
    market_data={
        "price": 250.0,
        "volume": 1000000
    },
    account_state={
        "equity": 100000,
        "positions": {}
    },
    historical_data=[
        {"close": 250.0, "high": 252.0, "low": 248.0, "volume": 1000000},
        # ... több bár
    ]
)

if signal:
    print(f"Signal: {signal.direction} @ {signal.entry_price}")
    print(f"Stop Loss: {signal.stop_loss}")
    print(f"Take Profit: {signal.take_profit}")
```

#### Paraméterek:

- `rsi_period`: RSI számítási periódus (alapértelmezett: 14)
- `rsi_oversold`: RSI oversold küszöb (alapértelmezett: 30.0)
- `rsi_overbought`: RSI overbought küszöb (alapértelmezett: 70.0)
- `bb_period`: Bollinger Bands periódus (alapértelmezett: 20)
- `bb_std`: Bollinger Bands standard deviáció (alapértelmezett: 2.0)
- `atr_period`: ATR periódus (alapértelmezett: 14)
- `risk_reward_ratio`: Risk-reward arány (alapértelmezett: 2.0)
- `risk_pct`: Kockázat trade-enként % (alapértelmezett: 1.0%)
- `max_position_size_pct`: Maximum pozíció méret % (alapértelmezett: 10.0%)

### 3. Indicators (`indicators.py`)

Technikai mutatók számítási függvények.

#### Elérhető mutatók:

1. **RSI (Relative Strength Index)**
2. **Bollinger Bands**
3. **ATR (Average True Range)**
4. **Moving Average (SMA/EMA)**
5. **MACD**
6. **Stochastic Oscillator**

#### Használat:

```python
from strategy.indicators import (
    calculate_rsi,
    calculate_bollinger_bands,
    calculate_atr,
    calculate_moving_average,
    calculate_macd
)

# Árak listája
closes = [250.0, 251.0, 249.0, 252.0, ...]

# RSI számítása
rsi = calculate_rsi(closes, period=14)
print(f"RSI: {rsi}")

# Bollinger Bands
bb = calculate_bollinger_bands(closes, period=20, num_std=2.0)
if bb:
    upper, middle, lower = bb
    print(f"BB Upper: {upper}, Middle: {middle}, Lower: {lower}")

# ATR számítása
highs = [252.0, 253.0, 250.0, 254.0, ...]
lows = [248.0, 249.0, 247.0, 251.0, ...]
atr = calculate_atr(highs, lows, closes, period=14)
print(f"ATR: {atr}")

# Moving Average
sma = calculate_moving_average(closes, period=20, ma_type="SMA")
ema = calculate_moving_average(closes, period=20, ma_type="EMA")

# MACD
macd_line, signal_line, histogram = calculate_macd(closes)
```

#### RSI:

```python
rsi = calculate_rsi(prices, period=14)
# Visszatérési érték: 0-100
# < 30: Oversold (vásárlási lehetőség)
# > 70: Overbought (eladási lehetőség)
```

#### Bollinger Bands:

```python
bb = calculate_bollinger_bands(prices, period=20, num_std=2.0)
# Visszatérési érték: (upper_band, middle_band, lower_band)
# Ár az alsó sávnál: Vásárlási lehetőség
# Ár a felső sávnál: Eladási lehetőség
```

#### ATR:

```python
atr = calculate_atr(highs, lows, closes, period=14)
# Visszatérési érték: Átlagos true range
# Használható stop loss számításához
```

### 4. Signal (`signal.py`)

Trading jel adatstruktúra.

#### Signal osztály:

```python
@dataclass
class Signal:
    symbol: str
    direction: Literal["LONG", "SHORT"]
    entry_price: float
    stop_loss: float
    take_profit: float
    size: int
    confidence: float  # 0-1
    reason: str
    timestamp: datetime
    strategy_name: str
    risk_reward_ratio: float
    max_loss_dollars: float
    entry_conditions: Dict[str, Any]
    urgency: Literal["LOW", "MEDIUM", "HIGH"] = "MEDIUM"
```

#### Használat:

```python
from strategy.signal import Signal
from datetime import datetime

signal = Signal(
    symbol="TSLA",
    direction="LONG",
    entry_price=250.0,
    stop_loss=245.0,
    take_profit=260.0,
    size=10,
    confidence=0.8,
    reason="RSI oversold, price at lower BB",
    timestamp=datetime.utcnow(),
    strategy_name="mean_reversion",
    risk_reward_ratio=2.0,
    max_loss_dollars=50.0,
    entry_conditions={
        "rsi": 28.5,
        "bb_lower": 248.0,
        "atr": 2.5
    },
    urgency="MEDIUM"
)

# Dictionary konverzió
signal_dict = signal.to_dict()

# Validálás
if signal.validate():
    print("Signal is valid")
```

#### Signal validálás:

```python
if signal.validate():
    # Signal érvényes
    pass
else:
    # Signal érvénytelen (pl. stop loss rossz oldalon)
    pass
```

## Jel Generálás Folyamat

```
┌─────────────────────────────────────┐
│  Historical Data Received           │
└──────────────┬──────────────────────┘
               │
┌──────────────▼──────────────────────┐
│  Calculate Indicators                │
│  - RSI                               │
│  - Bollinger Bands                   │
│  - ATR                               │
└──────────────┬──────────────────────┘
               │
┌──────────────▼──────────────────────┐
│  Check Entry Conditions              │
│  - RSI oversold/overbought?          │
│  - Price at BB?                      │
└──────────────┬──────────────────────┘
               │
┌──────────────▼──────────────────────┐
│  Calculate Position Size             │
│  - Based on risk %                   │
│  - Based on max position size %      │
└──────────────┬──────────────────────┘
               │
┌──────────────▼──────────────────────┐
│  Calculate Stop Loss & Take Profit   │
│  - Stop: 2x ATR                      │
│  - Take Profit: 2:1 risk-reward      │
└──────────────┬──────────────────────┘
               │
┌──────────────▼──────────────────────┐
│  Create Signal                       │
└─────────────────────────────────────┘
```

## Új Stratégia Létrehozása

```python
from strategy.base_strategy import BaseStrategy
from strategy.signal import Signal
from strategy.indicators import calculate_rsi, calculate_macd
from datetime import datetime

class MyCustomStrategy(BaseStrategy):
    def __init__(self, symbols: list[str], **kwargs):
        super().__init__("my_custom_strategy", symbols)
        self.rsi_period = kwargs.get("rsi_period", 14)
        self.macd_fast = kwargs.get("macd_fast", 12)
        self.macd_slow = kwargs.get("macd_slow", 26)
    
    def generate_signal(
        self,
        symbol: str,
        market_data: Dict[str, Any],
        account_state: Dict[str, Any],
        historical_data: Optional[list] = None
    ) -> Optional[Signal]:
        if not historical_data or len(historical_data) < 50:
            return None
        
        closes = [bar.get("close", 0) for bar in historical_data]
        current_price = closes[-1]
        
        # Számítsd ki a mutatókat
        rsi = calculate_rsi(closes, self.rsi_period)
        macd_line, signal_line, histogram = calculate_macd(closes)
        
        # Entry feltételek
        if rsi and rsi < 30 and macd_line and signal_line:
            if macd_line > signal_line:  # MACD crossover
                # Számítsd ki a pozíció méretet
                size = self.get_position_size(
                    symbol=symbol,
                    entry_price=current_price,
                    stop_loss=current_price * 0.95,  # 5% stop
                    account_equity=account_state.get("equity", 100000),
                    risk_pct=1.0
                )
                
                # Hozd létre a jelet
                return Signal(
                    symbol=symbol,
                    direction="LONG",
                    entry_price=current_price,
                    stop_loss=current_price * 0.95,
                    take_profit=current_price * 1.10,  # 2:1 risk-reward
                    size=size,
                    confidence=0.7,
                    reason=f"RSI oversold ({rsi:.1f}), MACD bullish crossover",
                    timestamp=datetime.utcnow(),
                    strategy_name=self.name,
                    risk_reward_ratio=2.0,
                    max_loss_dollars=size * (current_price - current_price * 0.95),
                    entry_conditions={
                        "rsi": rsi,
                        "macd_line": macd_line,
                        "signal_line": signal_line
                    }
                )
        
        return None
```

## Best Practices

1. **Determinisztikus**: Ugyanaz az input = ugyanaz az output
2. **Backtestable**: Tiszta függvények, nincs LLM hívás
3. **Validálás**: Mindig validáld a jeleket a `validate()` metódussal
4. **Pozíció méret**: Használd a `get_position_size()` metódust
5. **Történelmi adatok**: Ellenőrizd, hogy van-e elég adat a mutatókhoz
6. **Hibakezelés**: Kezeld a None értékeket (pl. ha nincs elég adat)

## Konfiguráció Példa

```yaml
strategy:
  active: mean_reversion
  symbols: ["TSLA", "NVDA"]
  timeframe: "5min"
  rsi_oversold: 30.0
  rsi_overbought: 70.0
  rsi_period: 14
  bb_period: 20
  bb_std: 2.0
  atr_period: 14
  risk_reward_ratio: 2.0
  risk_pct: 1.0
```

## Függőségek

- `numpy`: Numerikus számítások
- `pandas`: Adatkezelés (opcionális)
- `datetime`: Időkezelés

## Hibakezelés

```python
try:
    signal = strategy.generate_signal(...)
    if signal and signal.validate():
        # Jel érvényes
        pass
except Exception as e:
    logger.error(f"Error generating signal: {e}")
    signal = None
```
