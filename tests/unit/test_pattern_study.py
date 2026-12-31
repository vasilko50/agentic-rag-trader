"""The chart pattern study is checked on synthetic prices only: fills
against hand calculations, a planted edge it must find, and random walks
in which it must not."""

import json
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from research import prereg as P
from research.candle_study import COST_PER_SIDE
from research.chart_patterns import find_patterns
from research.intraday import resample
from research.metrics import sharpe
from research.pattern_study import (
    STOP, TARGET, TIME, Market, PatternConfig, add_results, collect, daily_returns, fill, groups, place,
    run_study, trade,
)

CFG = PatternConfig(chapters=tuple(range(1, 15)), timeframes=("1h", "4h"), placebo_runs=200)
DOC = P.PREREG_DIR / "gold_chart_patterns.md"


def ticks(seed: int, end: str = "2014-12-31", edge: float = 0.0, drift: float = 0.0) -> pd.DataFrame:
    """A random walk with 4 "minutes" an hour, 23 hours per weekday
    session. With ``edge``, price is pushed the taught way for 20 hours
    after every pattern."""
    rng = np.random.default_rng(seed)
    days = pd.bdate_range("2010-06-07", end)
    index = pd.DatetimeIndex(np.concatenate([
        pd.date_range(d - pd.Timedelta(hours=6), periods=92, freq="15min").to_numpy() for d in days
    ])).tz_localize("America/New_York", nonexistent="shift_forward", ambiguous=True).tz_convert("UTC")
    index = index[~index.duplicated()].sort_values()
    n = len(index)
    base, wick = rng.normal(drift, 0.001, n), rng.exponential(0.0002, (2, n))
    volume = rng.integers(80, 120, n).astype(float)

    def build(step: np.ndarray) -> pd.DataFrame:
        close = 1500 * np.exp(np.cumsum(step))
        open_ = np.r_[1500.0, close[:-1]]
        return pd.DataFrame({"open": open_, "high": np.maximum(open_, close) * (1 + wick[0]),
                             "low": np.minimum(open_, close) * (1 - wick[1]), "close": close, "volume": volume,
                             "instrument_id": 1}, index=index)

    minutes = build(base)
    for _ in range(3 if edge else 0):               # pushing prices moves some patterns: repeat
        push = np.zeros(n)
        bars = resample(minutes, "1h")
        first = index.searchsorted(bars.index)
        for h in find_patterns(bars):
            if h.breakout_atr is not None and h.end + 21 < len(bars):
                push[first[h.end + 1]:first[h.end + 21]] = h.direction
        minutes = build(base + edge * push)
    return minutes


def candles(minutes: pd.DataFrame) -> dict[str, pd.DataFrame]:
    return {tf: resample(minutes, tf) for tf in ("15m", "1h", "4h")}


def tiny_market(rows, ids=None) -> Market:
    """A market whose minutes are given as (open, high, low, close)."""
    index = pd.date_range("2020-01-06 15:00", periods=len(rows), freq="min", tz="UTC")
    minutes = pd.DataFrame(rows, columns=["open", "high", "low", "close"], index=index, dtype=float)
    minutes["volume"], minutes["instrument_id"] = 100.0, ids if ids is not None else 1
    return Market(minutes, {}, replace(CFG, timeframes=()))


def test_fills_on_the_minute():
    quiet = (100, 101, 99, 100)
    assert fill(tiny_market([quiet, (100, 106, 99, 105), quiet]), 0, 2, 1, 95, 105) == (1, 105.0, TARGET)
    assert fill(tiny_market([quiet, (100, 101, 94, 95), quiet]), 0, 2, 1, 95, 105) == (1, 95.0, STOP)
    assert fill(tiny_market([quiet, (100, 106, 94, 95), quiet]), 0, 2, 1, 95, 105) == (1, 95.0, STOP)    # both: stop
    assert fill(tiny_market([quiet, (92, 93, 91, 92), quiet]), 0, 2, 1, 95, 105) == (1, 92.0, STOP)      # gap: worse
    assert fill(tiny_market([quiet, (108, 109, 107, 108), quiet]), 0, 2, 1, 95, 105) == (1, 105.0, TARGET)
    assert fill(tiny_market([quiet, quiet, (102, 200, 1, 50)]), 0, 2, 1, 95, 105) == (2, 102.0, TIME)
    assert fill(tiny_market([quiet, (100, 106, 99, 105), quiet]), 0, 2, -1, 105, 95) == (1, 105.0, STOP)
    assert fill(tiny_market([quiet, (100, 101, 94, 95), quiet]), 0, 2, -1, 105, 95) == (1, 95.0, TARGET)
    long = [quiet] * 3000 + [(100, 106, 99, 105), quiet]
    assert fill(tiny_market(long), 0, 3001, 1, 95, 105) == (3000, 105.0, TARGET)


