"""One regression test per bug found by the P0 audit (fix ids as in
docs/research/audit). Each fix has at least one test that failed before it."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal as D

import numpy as np
import pandas as pd
import pytest

from research.engine import PortfolioConfig, simulate


def _panel(index, close, seed=0):
    close = np.asarray(close, float)
    prev = np.r_[np.nan, close[:-1]]
    df = pd.DataFrame({"open": np.r_[close[0], close[:-1]], "close": close, "prev_close_held": prev}, index=index)
    df["high"], df["low"] = df[["open", "close"]].max(axis=1) * 1.002, df[["open", "close"]].min(axis=1) * 0.998
    df["ret"], df["roll"], df["roll_fallback"] = df["close"] / df["prev_close_held"] - 1, False, False
    df["notional"] = df["close"] * 100
    return df


def test_fix01_position_survives_the_markets_own_holiday():
    """GC is closed on one day on which CL trades: the GC position must
    simply carry over, with no trade at GC's next open."""
    rng = np.random.default_rng(3)
    days = pd.bdate_range("2010-01-04", periods=700)
    gc = _panel(days, 1500 * np.exp(np.cumsum(rng.normal(0, .01, 700))))
    cl = _panel(days, 70 * np.exp(np.cumsum(rng.normal(0, .02, 700))))
    cl["notional"] = cl["close"] * 1000
    holiday = days[600]
    gc = gc.drop(holiday)
    forecasts = pd.DataFrame({"GC": pd.Series(1.0, gc.index), "CL": pd.Series(1.0, cl.index)})
    res = simulate({"GC": gc, "CL": cl}, forecasts, PortfolioConfig(trade_start="2011-07-01", buffer_frac=0.5))
    before, after = res.positions["GC"].loc[days[599]], res.positions["GC"].loc[days[601]]
    assert before > 0
    assert after > 0 and abs(after - before) <= 0.6 * before


def test_fix01_a_missing_forecast_on_a_trading_day_still_means_no_position():
    days = pd.bdate_range("2010-01-04", periods=700)
    rng = np.random.default_rng(4)
    gc = _panel(days, 1500 * np.exp(np.cumsum(rng.normal(0, .01, 700))))
    fc = pd.Series(1.0, days)
    fc.iloc[650:] = np.nan
    res = simulate({"GC": gc}, pd.DataFrame({"GC": fc}), PortfolioConfig(trade_start="2011-07-01"))
    assert res.positions["GC"].iloc[650] > 0 and (res.positions["GC"].iloc[651:] == 0).all()


# --------------------------------------------------- Nautilus strategy

nautilus = pytest.importorskip("nautilus_trader")

FLAT = [(100, 101, 99, 100)] * 6


def _strategy(instrument, tmp_path, cls=None, **overrides):
    from tests.unit.micro_bars import bar_type
    from nautilus_integration.trend_config import DonchianStrategyConfig
    from nautilus_integration.trend_strategy import DonchianTrendStrategy
    kw = dict(instrument_id=instrument.id, bar_type=bar_type(instrument), contract_multiplier=10.0, entry_period=5,
              exit_period=3, atr_period=3, circuit_breaker_enabled=False, order_id_tag="CL",
              audit_db_path=str(tmp_path / "audit.db"), circuit_breaker_state_path=str(tmp_path / "cb.json"),
              max_position_size_pct=100.0)
    return (cls or DonchianTrendStrategy)(DonchianStrategyConfig(**{**kw, **overrides}))


def _run(strategy, instrument, rows, start="2024-01-01", **kw):
    from tests.unit.micro_bars import make_bars, run
    engine = run([strategy], instrument, make_bars(instrument, rows, start), **kw)
    orders, positions = engine.trader.generate_orders_report(), engine.trader.generate_positions_report()
    engine.dispose()
    return orders, positions


def test_fix02_only_one_entry_order_rests_at_a_time(tmp_path):
    from tests.unit.micro_bars import contract
    inst = contract()
    rows = FLAT + [(100, 103, 100, 102.9), (103, 106, 103, 105.9), (106, 109, 106, 108.9), (109, 109, 107, 108),
                   (105, 106, 101.5, 103), (103, 104, 102, 103)]
    orders, positions = _run(_strategy(inst, tmp_path), inst, rows)
    entries = orders[orders["tags"].astype(str).str.contains("ENTRY")]
    assert (entries["status"] == "FILLED").sum() == 1
    assert int(positions["peak_qty"].astype(float).max()) == int(entries[entries["status"] == "FILLED"]["quantity"].astype(float).iloc[0])
    replaced = entries[entries["status"] == "CANCELED"].index
    children = orders[orders["parent_order_id"].isin(replaced)] if "parent_order_id" in orders else orders.iloc[:0]
    assert not children["status"].isin(["ACCEPTED", "FILLED", "TRIGGERED"]).any()   # no orphans


