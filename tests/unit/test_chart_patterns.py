"""Every course pattern is found on a drawn example, its mirror image
gives the twin, the finder never looks ahead, and near-misses that break
the course's rules are rejected."""

import numpy as np
import pandas as pd
import pytest

from research import chart_patterns
from research.chart_patterns import PATTERNS, TWINS, average_range, find_patterns, find_swings, relative_volume

# (bar, price) corners of the path, upward-breakout orientation. A long
# quiet lead-in comes first, then the trend, the pattern, the breakout.
DRAWN = {
    "flag": [(0, 100), (40, 100), (60, 124), (64, 118), (68, 122), (72, 116), (76, 120), (80, 114), (86, 126)],
    "horizontal": [(0, 100), (40, 100), (60, 124), (64, 118), (68, 124), (72, 118), (76, 124), (80, 118), (86, 130)],
    "symmetric": [(0, 100), (40, 100), (60, 130), (68, 114), (76, 127.6), (84, 116.4), (92, 125.2), (100, 118.8), (107, 130)],
    "broadening": [(0, 100), (40, 100), (60, 124), (66, 118), (74, 127), (84, 115), (96, 136)],
    "channel": [(0, 160), (40, 160), (60, 130), (66, 138), (74, 126), (82, 134), (90, 122), (98, 130), (106, 118), (118, 136)],
    "wedge": [(0, 160), (40, 160), (60, 124), (68, 136), (78, 120), (86, 127), (94, 117), (102, 128)],
    "head": [(0, 160), (40, 160), (60, 130), (66, 138), (76, 120), (86, 138), (92, 130), (102, 146)],
    "double": [(0, 160), (40, 160), (60, 120), (70, 130), (80, 120), (92, 136)],
}


def path_to_bars(corners, seed=0) -> pd.DataFrame:
    bars, prices = zip(*corners)
    path = np.interp(np.arange(bars[-1] + 1), bars, prices)
    open_ = np.r_[path[0], path[:-1]]
    rng = np.random.default_rng(seed)
    wick = 0.3 + 0.2 * rng.random((2, len(path)))
    return pd.DataFrame({"open": open_, "high": np.maximum(open_, path) + wick[0],
                         "low": np.minimum(open_, path) - wick[1], "close": path, "volume": 100.0})


def arc_corners():
    """A fall that slows down inside a curved band, then a jump."""
    curve = lambda u: 150 - 40 * u + 20 * u * u
    corners = [(0, 190), (40, 190), (60, curve(0.0))]
    for k in range(1, 8):
        corners.append((60 + 8 * k, curve(k / 7) + (8 if k % 2 else 0)))
    if corners[-1][1] > corners[-2][1]:             # must end on a low
        corners.append((60 + 64, curve(8 / 7)))
    return corners + [(corners[-1][0] + 8, corners[-1][1] + 22)]


DRAWN["arc"] = arc_corners()


def upside_down(df: pd.DataFrame) -> pd.DataFrame:
    return df.assign(open=300 - df["open"], high=300 - df["low"], low=300 - df["high"], close=300 - df["close"])


def random_walk(n=6000, seed=3) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 1000 + np.cumsum(rng.normal(0, 1, n))
    open_ = np.r_[1000, close[:-1]] + rng.normal(0, 0.1, n)
    return pd.DataFrame({"open": open_, "high": np.maximum(open_, close) + rng.exponential(0.4, n),
                         "low": np.minimum(open_, close) - rng.exponential(0.4, n), "close": close,
                         "volume": rng.integers(50, 150, n).astype(float)})


def names(hits) -> set[str]:
    return {h.pattern for h in hits}


def test_all_fifteen_chapters_are_covered():
    assert {p.number for p in PATTERNS.values()} == set(range(1, 16))
    assert set(DRAWN) == set(TWINS)
    twins = {name for pair in TWINS.values() for name in pair}
    assert twins | {"engulfing_up", "engulfing_down"} == set(PATTERNS)