def orders(**columns) -> dict[str, np.ndarray]:
    n = len(columns["at"])
    base = {"signal": np.arange(n), "limit": np.full(n, 9), "price": np.full(n, 100.0),
            "stop": np.full(n, 95.0), "target": np.full(n, 105.0)}
    return base | {k: np.asarray(v) for k, v in columns.items()}


def test_one_position_and_opposite_signals():
    market = tiny_market([(100, 101, 99, 100)] * 3 + [(100, 106, 99, 100)] + [(100, 101, 99, 100)] * 6)
    both = orders(at=[0, 0], side=[1, -1], stop=[95.0, 107.0], target=[105.0, 90.0])
    assert trade(market, both).empty                                    # they cancel
    same = trade(market, orders(at=[0, 0, 2, 3, 4], side=[1] * 5))
    assert same["at"].tolist() == [0, 4] and same["out"].tolist() == [3, 9]
    assert same["reason"].tolist() == [TARGET, TIME]
    after_time = trade(market, orders(at=[4, 6], side=[1, 1], limit=[6, 9]))
    assert after_time["at"].tolist() == [4, 6]                          # out at that open, in at the same
    assert len(trade(market, orders(at=[0, 0, 2, 3, 4], side=[1] * 5), one_at_a_time=False)) == 5


def test_accounting_matches_a_hand_calculation():
    minutes = ticks(1, end="2010-08-31")
    minutes.iloc[2000:, minutes.columns.get_loc("instrument_id")] = 2
    cfg = replace(CFG, timeframes=("1h",))
    market = Market(minutes, candles(minutes), cfg)
    o = minutes["open"].to_numpy()
    trades = pd.DataFrame({"signal": [0, 1], "at": [100, 1900], "out": [700, 2100], "side": [1, -1],
                           "entry": o[[100, 1900]], "exit": o[[700, 2100]], "stop": o[[100, 1900]] * [0.99, 1.02], "reason": TIME})
    done = add_results(market, trades, cfg)
    first, second = o[700] / o[100] - 1, 1 - o[2100] / o[1900]
    assert done["rolls"].tolist() == [0, 1]
    assert done["net"].tolist() == pytest.approx([first - 2 * COST_PER_SIDE, second - 4 * COST_PER_SIDE])
    assert done["r"].tolist() == pytest.approx([done["net"][0] / 0.01, done["net"][1] / 0.02])
    daily = daily_returns(market, trades, cfg)
    assert daily.sum() == pytest.approx(done["net"].sum())
    assert (daily != 0).sum() > 5 and len(daily) == len(market.sessions)


def test_orders_follow_the_course():
    minutes = ticks(2)
    bars, cfg = candles(minutes), replace(CFG, timeframes=("1h",))
    market = Market(minutes, bars, cfg)
    signals = collect(market, cfg)
    placed = place(market, signals, cfg)
    hits = [h for h in find_patterns(bars["1h"]) if h.breakout_atr is not None]
    assert len(hits) == len(signals) > 60
    frame = bars["1h"]
    for k, at in enumerate(placed["at"]):
        h = hits[placed["signal"][k]]
        assert minutes.index[at] == frame.index[h.end + 1]              # next candle's open
        assert placed["price"][k] == frame["open"].iloc[h.end + 1]
        assert placed["stop"][k] == pytest.approx(h.stop)
        assert abs(placed["target"][k] / placed["price"][k] - 1) == pytest.approx(abs(h.target / h.entry - 1))
        assert minutes.index[placed["limit"][k]] == frame.index[h.end + 1 + 3 * (h.end - h.start)]
    from_line = place(market, signals, replace(cfg, target_from="line"))
    for k in range(len(from_line["at"])):
        h = hits[from_line["signal"][k]]
        assert from_line["target"][k] == pytest.approx(h.lines[0][-1][1] + h.target - h.entry)


