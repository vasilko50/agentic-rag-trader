"""Hand-made daily bars through the installed NautilusTrader: what do the
order types really do? Test helper."""
from __future__ import annotations

import pandas as pd
from nautilus_trader.backtest.engine import BacktestEngine, BacktestEngineConfig
from nautilus_trader.config import LoggingConfig
from nautilus_trader.model.currencies import USD
from nautilus_trader.model.data import Bar, BarType
from nautilus_trader.model.enums import AccountType, AssetClass, OmsType
from nautilus_trader.model.identifiers import InstrumentId, Symbol, Venue
from nautilus_trader.model.instruments import FuturesContract
from nautilus_trader.model.objects import Money, Price, Quantity


def contract(symbol: str = "TST", multiplier: int = 10) -> FuturesContract:
    return FuturesContract(
        instrument_id=InstrumentId(Symbol(symbol), Venue("GLBX")), raw_symbol=Symbol(symbol),
        asset_class=AssetClass.COMMODITY, currency=USD, price_precision=2, price_increment=Price(0.01, 2),
        multiplier=Quantity.from_int(multiplier), lot_size=Quantity.from_int(1), underlying=symbol,
        activation_ns=0, expiration_ns=pd.Timestamp("2099-12-31", tz="UTC").value, ts_event=0, ts_init=0)


def bar_type(instrument) -> BarType:
    return BarType.from_str(f"{instrument.id}-1-DAY-LAST-EXTERNAL")


def make_bars(instrument, rows, start: str = "2024-01-02") -> list[Bar]:
    """``rows``: (open, high, low, close); one bar per weekday."""
    days = pd.bdate_range(start, periods=len(rows), tz="UTC")
    return [Bar(bar_type(instrument), *(Price(float(x), 2) for x in r), Quantity.from_int(10_000), d.value, d.value)
            for d, r in zip(days, rows)]


def run(strategies, instrument, bars, capital: float = 1_000_000.0, actors=(), latency_ns: int = 0):
    from nautilus_trader.backtest.models import LatencyModel
    engine = BacktestEngine(config=BacktestEngineConfig(
        trader_id="TEST-001", logging=LoggingConfig(log_level="OFF", bypass_logging=True)))
    engine.add_venue(venue=Venue("GLBX"), oms_type=OmsType.NETTING, account_type=AccountType.MARGIN,
                     base_currency=USD, starting_balances=[Money(capital, USD)],
                     latency_model=LatencyModel(base_latency_nanos=latency_ns) if latency_ns else None)
    engine.add_instrument(instrument)
    engine.add_data(bars)
    for a in actors:
        engine.add_actor(a)
    for s in strategies:
        engine.add_strategy(s)
    engine.run()
    return engine