@pytest.mark.parametrize("shape", DRAWN)
def test_drawn_example_and_its_mirror(shape):
    df = path_to_bars(DRAWN[shape])
    up_name, down_name = TWINS[shape]
    hit = next(h for h in find_patterns(df) if h.pattern == up_name)
    assert hit.end > DRAWN[shape][-2][0]                            # only after the last turn
    assert hit.direction == PATTERNS[up_name].direction == 1
    assert hit.stop < hit.entry < hit.target
    twin = next(h for h in find_patterns(upside_down(df)) if h.pattern == down_name)
    assert (twin.start, twin.end, twin.direction) == (hit.start, hit.end, -1)
    assert twin.stop == pytest.approx(300 - hit.stop) and twin.target == pytest.approx(300 - hit.target)


@pytest.mark.parametrize("shape", DRAWN)
def test_no_signal_without_a_breakout(shape):
    df = path_to_bars(DRAWN[shape])
    end = next(h.end for h in find_patterns(df) if h.pattern == TWINS[shape][0])
    assert TWINS[shape][0] not in names(find_patterns(df.iloc[:end]))


def test_targets_and_stops_follow_the_course():
    def hit(shape):
        return next(h for h in find_patterns(path_to_bars(DRAWN[shape])) if h.pattern == TWINS[shape][0])
    flag, head, double = hit("flag"), hit("head"), hit("double")
    assert flag.target - flag.entry == pytest.approx(24, abs=1.5)       # the flagpole
    assert 111 < flag.stop < 113.6                                      # below the flag, with a margin
    assert head.target - head.entry == pytest.approx(18, abs=1.5)       # head to neckline
    assert head.stop == pytest.approx(130, abs=1)                       # below the right shoulder
    assert double.target - double.entry == pytest.approx(10, abs=1.5)
    assert double.stop == pytest.approx(120, abs=1)                     # below the second bottom


NEAR_MISSES = [
    ("flag", [(0, 122), (40, 118), (60, 124)] + DRAWN["flag"][3:], "no flagpole"),
    ("flag", DRAWN["flag"][:3] + [(64, 114), (68, 121), (72, 111), (76, 118), (80, 108), (87, 126)], "gives back most of the pole"),
    ("channel", [(0, 160), (40, 160), (60, 130), (68, 138), (78, 124), (88, 132), (98, 118), (112, 140)], "two touches"),
    ("head", [(0, 160), (40, 160), (60, 120), (66, 138), (76, 120), (86, 138), (92, 120), (102, 146)], "no head"),
    ("double", [(0, 160), (40, 160), (60, 120), (70, 130), (80, 125), (92, 136)], "bottoms not level"),
    ("horizontal", DRAWN["horizontal"][:3] + [(66, 118), (72, 124), (78, 118), (84, 130)], "only 2+2 touches"),
    ("flag", DRAWN["flag"][:3] + [(64, 116), (68, 121.5), (72, 114.8), (76, 119), (80, 113.5), (85, 123)], "narrows: a pennant"),
    ("flag", DRAWN["flag"][:3] + [(66, 118), (72, 122), (78, 116), (84, 120), (90, 114), (96, 126)], "outlasts its pole"),
    ("symmetric", DRAWN["symmetric"][:3] + [(68, 114), (80, 127), (92, 118), (100, 130)], "only 2+2 touches"),
    ("symmetric", [(0, 80), (40, 80), (60, 130), (68, 106), (76, 127.5), (84, 112), (92, 125), (100, 118), (106, 132)], "lopsided"),
    ("broadening", DRAWN["broadening"][:-1] + [(120, 150)], "breaks out too late"),
    ("double", [(0, 100), (40, 100), (60, 120), (70, 130), (80, 120), (92, 136)], "no decline before"),
    ("double", [(0, 160), (40, 160), (60, 121), (68, 130), (76, 120), (84, 130), (92, 120.3), (104, 136)], "a third bottom"),
    ("double", [(0, 160), (40, 160), (60, 120), (61, 130), (80, 120), (92, 136)], "turns within one candle"),
    ("broadening", DRAWN["broadening"][:3] + [(66, 120), (74, 127), (84, 113), (96, 140)], "one jump, no waves"),
    ("wedge", [(0, 160), (40, 160), (60, 120), (68, 136), (78, 119.6), (86, 128), (94, 119.2), (102, 132)], "one side is flat"),
    ("head", DRAWN["head"][:4] + [(72, 120), (90, 138), (100, 130), (110, 146)], "lopsided in time"),
    ("head", DRAWN["head"][:-1] + [(118, 137), (124, 146)], "shoulder drags on"),
]


