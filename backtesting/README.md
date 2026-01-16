# Backtesting Modul

A Backtesting modul felelős a trading stratégiák történelmi adatokon való teszteléséért.

## Áttekintés

A Backtesting modul egy fő komponensből áll:
- **Backtester**: Backtesting framework stratégia teszteléshez

## Fő Komponens

### Backtester (`backtester.py`)

Backtesting framework stratégia teszteléshez történelmi adatokon.

#### Főbb funkciók:

- **Historical backtesting**: Stratégia tesztelése történelmi adatokon
- **Commission & slippage**: Költségek és slippage modellezése
- **Performance metrics**: Teljesítmény metrikák számítása
- **Equity curve**: Equity görbe generálása
- **Trade analysis**: Trade-ek részletes elemzése

#### Használat:

```python
from backtesting.backtester import Backtester
from strategy.mean_reversion_strategy import MeanReversionStrategy

# Stratégia inicializálása
strategy = MeanReversionStrategy(
    symbols=["TSLA"],
    rsi_period=14,
    rsi_oversold=30.0,
    rsi_overbought=70.0
)

# Backtester inicializálása
backtester = Backtester(
    strategy=strategy,
    initial_capital=100000,
    commission_per_trade=1.0,
    slippage_bps=5.0,  # 0.05%
    max_position_size_pct=10.0
)

# Történelmi adatok előkészítése
historical_data = {
    "TSLA": [
        {"timestamp": datetime(2024, 1, 1), "open": 250.0, "high": 252.0, "low": 248.0, "close": 251.0, "volume": 1000000},
        # ... több bár
    ]
}

# Backtest futtatása
result = backtester.run_backtest(
    historical_data=historical_data,
    start_date=datetime(2024, 1, 1),
    end_date=datetime(2024, 12, 31)
)

# Eredmények
print(f"Total trades: {result.total_trades}")
print(f"Win rate: {result.win_rate:.1%}")
print(f"Total P&L: ${result.total_pnl:,.2f}")
print(f"Sharpe ratio: {result.sharpe_ratio:.2f}")
print(f"Max drawdown: {result.max_drawdown_pct:.1%}")
```

#### BacktestResult:

```python
@dataclass
class BacktestResult:
    total_trades: int
    winning_trades: int
    losing_trades: int
    win_rate: float
    total_pnl: float
    total_commission: float
    total_slippage: float
    max_drawdown: float
    max_drawdown_pct: float
    sharpe_ratio: float
    profit_factor: float
    avg_win: float
    avg_loss: float
    largest_win: float
    largest_loss: float
    trades: List[TradeResult]
    equity_curve: List[Dict[str, Any]]
```

#### TradeResult:

```python
@dataclass
class TradeResult:
    symbol: str
    entry_time: datetime
    exit_time: datetime
    direction: str
    entry_price: float
    exit_price: float
    size: int
    pnl: float
    commission: float
    slippage: float
    hold_duration: timedelta
    exit_reason: str  # STOP_LOSS, TAKE_PROFIT, TIME_BASED, SIGNAL
```

#### Teljesítmény metrikák:

- **Win Rate**: Nyertes trade-ek aránya
- **Total P&L**: Összes profit/loss
- **Sharpe Ratio**: Risk-adjusted return
- **Max Drawdown**: Maximum csökkenés
- **Profit Factor**: Profit/loss arány
- **Average Win/Loss**: Átlagos nyereség/veszteség

#### Használat példa:

```python
from examples.run_backtest import run_backtest_example

# Backtest futtatása
run_backtest_example()
```

## Best Practices

1. **Sufficient data**: Használj elég történelmi adatot (minimum 100 trade)
2. **Realistic costs**: Állíts be reális commission és slippage értékeket
3. **Multiple timeframes**: Teszteld különböző időkereteken
4. **Out-of-sample testing**: Válaszd szét train/test adatokat
5. **Walk-forward analysis**: Walk-forward optimalizálás

## Függőségek

- `pandas>=2.0`: Adatkezelés
- `numpy>=1.24`: Numerikus számítások
