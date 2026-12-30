"""The candle study is checked on synthetic gold only: it must find an
edge that was planted, and must not find one in a random walk."""

import json
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from research import prereg as P
from research.candle_study import (
    COST_PER_SIDE, Market, StudyConfig, daily_returns, event_study, run_study, select, signal_index, trade,
)
from research.candles import detect
from research.metrics import sharpe

CFG = StudyConfig(patterns=("engulfing_bullish", "engulfing_bearish", "tweezer_bottom", "tweezer_top"),
                  first_year=2013, placebo_runs=200)


def hourly(seed: int, start: str = "2010-06-07", end: str = "2015-12-31", edge: float = 0.0,
           drift: float = 0.0) -> pd.DataFrame:
    """23 hourly candles per weekday session from a random walk. With
    ``edge``, each of the 4 candles after a bullish (bearish) engulfing
    candle is pushed up (down) by that much."""
    rng = np.random.default_rng(seed)
    days = pd.bdate_range(start, end)
    index = pd.DatetimeIndex(np.concatenate([
        pd.date_range(d - pd.Timedelta(hours=6), periods=23, freq="1h").to_numpy() for d in days
    ])).tz_localize("America/New_York", nonexistent="shift_forward", ambiguous=True).tz_convert("UTC")
    n = len(index)
    step = rng.normal(drift, 0.002, n)

    def build(step: np.ndarray) -> pd.DataFrame:
        close = 1500 * np.exp(np.cumsum(step))
        open_ = np.r_[1500.0, close[:-1]] * (1 + gap)
        return pd.DataFrame({"open": open_, "high": np.maximum(open_, close) * (1 + wick_up),
                             "low": np.minimum(open_, close) * (1 - wick_down), "close": close},
                            index=index)

    gap = rng.normal(0, 0.0003, n)
    wick_up, wick_down = rng.exponential(0.0005, n), rng.exponential(0.0005, n)
    if edge:
        # Two passes: pushing prices moves some patterns, so the second
        # pass plants the edge on the patterns that are really there.
        base = step.copy()
        for _ in range(2):
            hits = detect(build(step))
            signal = hits["engulfing_bullish"].astype(int) - hits["engulfing_bearish"].astype(int)
            push = sum(signal.shift(k, fill_value=0) for k in (1, 2, 3, 4))
            step = base + edge * push.to_numpy()
    bars = build(step)
    bars["volume"] = 1
    bars["session"] = np.repeat(days.to_numpy(), 23)
    return bars


def test_accounting_matches_a_hand_calculation():
    bars = hourly(1, end="2010-06-30")
    cfg = replace(CFG, first_year=2010)
    market = Market(bars, cfg.hold_bars)
    at, side = np.array([10, 14, 60]), np.array([1, -1, 1])
    out = daily_returns(market, at, side, cfg)
    o = bars["open"].to_numpy()
    expected = sum(s * sum(o[i + 1 + k + 1] / o[i + 1 + k] - 1 for k in range(4)) for i, s in zip(at, side))
    assert out.sum() == pytest.approx(expected - 6 * COST_PER_SIDE)
    assert len(out) == bars["session"].nunique()


def test_positions_never_overlap():
    bars = hourly(2)
    market = Market(bars, 4)
    signals = signal_index(bars, CFG.patterns)
    at, _ = trade(market, signals, {y: list(CFG.patterns) for y in range(2010, 2016)}, CFG)
    assert len(at) > 1000 and (np.diff(at) >= 4).all()


def test_finds_a_planted_edge():
    result = run_study(hourly(3, edge=0.0008), CFG)
    assert sharpe(result["returns"]) > 1
    assert result["placebo_p"] < 0.01
    assert all("engulfing_bullish" in names for names in result["active"].values())
    events = event_study(hourly(3, edge=0.0008), CFG)
    assert events.loc["engulfing_bullish", "p_holm"] < 0.01


