"""Every detector fires on a hand-drawn example, never looks ahead, and
its bearish twin is its exact mirror."""

import numpy as np
import pandas as pd
import pytest

from research.candles import OHLC, PATTERNS, detect

# Hand-drawn (open, high, low, close) candles, following a 25-candle
# trend that ends at a close of 100 with bodies of 1 and ranges of 2.
# Keyed by definition; for flipped patterns the chart is turned over.
BLACK = (100, 100.3, 97.5, 98)
BIG_BLACK = (100, 100.2, 96.8, 97)
BLACK_MARUBOZU = (100, 100.05, 97.95, 98)
REST = [(100, 104.2, 99.8, 104), (103.5, 103.7, 102.8, 103), (103, 103.1, 102.3, 102.5), (102.5, 102.7, 101.8, 102)]
EXAMPLES = {
    "_long_candle": ("down", [(100, 104.2, 99.8, 104)]),
    "_marubozu": ("down", [(100, 102.05, 99.95, 102)]),
    "_long_lower_wick": ("down", [(100, 100.5, 98.5, 100.5)]),
    "_hammer": ("down", [(100, 100.5, 98.5, 100.5)]),
    "_dragonfly": ("down", [(100, 100.1, 98.5, 100.1)]),
    "_hanging_man": ("up", [(100, 100.5, 98.5, 100.5), (100.4, 100.6, 99, 99.5)]),
    "_belt_hold": ("down", [(99, 101.2, 98.95, 101)]),
    "_inverse_shooting_star": ("down", [(99.5, 99.55, 98, 99.2)]),
    "_piercing": ("down", [BLACK, (97, 99.6, 96.8, 99.5)]),
    "_harami": ("down", [BLACK, (98.5, 99.5, 98.2, 99)]),
    "_engulfing": ("down", [(100, 100.3, 99, 99.5), (99.3, 101.5, 99, 101)]),
    "_kicking": ("down", [BLACK_MARUBOZU, (101, 103.05, 100.95, 103)]),
    "_separating_lines": ("up", [(100, 100.5, 98.5, 99), (100, 102.3, 99.95, 102)]),
    "_on_neck": ("down", [BLACK, (97, 97.6, 96.8, 97.45)]),
    "_tweezer": ("down", [(100, 100.5, 98, 99), (99, 100, 98, 99.5)]),
    "_morning_star": ("down", [BLACK, (97.5, 97.9, 96.9, 97.2), (97.3, 99.8, 97.1, 99.5)]),
    "_doji_star": ("down", [BLACK, (97.5, 98, 97, 97.55)]),
    "_morning_doji_star": ("down", [BLACK, (97.5, 98, 97, 97.55), (97.6, 99, 97.4, 98.8)]),
    "_abandoned_baby": ("down", [BLACK, (97, 97.3, 96.7, 97.05), (97.6, 99.5, 97.5, 99)]),
    "_tri_star": ("down", [(100, 100.5, 99.5, 100.05), (99.5, 99.8, 99, 99.55), (99.8, 100.2, 99.4, 99.9)]),
    "_stick_sandwich": ("down", [BLACK_MARUBOZU, (98.5, 100, 98.3, 99.5), (100, 100.05, 97.95, 98.02)]),
    "_three_soldiers": ("down", [(98, 100.2, 97.8, 100), (99.5, 101.9, 99.3, 101.7), (101, 103.3, 100.8, 103.1)]),
    "_three_methods": ("up", REST + [(102.2, 105.2, 102, 105)]),
    "_gap_formation": ("up", REST + [(103, 105.8, 102.9, 105.5)]),
    "_mat_hold": ("up", [(100, 102.2, 99.8, 102), (103, 103.2, 102.3, 102.5), (102.4, 102.5, 101.7, 101.9),
                         (101.9, 102, 101.2, 101.4), (101.5, 104.3, 101.3, 104)]),
    "_breakaway": ("down", [BIG_BLACK, (96, 96.2, 95.3, 95.5), (95.5, 95.6, 94.9, 95), (95, 95.1, 94.3, 94.5),
                            (94.5, 96.8, 94.4, 96.5)]),
    "_inverse_two_crows": ("down", [BIG_BLACK, (96, 96.6, 95.8, 96.5), (96.2, 98.7, 96, 98.5)]),
    "_concealing_swallow": ("down", [BLACK_MARUBOZU, (98, 98.05, 95.95, 96), (95.5, 96.8, 95.3, 95.3),
                                     (97, 97.05, 94.95, 95)]),
    "_three_line_strike": ("up", [(100, 101.2, 99.8, 101), (101, 102.2, 100.8, 102), (102, 103.2, 101.8, 103),
                                  (103.5, 103.7, 99.3, 99.5)]),
    "_window": ("up", [(100, 101.2, 99.8, 101), (102, 103.2, 101.5, 103)]),
    "_inverse_gap_two_crows": ("down", [BIG_BLACK, (95.8, 96.3, 95.7, 96.2), (95.5, 96.8, 95.4, 96.5)]),
    "_ladder_bottom": ("down", [(100, 100.2, 98.8, 99), (99.5, 99.7, 97.8, 98), (98.5, 98.7, 96.8, 97),
                                (96.9, 98, 96.7, 96.8), (97, 99, 96.9, 98.8)]),
    "_inverse_deliberation": ("down", [(100, 100.2, 97.8, 98), (98, 98.2, 95.8, 96), (95.2, 95.8, 95, 95.5)]),
    "_short_candle": ("down", [(100, 100.2, 99.4, 99.5)]),
    "_spinning_top": ("down", [(100, 100.6, 99, 99.6)]),
    "_high_wave": ("down", [(100, 101, 98.7, 99.7)]),
    "_doji": ("down", [(100, 100.8, 99.2, 100.05)]),
}