def test_fix03_a_halt_never_blocks_the_channel_exit(tmp_path):
    from tests.unit.micro_bars import contract
    from nautilus_integration.trend_strategy import DonchianTrendStrategy
    seen = []

    class Halted(DonchianTrendStrategy):
        def on_bar(self, bar):
            seen.append(bar)
            if len(seen) == 10:
                self.circuit_breaker.set_manual_override(True, "test")
            super().on_bar(bar)

    inst = contract()
    rows = (FLAT + [(100, 104, 100, 103.8), (103.5, 104, 100.9, 103.5)]
            + [(103.5 + k, 105 + k, 103 + k, 104.8 + k) for k in range(1, 9)]
            + [(111, 111.5, 104, 105)] + [(105, 105.5, 104.4, 105)] * 3)
    orders, positions = _run(_strategy(inst, tmp_path, Halted, circuit_breaker_enabled=True), inst, rows)
    assert (positions["side"].astype(str) == "FLAT").all()
    assert float(positions["avg_px_close"].iloc[0]) == 105.0      # the breach bar's close
    assert not orders["status"].isin(["ACCEPTED"]).any()


def test_fix11_a_position_whose_stop_is_refused_is_closed(tmp_path):
    """The bar that fills the entry falls straight through the stop too:
    the venue rejects the stop, and the position used to run unprotected."""
    from tests.unit.micro_bars import contract
    inst = contract()
    # The first bars' low of 70 keeps the exit channel out of it.
    rows = [(100, 101, 70, 100)] * 3 + FLAT * 2 + [(100, 104, 100, 103.8), (103.5, 103.6, 85, 86)] + [(86, 87, 85, 86)] * 2
    orders, positions = _run(_strategy(inst, tmp_path, exit_period=15), inst, rows)
    stops = orders[orders["tags"].astype(str).str.contains("STOP_LOSS")]
    assert (stops["status"] == "REJECTED").any() and len(positions) == 1
    assert (positions["side"].astype(str) == "FLAT").all()
    assert not orders["status"].isin(["ACCEPTED"]).any()


def test_fix04_a_daily_bar_stamped_monday_midnight_utc_is_not_the_weekend(tmp_path):
    from tests.unit.micro_bars import contract
    inst = contract()
    # Six quiet weekdays from Tue 2 Jan; the breakout bar is Wed 10 Jan, or
    # - started a day or two earlier - Mon 8 Jan, stamped Sunday 19:00 in New York.
    # The bar after it makes no new high, so there is no second chance.
    rows = FLAT + [(100, 103, 100, 102.9), (102.5, 102.9, 101.5, 102.5)]
    for start in ("2024-01-02", "2023-12-29"):
        inst = contract()
        path = tmp_path / start
        path.mkdir()
        orders, _ = _run(_strategy(inst, path), inst, rows, start)
        assert orders["tags"].astype(str).str.contains("ENTRY").sum() >= 1, start


def test_fix04_intraday_strategies_keep_the_trading_hours_rule():
    from risk.engine import RiskEngine
    from risk.limits import RiskLimits
    sunday = datetime(2024, 1, 7, 15, 0, tzinfo=timezone.utc)
    assert not RiskEngine(RiskLimits()).check_trading_hours(sunday).approved
    assert RiskEngine(RiskLimits(ENFORCE_TRADING_HOURS=False)).check_trading_hours(sunday).approved


def _intent(qty):
    from core.enums import Side
    from core.types import TradeIntent
    return TradeIntent(instrument_id="GC", side=Side.LONG, entry_price=D(2000), stop_loss=D(1900), take_profit=D(2600),
                       requested_qty=D(qty), confidence=.5, strategy_id="x", timeframe="1day",
                       generated_at=datetime(2024, 1, 3, tzinfo=timezone.utc))


def _account(equity):
    from core.types import AccountSnapshot
    return AccountSnapshot(equity=D(equity), cash=D(equity), margin_used=D(0), daily_pnl=D(0), weekly_pnl=D(0),
                           positions={}, timestamp=datetime(2024, 1, 3, tzinfo=timezone.utc))


def test_fix05_hard_limits_count_the_contract_multiplier():
    """10 GC at 2000 is $2.0M of gold and $100k at risk: a $100k account
    must be refused. Without the multiplier it looks like $20k."""
    from risk.engine import RiskEngine
    from risk.limits import RiskLimits
    engine = RiskEngine(RiskLimits(MAX_POSITION_SIZE_PCT=30, MAX_LEVERAGE=2, MAX_RISK_PER_TRADE_PCT=1.0,
                                   ENFORCE_TRADING_HOURS=False))
    assert not engine.check(_intent(10), _account(100_000), contract_multiplier=D(100)).approved
    assert engine.check(_intent(1), _account(1_000_000), contract_multiplier=D(100)).approved
    assert engine.check(_intent(1), _account(20_000)).approved      # shares: unchanged