def test_costs_keep_the_selector_out_of_a_random_walk():
    result = run_study(hourly(10), CFG)
    assert len(result["trades"]) == 0 and result["placebo_p"] == 1.0


def test_placebo_is_calibrated_on_random_walks():
    # Without costs the selector does trade noise; its p-values must
    # then be spread out, not pile up near zero.
    free = replace(CFG, cost_multiplier=0.0)
    results = [run_study(hourly(seed, end="2014-12-31"), free) for seed in range(10, 26)]
    ps = [r["placebo_p"] for r in results]
    assert sum(len(r["trades"]) > 100 for r in results) >= 12
    assert sum(p < 0.05 for p in ps) <= 3
    assert 0.25 < np.mean(ps) < 0.75


def test_a_rising_market_alone_is_not_mistaken_for_skill():
    # Strong drift: buying anything pays, so the selector trades and
    # earns - and the placebo must earn about the same. (Measured over
    # 100 seeds: mean p 0.48, 8% below 0.05.)
    results = [run_study(hourly(seed, end="2014-12-31", drift=0.0003), CFG) for seed in range(100, 108)]
    assert all(len(r["trades"]) > 100 and sharpe(r["returns"]) > 0.4 for r in results)
    assert sum(r["placebo_p"] < 0.05 for r in results) <= 2
    assert np.mean([r["placebo_p"] for r in results]) > 0.25


def test_selection_uses_only_the_past():
    bars = hourly(6)
    changed = bars.copy()
    late = changed["session"] >= "2015-01-01"
    changed.loc[late, ["open", "high", "low", "close"]] *= np.linspace(1, 3, late.sum())[:, None]
    a, b = run_study(bars, CFG, placebo=False), run_study(changed, CFG, placebo=False)
    assert all(a["active"][y] == b["active"][y] for y in (2013, 2014, 2015))
    cut = "2014-12-30"
    pd.testing.assert_series_equal(a["returns"][:cut], b["returns"][:cut])


def test_placebo_keeps_the_hour_and_moves_the_day():
    bars = hourly(7, end="2011-06-30")
    market = Market(bars, 4)
    idx = signal_index(bars, ("tweezer_top",))["tweezer_top"]
    moved = market.shifted(idx, 30)
    assert len(moved) == len(idx)
    assert (np.sort(market.slot[moved]) == np.sort(market.slot[idx])).all()
    assert not np.isin(moved, idx).all()


def test_selector_needs_enough_history():
    bars = hourly(8)
    market = Market(bars, 4)
    signals = signal_index(bars, CFG.patterns)
    assert not any(select(market, signals, replace(CFG, min_history=10**6)).values())


@pytest.mark.parametrize("change, message", [
    ({"patterns": ["magic"]}, "unknown"),
    ({"patterns": ["doji"]}, "directionless"),
    ({"timeframe": "7m"}, "timeframe"),
    ({"root": "CL"}, "root"),
    ({"study": {"hold_bars": 4}}, "study needs"),
])
def test_validator_rejects(change, message):
    spec = P.load_spec(P.PREREG_DIR / "gold_candles_1h.md")
    with pytest.raises(P.SpecError, match=message):
        P.validate_spec({**spec, **change})


def test_runner_writes_a_full_report_on_synthetic_data(monkeypatch):
    from runners import run_preregistered as R
    doc = P.PREREG_DIR / "gold_candles_1h.md"
    spec = P.load_spec(doc)
    spec["study"] = {**spec["study"], "placebo_runs": 200}
    monkeypatch.setattr(R, "load_candles", lambda root, tf: hourly(3, end="2024-12-30", edge=0.0008))
    status, payload, lines = R.run_candles(spec, doc, {"commit": "x", "committed_at": "y"})
    text = "\n".join(lines)
    assert status == "passed"
    assert len(payload["events"]) == 17 and set(payload["active"]) == {str(y) for y in range(2013, 2025)}
    assert "nan" not in text.lower() and "hold 23 bars" in text
    json.dumps(payload, default=P.np_float)
