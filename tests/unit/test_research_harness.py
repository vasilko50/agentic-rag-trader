"""Tests for the pandas-only research harness (research/).

All synthetic data: these pin the accounting (roll-day returns, next-open
execution, costs), causality (no value at date t may change when later
data is appended) and the evaluation rules, before the harness ever sees
real market data.
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from core.futures_specs import TICK_VALUE_USD
from research import data as rdata
from research.engine import PortfolioConfig, cluster_equal_weights, simulate
from research.legacy_donchian import LegacyDonchianConfig, simulate_legacy_donchian
from research.metrics import (
    Criterion, deflated_sharpe, evaluate, max_drawdown, window_pnl,
)
from research.rules import combine_forecasts, donchian_position, scale_forecasts


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def make_panel(closes, opens=None, start="2020-01-06", roll_rows=(), highs=None, lows=None,
               root="CL") -> pd.DataFrame:
    """Minimal hand-built panel with the columns the engine reads."""
    closes = np.asarray(closes, dtype=float)
    idx = pd.bdate_range(start, periods=len(closes))
    opens = np.asarray(opens if opens is not None else np.r_[closes[0], closes[:-1]], dtype=float)
    highs = np.asarray(highs if highs is not None else np.maximum(opens, closes), dtype=float)
    lows = np.asarray(lows if lows is not None else np.minimum(opens, closes), dtype=float)
    p = pd.DataFrame(index=idx)
    p["contract"] = 1
    p["symbol"] = None
    p["month_idx"] = np.nan
    p["open"], p["high"], p["low"], p["close"] = opens, highs, lows, closes
    p["prev_close_held"] = pd.Series(closes, index=idx).shift(1)
    p["roll"] = False
    for r in roll_rows:
        p.iloc[r, p.columns.get_loc("roll")] = True
    p["roll_fallback"] = False
    p["ret"] = p["close"] / p["prev_close_held"] - 1
    growth = (1 + p["ret"].fillna(0)).cumprod()
    factor = growth / p["close"]
    p["adj_close"] = growth
    for col in ("open", "high", "low"):
        p[f"adj_{col}"] = p[col] * factor
    for col in ("next_contract", "next_symbol", "next_month_idx", "next_close"):
        p[col] = np.nan
    p["notional"] = p["close"] * rdata.multiplier_of(root)
    return p[rdata.PANEL_COLUMNS]


def noisy_closes(n=900, seed=0, drift=0.0, vol=0.01, start=50.0):
    rng = np.random.default_rng(seed)
    return start * np.exp(np.cumsum(rng.normal(drift, vol, n)))


# ---------------------------------------------------------------------------
# research/data.py
# ---------------------------------------------------------------------------

def test_parse_month_idx_infers_decade_from_asof_date():
    asof = pd.Timestamp("2020-04-15")
    assert rdata.parse_month_idx("CLM0", "CL", asof) == 2020 * 12 + 6
    assert rdata.parse_month_idx("CLZ9", "CL", asof) == 2019 * 12 + 12
    assert rdata.parse_month_idx("CLF1", "CL", pd.Timestamp("2020-12-20")) == 2021 * 12 + 1
    assert np.isnan(rdata.parse_month_idx("CLM0-CLN0", "CL", asof))
    assert np.isnan(rdata.parse_month_idx(None, "CL", asof))


def _write_rank(tmp_path, root, rank, rows):
    df = pd.DataFrame(rows, columns=["ts", "instrument_id", "open", "high", "low", "close"])
    df["volume"] = 100
    df.index = pd.DatetimeIndex(pd.to_datetime(df.pop("ts")), name="ts_event").tz_localize("UTC")
    start, end = rdata.MAIN_PERIOD
    df.to_parquet(tmp_path / f"{root}.v.{rank}_{start}_{end}.parquet")


def test_panel_roll_day_return_uses_incoming_contracts_previous_close(tmp_path):
    # Fri 2020-04-17: front=A(10), second=B(12). Sunday bar dropped.
    # Mon 2020-04-20: front=B closes 13.2 -> real return 13.2/12 - 1 = +10%.
    _write_rank(tmp_path, "CL", 0, [
        ("2020-04-16", 1, 9.0, 9.5, 8.5, 9.0),
        ("2020-04-17", 1, 9.0, 10.5, 8.9, 10.0),
        ("2020-04-19", 2, 12.0, 12.1, 11.9, 12.05),
        ("2020-04-20", 2, 12.0, 13.5, 11.8, 13.2),
    ])
    _write_rank(tmp_path, "CL", 1, [
        ("2020-04-16", 2, 11.0, 11.5, 10.5, 11.0),
        ("2020-04-17", 2, 11.0, 12.5, 10.9, 12.0),
        ("2020-04-19", 1, 10.0, 10.1, 9.9, 10.0),
        ("2020-04-20", 3, 14.0, 14.5, 13.9, 14.2),
    ])
    (tmp_path / "symbology_CL.json").write_text(json.dumps({"result": {
        "1": [{"d0": "2020-01-01", "d1": "2020-05-01", "s": "CLK0"}],
        "2": [{"d0": "2020-01-01", "d1": "2020-05-01", "s": "CLM0"}],
        "3": [{"d0": "2020-01-01", "d1": "2020-05-01", "s": "CLN0"}],
    }}))
    panel = rdata.build_market_panel("CL", raw_dir=tmp_path)

    assert list(panel.index.dayofweek) == [3, 4, 0]          # Sunday row gone
    mon = panel.loc["2020-04-20"]
    assert bool(mon["roll"]) and not bool(mon["roll_fallback"])
    assert mon["prev_close_held"] == pytest.approx(12.0)
    assert mon["ret"] == pytest.approx(13.2 / 12.0 - 1)
    # Friday's second contract (CLM0) is later than the front (CLK0): carry inputs present.
    fri = panel.loc["2020-04-17"]
    assert fri["next_month_idx"] - fri["month_idx"] == 1
    assert fri["next_close"] == pytest.approx(12.0)
    # Adjusted index is causal and continuous through the roll.
    assert panel["adj_close"].iloc[-1] / panel["adj_close"].iloc[-2] == pytest.approx(13.2 / 12.0)


def test_panel_keeps_main_publisher_and_drops_bad_prints(tmp_path):
    # ICE-style file: a second, low-volume publisher with 0.0 prints, and
    # one bad print (close 0, low 0) on the main feed itself.
    rows = [
        ("2024-06-10", 1, 220.0, 224.0, 218.0, 222.0, 30000, 97),
        ("2024-06-10", 1, 220.0, 223.0, 0.0, 0.0, 500, 98),
        ("2024-06-11", 1, 222.0, 226.0, 0.0, 220.0, 30000, 97),
        ("2024-06-11", 1, 222.0, 224.0, 0.0, 0.0, 500, 98),
        ("2024-06-12", 1, 220.0, 228.0, 0.0, 0.0, 39000, 97),
        ("2024-06-13", 1, 224.0, 229.0, 223.0, 226.0, 26000, 97),
    ]
    for rank in (0, 1):
        df = pd.DataFrame(rows, columns=["ts", "instrument_id", "open", "high", "low", "close", "volume", "publisher_id"])
        df.index = pd.DatetimeIndex(pd.to_datetime(df.pop("ts")), name="ts_event").tz_localize("UTC")
        start, end = rdata.MAIN_PERIOD
        df.to_parquet(tmp_path / f"KC.v.{rank}_{start}_{end}.parquet")
    panel = rdata.build_market_panel("KC", raw_dir=tmp_path)
    assert list(panel.index.strftime("%m-%d")) == ["06-10", "06-11", "06-13"]   # 06-12 had no valid close
    assert panel.attrs["dropped_bad_rows"] == 1
    assert (panel[["open", "high", "low", "close"]] > 0).all().all()
    assert panel.loc["2024-06-11", "low"] == 220.0          # rebuilt from open/close, not 0
    assert panel.loc["2024-06-13", "ret"] == pytest.approx(226.0 / 220.0 - 1)


def test_panel_flags_roll_when_incoming_contract_was_not_second(tmp_path):
    _write_rank(tmp_path, "CL", 0, [("2020-04-16", 1, 9, 9, 9, 9.0), ("2020-04-17", 2, 12, 12, 12, 12.0)])
    _write_rank(tmp_path, "CL", 1, [("2020-04-16", 3, 11, 11, 11, 11.0), ("2020-04-17", 3, 11, 11, 11, 11.0)])
    panel = rdata.build_market_panel("CL", raw_dir=tmp_path)
    assert bool(panel["roll_fallback"].iloc[1])
    assert np.isnan(panel["ret"].iloc[1])


# ---------------------------------------------------------------------------
# research/rules.py
# ---------------------------------------------------------------------------

def test_scale_forecasts_is_causal_and_capped():
    rng = np.random.default_rng(1)
    raw = pd.DataFrame(rng.normal(0, 3, (400, 3)), index=pd.bdate_range("2020-01-01", periods=400))
    full = scale_forecasts(raw, min_obs=30)
    truncated = scale_forecasts(raw.iloc[:200], min_obs=30)
    pd.testing.assert_frame_equal(full.iloc[:200], truncated)
    assert full.abs().max().max() <= 2.0
    # After warm-up the average |forecast| is ~1 (capping pulls it a bit below).
    assert 0.8 < full.iloc[100:].abs().mean().mean() < 1.05


def test_combine_identical_rules_has_unit_fdm_and_renormalizes_missing():
    idx = pd.bdate_range("2020-01-01", periods=50)
    a = pd.DataFrame({"X": np.linspace(-1, 1, 50)}, index=idx)
    combined, fdm = combine_forecasts([a, a.copy()], [0.5, 0.5])
    assert fdm.iloc[-1] == pytest.approx(1.0)
    pd.testing.assert_series_equal(combined["X"], a["X"].clip(-2, 2), check_names=False)

    b = a.copy()
    b.iloc[10:20] = np.nan
    combined, _ = combine_forecasts([a, b], [0.5, 0.5])
    # Where b is missing, the blend is a alone (times the FDM), not a/2.
    assert combined["X"].iloc[15] == pytest.approx(a["X"].iloc[15] * fdm_at(a, b, 15), rel=1e-9)


def fdm_at(a, b, i):
    _, fdm = combine_forecasts([a, b], [0.5, 0.5])
    return fdm.iloc[i]


def test_donchian_position_bounds():
    p = make_panel(noisy_closes(300, seed=3))
    f = donchian_position(p, 55).dropna()
    assert f.between(-0.5, 0.5).all()


# ---------------------------------------------------------------------------
# research/engine.py
# ---------------------------------------------------------------------------

def _single_market_cfg(**kw):
    base = dict(capital=1_000_000.0, trade_start="2020-01-01", idm_min_weeks=2, idm_lookback_weeks=4,
                risk_overlay_mult=100.0, gross_leverage_cap=100.0, cluster_leverage_cap=100.0,
                buffer_frac=0.0, commission_per_contract=0.0, slippage_ticks=0.0, weights={"CL": 1.0})
    base.update(kw)
    return PortfolioConfig(**base)


def test_engine_executes_at_next_open_and_marks_to_market():
    closes = noisy_closes(300, seed=5)
    opens = closes * 1.001  # opens differ from prior close, so gap vs intraday split matters
    opens[0] = closes[0]
    panel = make_panel(closes, opens=opens)
    fc = pd.DataFrame({"CL": 1.0}, index=panel.index)
    res = simulate({"CL": panel}, fc, _single_market_cfg())

    pos = res.positions["CL"].to_numpy()
    o, c = panel["open"].to_numpy(), panel["close"].to_numpy()
    mult = rdata.multiplier_of("CL")
    i = 250
    expected = (pos[i - 1] * (o[i] - c[i - 1]) + pos[i] * (c[i] - o[i])) * mult
    assert res.daily["net_pnl"].iloc[i] == pytest.approx(expected)
    assert res.daily["equity"].iloc[i] == pytest.approx(res.daily["equity"].iloc[i - 1] + expected)


def test_engine_positions_are_causal():
    closes = noisy_closes(400, seed=7)
    panel = make_panel(closes)
    fc = pd.DataFrame({"CL": np.sin(np.arange(400) / 15.0)}, index=panel.index)
    full = simulate({"CL": panel}, fc, _single_market_cfg())

    shocked = closes.copy()
    shocked[300:] *= 3.0  # rewrite the future
    panel2 = make_panel(shocked)
    fc2 = fc.copy()
    fc2.iloc[300:] = -fc2.iloc[300:]
    part = simulate({"CL": panel2}, fc2, _single_market_cfg())
    # Positions through row 299's close (executed by 300's open) are identical.
    pd.testing.assert_series_equal(full.positions["CL"].iloc[:300], part.positions["CL"].iloc[:300])


def test_engine_size_matches_vol_target_formula():
    closes = noisy_closes(300, seed=9)
    panel = make_panel(closes)
    fc = pd.DataFrame({"CL": 1.0}, index=panel.index)
    cfg = _single_market_cfg()
    res = simulate({"CL": panel}, fc, cfg)
    from research.engine import annualized_vol
    i = 280
    sigma = annualized_vol({"CL": panel}, cfg)["CL"].iloc[i - 1]
    eq = res.daily["equity"].iloc[i - 1]
    expected = eq * cfg.vol_target * 1.0 * 1.0 / (sigma * panel["notional"].iloc[i - 1])
    assert res.positions["CL"].iloc[i] == pytest.approx(round(expected), abs=1)


def test_engine_charges_costs_and_roll():
    closes = np.full(300, 50.0)
    panel = make_panel(closes, roll_rows=(280,))
    panel["ret"] = np.r_[np.nan, np.random.default_rng(0).normal(0, 0.01, 299)]  # nonzero vol for sizing
    fc = pd.DataFrame({"CL": 1.0}, index=panel.index)
    cfg = _single_market_cfg(commission_per_contract=4.0, slippage_ticks=1.0)
    res = simulate({"CL": panel}, fc, cfg)
    cpc = 4.0 + TICK_VALUE_USD["CL"]
    held = abs(res.positions["CL"].iloc[279])
    assert held > 0
    traded = abs(res.positions["CL"].iloc[280] - res.positions["CL"].iloc[279])
    assert res.daily["costs"].iloc[280] == pytest.approx((traded + 2 * held) * cpc)


def test_buffer_suppresses_small_rebalances():
    closes = noisy_closes(300, seed=11, vol=0.002)
    panel = make_panel(closes)
    fc = pd.DataFrame({"CL": 1.0 + 0.01 * np.sin(np.arange(300))}, index=panel.index)
    unbuffered = simulate({"CL": panel}, fc, _single_market_cfg(buffer_frac=0.0))
    buffered = simulate({"CL": panel}, fc, _single_market_cfg(buffer_frac=0.10))
    assert buffered.trades["CL"].sum() < unbuffered.trades["CL"].sum()


def test_event_veto_blocks_increases_but_allows_reductions():
    closes = noisy_closes(300, seed=13)
    panel = make_panel(closes)
    fc = pd.DataFrame({"CL": np.r_[np.full(250, 1.0), np.full(50, 0.2)]}, index=panel.index)
    veto = pd.DataFrame({"CL": True}, index=panel.index)
    res = simulate({"CL": panel}, fc, _single_market_cfg(), event_veto=veto)
    # Never allowed to build a position at all...
    assert (res.positions["CL"] == 0).all()
    assert res.notes["vetoed_trades"] > 0

    veto_late = pd.DataFrame({"CL": panel.index >= panel.index[260]}, index=panel.index)
    res2 = simulate({"CL": panel}, fc, _single_market_cfg(), event_veto=veto_late)
    # ...but a reduction (forecast drops to 0.2 at row 250) still executes under a veto.
    assert abs(res2.positions["CL"].iloc[-1]) < abs(res2.positions["CL"].iloc[249])


def test_cluster_equal_weights():
    w = cluster_equal_weights(["CL", "NG", "GC", "ZN", "6E", "6J"])
    assert w["CL"] == pytest.approx(1 / 4 / 2)
    assert w["GC"] == pytest.approx(1 / 4)
    assert sum(w.values()) == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# research/legacy_donchian.py
# ---------------------------------------------------------------------------

def test_legacy_donchian_breakout_fill_and_channel_exit():
    # 60 days oscillating 99.5/100.5 (constant channel), then a breakout
    # to 103+, a trend, then a collapse.
    flat = 100 + 0.5 * (-1.0) ** np.arange(60)
    closes = np.r_[flat, np.linspace(103, 130, 40), np.linspace(128, 100, 30)]
    opens = np.r_[closes[0], closes[:-1]]
    highs = np.maximum(opens, closes) + 0.2
    lows = np.minimum(opens, closes) - 0.2
    panel = make_panel(closes, opens=opens, highs=highs, lows=lows)
    cfg = LegacyDonchianConfig(trade_start="2020-01-01", commission_per_contract=0.0, slippage_ticks=0.0)
    res = simulate_legacy_donchian({"CL": panel}, cfg)
    log = res.notes["trade_log"]
    first = log.iloc[0]
    assert first["side"] == "LONG"
    assert first["entry_date"] == panel.index[60]
    up_prev = panel["high"].iloc[:60].max()
    assert first["entry_px"] == pytest.approx(max(opens[60], up_prev))
    # A 27-point trend from a ~1.4-ATR range is more than the 12-ATR
    # backstop: the take-profit, not the trailing channel, ends it.
    assert first["reason"] == "TAKE_PROFIT"
    assert first["exit_px"] < closes.max()
    assert first["pnl"] > 0


def test_legacy_donchian_is_causal():
    closes = noisy_closes(500, seed=21, vol=0.015)
    panel = make_panel(closes)
    cfg = LegacyDonchianConfig(trade_start="2020-01-01")
    full = simulate_legacy_donchian({"CL": panel}, cfg)
    shocked = closes.copy()
    shocked[400:] *= 0.5
    part = simulate_legacy_donchian({"CL": make_panel(shocked)}, cfg)
    pd.testing.assert_series_equal(full.daily["equity"].iloc[:400], part.daily["equity"].iloc[:400])


# ---------------------------------------------------------------------------
# research/metrics.py
# ---------------------------------------------------------------------------

def test_window_pnl_is_mark_to_market():
    idx = pd.bdate_range("2010-06-01", "2024-12-31")
    equity = pd.Series(1_000_000.0, index=idx)
    equity[idx >= "2014-01-01"] = 1_200_000.0
    equity[idx >= "2023-01-01"] = 900_000.0
    w = window_pnl(equity)
    assert w[0]["pnl"] == pytest.approx(0.0)
    assert w[1]["pnl"] == pytest.approx(200_000.0)
    assert w[4]["pnl"] == pytest.approx(-300_000.0)


def test_max_drawdown_and_evaluate():
    eq = pd.Series([100, 120, 90, 130, 117], index=pd.bdate_range("2020-01-01", periods=5), dtype=float)
    assert max_drawdown(eq) == pytest.approx(90 / 120 - 1)
    ok, rows = evaluate(
        [Criterion("sharpe", ">", 0.4), Criterion("max_drawdown_abs", "<", 0.30)],
        {"sharpe": 0.5, "cagr": 0.0, "annual_vol": 0.1, "max_drawdown": -0.25},
        [],
    )
    assert ok and all(r["passed"] for r in rows)
    ok, _ = evaluate([Criterion("sharpe", ">", 0.4)], {"sharpe": float("nan"), "cagr": 0, "annual_vol": 0, "max_drawdown": 0}, [])
    assert not ok  # NaN never passes


def test_deflated_sharpe_falls_with_more_trials():
    rng = np.random.default_rng(4)
    r = pd.Series(rng.normal(0.0004, 0.01, 2500), index=pd.bdate_range("2010-01-01", periods=2500))
    one = deflated_sharpe(r, n_trials=1, trial_sharpe_std_annual=0.3)
    many = deflated_sharpe(r, n_trials=50, trial_sharpe_std_annual=0.3)
    assert 0 <= many < one <= 1
