"""Standalone test proving DonchianTrendStrategy._portfolio_equity()
actually sums across every venue, not just this instrument's own —
the exact bug a code review caught in _check_notional_caps(): the
notional numerator (self.cache.positions_open(), no filter) was always
portfolio-wide, but the equity denominator came from
self._account_snapshot() (one venue's account only). With N roughly-
equal venues, an intended 4x gross_leverage_cap would effectively bind
at ~4/N x — e.g. ~1.33x across the sandbox's 3 real-venue split
(NYMEX/COMEX/CBOT), far tighter than the 14.5-year backtest (one
pooled account) that calibrated 4x in the first place, making the two
results not comparable until fixed.

Deliberately avoids replicating test_notional_cap_audit.py's full
breakout-timing choreography (forcing a real fill, then a second
breakout) — that's needed to prove the CAP fires, not to prove the
EQUITY SCOPE is correct. This test just starts a strategy bound to one
of two unequal-balance venues and reads _portfolio_equity() directly.

Usage:
    python runners/test_portfolio_equity_scope.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from decimal import Decimal

from nautilus_trader.backtest.engine import BacktestEngine, BacktestEngineConfig
from nautilus_trader.model.currencies import USD
from nautilus_trader.model.data import Bar, BarType
from nautilus_trader.model.enums import AccountType, OmsType
from nautilus_trader.model.identifiers import Venue
from nautilus_trader.model.objects import Money, Price, Quantity
from nautilus_trader.test_kit.providers import TestInstrumentProvider

from nautilus_integration.trend_config import DonchianStrategyConfig
from nautilus_integration.trend_strategy import DonchianTrendStrategy

VENUE_A = "EQSCOPEA"
VENUE_B = "EQSCOPEB"
BALANCE_A = 700_000.0
BALANCE_B = 300_000.0
CB_STATE_PATH = "./data/test_portfolio_equity_scope_cb.json"
AUDIT_DB_PATH = "./data/test_portfolio_equity_scope_audit.db"
START_TS = 1_622_505_600_000_000_000  # 2021-06-01T00:00:00Z


def main() -> int:
    for path in (CB_STATE_PATH, AUDIT_DB_PATH):
        p = Path(path)
        if p.exists():
            p.unlink()

    engine = BacktestEngine(config=BacktestEngineConfig(trader_id="EQSCOPETEST-001"))
    for venue_name, balance in [(VENUE_A, BALANCE_A), (VENUE_B, BALANCE_B)]:
        engine.add_venue(
            venue=Venue(venue_name), oms_type=OmsType.NETTING, account_type=AccountType.MARGIN,
            base_currency=USD, starting_balances=[Money(balance, USD)],
        )

    instrument = TestInstrumentProvider.future(symbol="ZN", underlying="ZN", venue=VENUE_A)
    engine.add_instrument(instrument)
    bar_type = BarType.from_str(f"{instrument.id}-1-DAY-LAST-EXTERNAL")
    precision = instrument.price_increment.precision
    price = Price(100, precision=precision)
    bar = Bar(
        bar_type=bar_type, open=price, high=price, low=price, close=price,
        volume=Quantity(1, precision=0), ts_event=START_TS, ts_init=START_TS,
    )
    engine.add_data([bar])

    strategy = DonchianTrendStrategy(config=DonchianStrategyConfig(
        instrument_id=instrument.id, bar_type=bar_type, contract_multiplier=1.0,
        order_id_tag="ZN", circuit_breaker_enabled=False,
        circuit_breaker_state_path=CB_STATE_PATH, audit_db_path=AUDIT_DB_PATH,
    ))
    engine.add_strategy(strategy)

    print(f"Venue {VENUE_A}: ${BALANCE_A:,.0f}, Venue {VENUE_B}: ${BALANCE_B:,.0f}, total ${BALANCE_A + BALANCE_B:,.0f}")
    print(f"Strategy is bound to {VENUE_A} only (its own instrument's venue)")
    engine.run()

    own_venue_equity = strategy._account_snapshot().equity
    portfolio_equity = strategy._portfolio_equity()

    print(f"\n_account_snapshot().equity (own venue only): ${own_venue_equity:,.0f}")
    print(f"_portfolio_equity() (all venues summed):      ${portfolio_equity:,.0f}")

    expected_total = Decimal(str(BALANCE_A + BALANCE_B))
    if own_venue_equity != Decimal(str(BALANCE_A)):
        print(f"\nFAIL: own-venue equity should be exactly ${BALANCE_A:,.0f}, got {own_venue_equity}")
        return 1
    if portfolio_equity != expected_total:
        print(f"\nFAIL: _portfolio_equity() should sum to ${expected_total:,.0f} across both venues, got {portfolio_equity}")
        return 1

    print(f"\nPASS: _portfolio_equity() correctly sums across both venues (${expected_total:,.0f}), "
          f"not just {VENUE_A}'s own ${BALANCE_A:,.0f} — the notional cap's denominator now matches "
          f"its (already portfolio-wide) numerator.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