@pytest.mark.parametrize("shape, corners, why", NEAR_MISSES)
def test_near_misses_are_rejected(shape, corners, why):
    assert TWINS[shape][0] not in names(find_patterns(path_to_bars(corners))), why


def test_a_narrowing_channel_is_a_wedge():
    corners = [(0, 170), (40, 170), (60, 130), (66, 139), (74, 126), (82, 133.5), (90, 122.3), (98, 128), (106, 118.5), (116, 134)]
    found = names(find_patterns(path_to_bars(corners)))
    assert "falling_wedge" in found and "falling_channel" not in found


def test_a_straight_channel_is_no_arc():
    assert not {"arc_up", "arc_down"} & names(find_patterns(path_to_bars(DRAWN["channel"])))


def arc_hit(bend):
    """An arc whose lowest point lies at ``bend`` (1 = at its end)."""
    curve = lambda u: 150 + 20 * ((u - bend) ** 2 - bend ** 2) / bend ** 2
    corners = [(0, 200), (40, 200)] + [(60 + 8 * k, curve(k / 8) + (12 if k % 2 else 0)) for k in range(9)]
    hits = find_patterns(path_to_bars(corners + [(132, corners[-1][1] + 28)]))
    return next(h for h in hits if h.pattern == "arc_up")


def test_arcs_say_whether_they_turned_over():
    assert arc_hit(0.5).turned is True                                  # peak in the middle
    assert arc_hit(0.7).turned is True
    assert arc_hit(1.0).turned is False
    assert all(h.turned is None for h in find_patterns(path_to_bars(DRAWN["channel"])))


def test_one_long_wick_does_not_make_a_broadening_triangle():
    df = path_to_bars([(0, 100), (40, 100), (60, 124), (66, 118), (74, 127), (84, 120), (96, 136)])
    assert "broadening_triangle_up" not in names(find_patterns(df))
    df.loc[84, "low"] = 112.0                                           # one spike
    assert "broadening_triangle_up" not in names(find_patterns(df))


def test_breakout_depth_is_reported_not_required():
    df = path_to_bars(DRAWN["horizontal"])
    hit = next(h for h in find_patterns(df) if h.pattern == "horizontal_flag_up")
    top = hit.lines[0][-1][1]
    assert hit.breakout_atr == pytest.approx((hit.entry - top) / average_range(df)[hit.end - 1])
    assert hit.breakout_atr > 0
    move = abs(df["close"] - df["open"]).iloc[hit.end]
    assert hit.body_atr == pytest.approx(move / average_range(df)[hit.end - 1])


def test_a_line_that_comes_to_price_is_a_passive_breakout():
    def hit(corners):
        return next(h for h in find_patterns(path_to_bars(corners)) if h.pattern == "falling_channel")
    assert hit(DRAWN["channel"]).passive is False
    assert hit(DRAWN["channel"][:-1] + [(110, 125), (130, 125)]).passive is True


def test_a_shoulder_is_more_than_one_wick(monkeypatch):
    df = path_to_bars(DRAWN["head"][:2] + [(60, 135)] + DRAWN["head"][3:])
    df.loc[60, "low"] = 130.0
    assert "inverse_head_shoulders" not in names(find_patterns(df))
    monkeypatch.setattr(chart_patterns, "SHOULDER_WICK", 9)
    assert "inverse_head_shoulders" in names(find_patterns(df))