def chart(trend: str, candles: list[tuple], flip: bool = False) -> pd.DataFrame:
    rows = []
    for i in range(24, -1, -1):
        if trend == "down":
            close = 100 + 0.5 * i
            rows.append((close + 1, close + 1.5, close - 0.5, close))
        else:
            close = 100 - 0.5 * i
            rows.append((close - 1, close + 0.5, close - 1.5, close))
    df = pd.DataFrame(rows + list(candles), columns=OHLC, dtype=float)
    return upside_down(df) if flip else df


def upside_down(df: pd.DataFrame, pivot: float = 1000.0) -> pd.DataFrame:
    return pd.DataFrame({"open": pivot - df["open"], "high": pivot - df["low"],
                         "low": pivot - df["high"], "close": pivot - df["close"]})


def random_walk(n: int = 4000, seed: int = 7) -> pd.DataFrame:
    """Gappy random candles on a 0.25 grid, so ties and gaps occur."""
    rng = np.random.default_rng(seed)
    close = 1000 + np.cumsum(rng.normal(0, 1, n))
    open_ = np.r_[1000, close[:-1]] + rng.normal(0, 0.4, n)
    high = np.maximum(open_, close) + rng.exponential(0.4, n)
    low = np.minimum(open_, close) - rng.exponential(0.4, n)
    return (pd.DataFrame({"open": open_, "high": high, "low": low, "close": close}) * 4).round() / 4


@pytest.mark.parametrize("name", PATTERNS)
def test_fires_on_its_textbook_example(name):
    pattern = PATTERNS[name]
    trend, candles = EXAMPLES[pattern.fn.__name__]
    df = chart(trend, candles, flip=pattern.flip)
    assert (df["high"] >= df[["open", "close"]].max(axis=1)).all()
    assert (df["low"] <= df[["open", "close"]].min(axis=1)).all()
    assert detect(df)[name].iloc[-1]


def test_trend_patterns_need_the_right_trend():
    trend, candles = EXAMPLES["_engulfing"]
    assert not detect(chart("up", candles))["engulfing_bullish"].iloc[-1]


def test_never_looks_ahead():
    df = random_walk(600)
    full = detect(df)
    for cut in (50, 200, 431):
        pd.testing.assert_frame_equal(detect(df.iloc[:cut]), full.iloc[:cut])


def test_bearish_twins_mirror_the_bullish_ones():
    df = random_walk()
    normal, turned = detect(df), detect(upside_down(df))
    pairs = 0
    for a, pa in PATTERNS.items():
        for b, pb in PATTERNS.items():
            if pa.fn is pb.fn and not pa.flip and pb.flip:
                assert (normal[a].to_numpy() == turned[b].to_numpy()).all(), (a, b)
                assert pa.direction == -pb.direction
                pairs += 1
    assert pairs == 21


def test_price_scale_does_not_matter():
    df = random_walk()
    pd.testing.assert_frame_equal(detect(df), detect(df * 2.0))


def test_warmup_is_false_not_missing():
    out = detect(random_walk(12))
    assert out.dtypes.eq(bool).all()