def test_fix06_drawdown_limit_sees_open_losses(tmp_path):
    from tests.unit.micro_bars import Quantity, bar_type, contract, make_bars, run
    from nautilus_integration.risk_actor import RiskActor, RiskActorConfig
    from nautilus_trader.model.enums import OrderSide
    from nautilus_trader.trading.strategy import Strategy
    inst = contract(multiplier=1000)

    class BuyAndHold(Strategy):
        def on_start(self):
            self.done = False
            self.subscribe_bars(bar_type(inst))

        def on_bar(self, bar):
            if not self.done:
                self.submit_order(self.order_factory.market(inst.id, OrderSide.BUY, Quantity.from_int(10)))
                self.done = True

    bars = make_bars(inst, [(100, 101, 99, 100), (100, 100, 80, 80), (80, 80, 60, 60), (60, 60, 50, 50)])
    halted = {}
    for net_liquidation in (False, True):
        actor = RiskActor(RiskActorConfig(bar_types=[str(bar_type(inst))], venues=["GLBX"],
                                          balance_is_net_liquidation=net_liquidation,
                                          circuit_breaker_state_path=str(tmp_path / f"{net_liquidation}.json")))
        run([BuyAndHold()], inst, bars, actors=[actor]).dispose()
        halted[net_liquidation] = actor.circuit_breaker.state.manual_override
    # Simulated accounts report realized cash: open losses must be added.
    # IB reports net liquidation, which already has them: not added twice.
    assert halted == {False: True, True: False}


def test_fix07_touching_the_channel_is_not_breaking_it():
    """The level is stored in roll-adjusted units and divided back; float
    rounding must not turn an equal high into a breakout."""
    from research.legacy_donchian import LegacyDonchianConfig, simulate_legacy_donchian
    n, rows = 80, []
    days = pd.bdate_range("2011-07-01", periods=n)
    entries = 0
    for factor in np.linspace(0.31, 1.73, 40):
        close = np.full(n, 100.0)
        p = pd.DataFrame({"open": close, "high": 101.1, "low": 99.3, "close": close, "prev_close_held": close}, index=days)
        p["high"] = np.where(np.arange(n) % 7 == 0, 101.3, 101.1)
        p["roll"], p["roll_fallback"], p["ret"], p["notional"] = False, False, 0.0, 10_000.0
        # The adjusted factor drifts by rounding only, as cumprod does.
        for k in ("open", "high", "low", "close"):
            p[f"adj_{k}"] = p[k] * factor * (1 + 1e-15 * np.arange(n))
        res = simulate_legacy_donchian({"GC": p}, LegacyDonchianConfig())
        entries += len(res.notes["trade_log"])
    assert entries == 0


def test_fix08_total_return_includes_the_first_day():
    from research.metrics import summarize
    days = pd.bdate_range("2011-07-01", periods=40)
    returns = pd.Series(np.r_[-0.10, np.tile([.01, -.01], 20)[:39]], days)
    equity = 100.0 * (1 + returns).cumprod()
    assert summarize(equity, returns, base=100.0)["total_return"] == pytest.approx(equity.iloc[-1] / 100 - 1)


def test_fix09_a_day_shared_by_two_windows_counts_once():
    from research.metrics import window_pnl
    days = pd.bdate_range("2013-06-03", "2013-06-14")
    equity = pd.Series(100.0 + np.arange(len(days)) ** 2, days)       # 2013-06-07 ends one window and starts the next
    got = window_pnl(equity, [("2013-06-03", "2013-06-07"), ("2013-06-07", "2013-06-14")])
    assert sum(w["pnl"] for w in got) == pytest.approx(equity.iloc[-1] - equity.iloc[0])


def test_fix10_window_pnl_of_a_trade_held_over_the_boundary():
    """Bought at 100, 90 at the boundary, sold at 130: the first window
    lost 10, the second made 40. By entry date the first got all 30."""
    from research.metrics import fills_mark_to_market, window_pnl
    days = pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05"])
    fills = pd.DataFrame({"symbol": "X", "time": days[[1, 3]], "qty": [1.0, -1.0], "price": [100.0, 130.0], "fee": 1.0})
    curve = fills_mark_to_market(fills, {"X": pd.Series([100.0, 100.0, 90.0, 125.0], days)}, {"X": 1.0})
    first, second = window_pnl(curve, [("2024-01-02", "2024-01-04"), ("2024-01-04", "2024-01-05")])
    assert (first["pnl"], second["pnl"]) == (-11.0, 39.0)