def test_a_dying_contract_is_not_traded():
    minutes = ticks(2)
    cfg = replace(CFG, timeframes=("1h",))
    market = Market(minutes, candles(minutes), cfg)
    placed = place(market, collect(market, cfg), cfg)
    bar = market.frames[0].first_minute.searchsorted(placed["at"][20]) - 1
    start = market.frames[0].first_minute[bar - 9]
    minutes.iloc[start:placed["at"][20], minutes.columns.get_loc("volume")] = 1.0
    thin = Market(minutes, candles(minutes), cfg)
    assert placed["at"][20] not in place(thin, collect(thin, cfg), cfg)["at"]


def test_the_future_does_not_change_the_past():
    minutes = ticks(4, end="2012-12-31")
    changed = minutes.copy()
    cut = len(minutes) * 2 // 3
    prices = ["open", "high", "low", "close"]
    changed.iloc[cut:, [changed.columns.get_loc(k) for k in prices]] *= np.linspace(1, 2, len(minutes) - cut)[:, None]
    a, b = (run_study(m, candles(m), CFG, with_placebo=False)["trades"] for m in (minutes, changed))
    a, b = a[a["out"] < cut - 92], b[b["out"] < cut - 92]
    assert len(a) > 20
    pd.testing.assert_frame_equal(a.drop(columns="signal"), b.drop(columns="signal"))


def test_placebo_keeps_hour_side_and_relative_stops():
    minutes = ticks(5)
    market = Market(minutes, candles(minutes), CFG)
    signals = collect(market, CFG)
    real, fake = place(market, signals, CFG), place(market, signals, CFG, shift=30)
    assert 0.9 < len(fake["at"]) / len(real["at"]) < 1.1
    where = {s: k for k, s in enumerate(real["signal"])}
    clock = minutes.index.tz_convert("America/New_York")
    same = 0
    for k, s in enumerate(fake["signal"]):
        if s in where:
            j = where[s]
            assert fake["side"][k] == real["side"][j] and fake["at"][k] != real["at"][j]
            same += clock[fake["at"][k]].hour == clock[real["at"][j]].hour
    assert same > 0.95 * len(where.keys() & set(fake["signal"]))


def test_finds_a_planted_edge():
    minutes = ticks(3, edge=0.0002)
    result = run_study(minutes, candles(minutes), CFG)
    assert sharpe(result["returns"]) > 0.8 and result["placebo_p"] < 0.02
    assert result["trades"]["r"].mean() > 0.1
    table = groups(result["market"], result["signals"], CFG)
    assert table.loc["all signals", "mean_r"] > 0.1


@pytest.mark.parametrize("drift", [0.0, 0.00002])
def test_placebo_is_calibrated(drift):
    # No edge, with or without a rising market: p-values are spread out.
    ps = []
    for seed in range(40, 48):
        minutes = ticks(seed, end="2012-06-30", drift=drift)
        ps.append(run_study(minutes, candles(minutes), replace(CFG, placebo_runs=60))["placebo_p"])
    assert sum(p < 0.05 for p in ps) <= 2
    assert 0.2 < np.mean(ps) < 0.8


@pytest.mark.parametrize("change, message", [
    ({"chapters": [1, 16]}, "chapters"), ({"chapters": []}, "chapters"),
    ({"timeframes": ["7m"]}, "timeframes"), ({"root": "CL"}, "root"),
    ({"study": {"time_limit": 3}}, "study needs"),
])
def test_validator_rejects(change, message):
    with pytest.raises(P.SpecError, match=message):
        P.validate_spec({**P.load_spec(DOC), **change})


def test_runner_writes_a_full_report_on_synthetic_data(monkeypatch):
    from runners import run_preregistered as R
    spec = P.load_spec(DOC)
    spec["study"] = {**spec["study"], "placebo_runs": 200}
    minutes = ticks(3, edge=0.0002)
    monkeypatch.setattr(R, "load_minutes", lambda root: minutes)
    monkeypatch.setattr(R, "load_candles", lambda root, tf: resample(minutes, tf))
    status, payload, lines = R.run_chart_patterns(spec, DOC, {"commit": "x", "committed_at": "y"})
    text = "\n".join(lines)
    assert status in {"passed", "failed"} and len(payload["criteria"]) == 4
    assert "target from the broken line" in text and "engulfing (chapter 15), 4h" in text and "arc: not yet" in text
    json.dumps(payload, default=P.np_float)