def test_two_wicks_are_no_double_bottom():
    df = path_to_bars(DRAWN["double"][:2] + [(60, 124), (70, 130), (80, 124), (92, 136)])
    df.loc[60, "low"] = 120.0
    assert "double_bottom" not in names(find_patterns(df))              # uneven: one spike
    df.loc[80, "low"] = 120.0
    assert "double_bottom" not in names(find_patterns(df))              # level, but only wicks
    df.loc[80, ["low", "close"]] = 120.0
    df.loc[81, ["open", "low"]] = 120.0
    assert "double_bottom" in names(find_patterns(df))                  # one of them is real


def test_gap_breakouts_are_marked():
    df = path_to_bars(DRAWN["horizontal"])
    hit = next(h for h in find_patterns(df) if h.pattern == "horizontal_flag_up")
    assert hit.gapped is False
    df.loc[hit.end, ["open", "high"]] = hit.entry - 0.1, hit.entry + 0.3
    assert next(h for h in find_patterns(df) if h.pattern == "horizontal_flag_up").gapped is True


def test_a_shallow_double_bottom_is_noise(monkeypatch):
    monkeypatch.setattr(chart_patterns, "DOUBLE_ATR", 99)
    assert "double_bottom" not in names(find_patterns(path_to_bars(DRAWN["double"])))


def test_nearly_flat_wedges_are_marked():
    corners = [(0, 160), (40, 160), (60, 120), (68, 136), (78, 118.6), (86, 128), (94, 117.4), (102, 132)]
    assert next(h for h in find_patterns(path_to_bars(corners)) if h.pattern == "falling_wedge").flat_side is True
    assert next(h for h in find_patterns(path_to_bars(DRAWN["wedge"])) if h.pattern == "falling_wedge").flat_side is False


def test_one_breakout_is_not_both_channel_and_wedge():
    hits = find_patterns(random_walk(n=12000, seed=4))
    ends = lambda kind: {(h.end, h.direction) for h in hits if h.pattern.endswith(kind)}
    assert ends("channel") and ends("wedge") and not ends("channel") & ends("wedge")


def test_a_chart_upside_down_gives_exactly_the_twins():
    df = random_walk()
    twin = {a: b for pair in [*TWINS.values(), ("engulfing_up", "engulfing_down")] for a, b in (pair, pair[::-1])}
    # Whole numbers keep both charts exactly equal, without rounding noise.
    df[["open", "high", "low", "close"]] = (df[["open", "high", "low", "close"]] * 1024).round()
    prices = df[["open", "high", "low", "close"]]
    flipped = df.assign(open=-prices["open"], high=-prices["low"], low=-prices["high"], close=-prices["close"])
    seen, mirrored = find_patterns(df), find_patterns(flipped)
    key = lambda h, name: (h.end, name, h.start, tuple(s.bar for s in h.swings), h.passive, h.turned, h.flat_side)
    assert len(seen) > 50
    assert sorted(key(h, twin[h.pattern]) for h in seen) == sorted(key(h, h.pattern) for h in mirrored)
    assert sorted(h.reward_risk for h in seen) == pytest.approx(sorted(h.reward_risk for h in mirrored))


def test_volume_is_compared_with_the_same_hour():
    index = pd.date_range("2024-01-01", periods=24 * 30, freq="h", tz="UTC")
    volume = pd.Series(np.where(index.hour == 14, 1000.0, 10.0), index=index)
    ratio = relative_volume(pd.DataFrame({"volume": volume}))
    assert ratio.dropna().eq(1.0).all() and len(ratio.dropna()) == 24 * 10
    late = index.where(np.arange(len(index)) != 700, index + pd.Timedelta(minutes=3))
    ratio = relative_volume(pd.DataFrame({"volume": volume.to_numpy()}, index=late))
    assert ratio.iloc[700] == 1.0                                       # first trade at 04:03


@pytest.mark.parametrize("why, rule, relaxed", [
    ("gives back most of the pole", "POLE_GIVEBACK", 9), ("outlasts its pole", "FLAG_MAX_POLES", 9),
    ("narrows: a pennant", "FLAG_WIDTH", 0.01), ("lopsided", "TRIANGLE_SKEW", 99),
    ("breaks out too late", "MAX_WAIT", 99), ("no head", "SHOULDER_MIN", -1), ("bottoms not level", "DOUBLE_TOL", 9),
    ("turns within one candle", "DOUBLE_TURN", 0), ("one jump, no waves", "BROADEN_MAX", 99),
    ("a third bottom", "SAME_LEVEL", -9), ("one side is flat", "WEDGE_SLOPE", 0),
    ("lopsided in time", "SHOULDER_TIME", 9), ("shoulder drags on", "MAX_WAIT", 99),
])
def test_near_misses_fail_for_the_stated_reason(monkeypatch, why, rule, relaxed):
    shape, corners = next((s, c) for s, c, reason in NEAR_MISSES if reason == why)
    monkeypatch.setattr(chart_patterns, rule, relaxed)
    assert TWINS[shape][0] in names(find_patterns(path_to_bars(corners)))


def test_a_close_on_the_wrong_side_cancels():
    corners = DRAWN["horizontal"][:-1] + [(82, 121), (86, 110), (96, 132)]
    assert "horizontal_flag_up" not in names(find_patterns(path_to_bars(corners)))


def test_engulfing_needs_a_known_zone():
    corners = [(0, 130), (30, 130), (45, 110), (60, 126), (75, 111)]
    df = path_to_bars(corners)
    df.loc[len(df)] = [110.8, 113.4, 110.4, 113.2, 300.0]               # swallows the last red candle
    hit = next(h for h in find_patterns(df) if h.pattern == "engulfing_up")
    assert hit.end == len(df) - 1 and hit.stop == 110.4
    assert hit.swings[0].bar == pytest.approx(45, abs=1)
    doji = df.copy()
    doji.loc[75, "open"] = doji.loc[75, "close"] + 0.05                 # nothing to swallow
    assert "engulfing_up" not in names(find_patterns(doji))
    lower = [(0, 130), (30, 130), (45, 118), (60, 126), (75, 111)]      # earlier low far above
    df2 = path_to_bars(lower)
    df2.loc[len(df2)] = df.iloc[-1]
    assert "engulfing_up" not in names(find_patterns(df2))


def test_never_looks_ahead():
    df = random_walk(seed=10)
    full = find_patterns(df)
    assert len(names(full)) >= 12                                       # most detectors; the rest below
    for cut in (1500, 3000, 4500, 5200):
        # repr: exact, but a missing early volume (nan) equals itself
        assert repr(find_patterns(df.iloc[:cut])) == repr([h for h in full if h.end < cut])


@pytest.mark.parametrize("shape", DRAWN)
@pytest.mark.parametrize("flipped", [False, True])
def test_later_candles_change_nothing(shape, flipped):
    df = path_to_bars(DRAWN[shape])
    df = upside_down(df) if flipped else df
    end = next(h.end for h in find_patterns(df) if h.pattern == TWINS[shape][flipped])
    known = find_patterns(df.iloc[:end + 1])
    assert TWINS[shape][flipped] in names(known)
    for drift in (-3, 3):
        level = df["close"].iloc[end] + drift * np.arange(1, 31)
        later = pd.DataFrame({"open": level, "high": level + 1, "low": level - 1, "close": level, "volume": 500.0})
        both = pd.concat([df.iloc[:end + 1], later], ignore_index=True)
        assert [h for h in find_patterns(both) if h.end <= end] == known


def test_hits_are_consistent():
    df = random_walk(seed=8)
    for h in find_patterns(df):
        assert h.start < h.end and h.entry == df["close"].iloc[h.end]
        assert (h.entry - h.stop) * h.direction > 0 and (h.target - h.entry) * h.direction > 0
        assert all(s.confirmed <= h.end for s in h.swings)


def test_swings_alternate_and_are_true_extremes():
    df = random_walk(seed=5)
    h, l = df["high"].to_numpy(), df["low"].to_numpy()
    swings = find_swings(h, l, average_range(df), 1.5)
    assert len(swings) > 200
    for a, b in zip(swings, swings[1:]):
        assert a.side == -b.side and a.bar < b.bar and a.confirmed <= b.confirmed
        between = slice(a.bar + 1, b.bar + 1)
        assert b.price == (h[between].max() if b.side > 0 else l[between].min())
