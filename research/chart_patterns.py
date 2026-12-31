"""Chart pattern finder: the 15 formations of the user's course
("15 gyertyaalakzat").

The course gives shapes and almost no numbers. The numbers below were
fixed from the course's text and drawings, before any outcome was looked
at. This module never looks at what happened after a signal.

How it works:

- **Turning points.** A swing high is confirmed once price has fallen
  ``swing_atr`` average ranges (ATR 14) from it, a swing low the other
  way round. Flags are "short" and "narrow" in the course, so they use a
  finer scale (``FLAG_SCALE``).
- **One definition per shape,** written for the UPWARD breakout; the
  downward twin is found on the chart turned upside down.
- **Two lines** are fitted through the last 2-4 swing highs and lows.
  Their slopes and the change in their distance name the shape. All
  slopes are relative to the pattern's largest height.
- **Prior trend.** The move into the pattern must be large compared with
  the pattern AND reach a new high (or low) of the last 30 candles;
  otherwise a rebound inside a decline would pass for an uptrend.
- **Breakout.** Every pattern counts only when a candle CLOSES beyond
  the line, as the course demands. A close beyond the opposite line
  first cancels it.

Where the course contradicts itself:

- Broadening triangle: titled "bearish", drawn bullish. Its instruction
  ("follow the prior trend") is used, both ways.
- The arc: titled "continuation", but the text ("breaks against the
  prior trend") and the drawing show a reversal. Reversal it is. The
  text lets the arc turn over, the drawing breaks while both edges still
  rise. Both are accepted; ``turned`` tells them apart.
- Channels need three touches per side (the text), although the drawing
  shows two on one of them.

The course asks for a target as large as the pattern but not from where.
Here it is measured from the entry, not from the broken line; after a
very large breakout candle the two differ a lot.

Volume, the size of the breakout candle, how far it closes beyond the
line and whether price or the line did the moving are reported with each
hit and never used to reject one: they say how attractive a trade is,
not whether the shape is there. The shape is
judged from its swings alone, before the breakout candle is looked at.

The rules were tightened after the user rated random examples
(docs/research/chart_pattern_ratings.csv), again without any outcome.

Causal: a hit's ``end`` is the candle whose close completes it, and
nothing after ``end`` is used.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, NamedTuple, Optional

import numpy as np
import pandas as pd

from research.candles import Candles, detect

ATR_PERIOD = 14
SWING_ATR = 1.5
FLAG_SCALE = 2 / 3          # flags use swings this much finer

FLAT = 0.20                 # a line is flat if it moves < 20% of the height
PARALLEL = 1.5              # converging/diverging: width changes at least 1.5x
CHANNEL_WIDTH = 0.75        # a channel keeps its width; narrower is a wedge
WEDGE_SLOPE = 0.10          # a wedge's flatter side moves at least this much
TOUCH_TOL = 0.15            # a swing "touches" its line within 15% of the height
CLOSE_TOL = 0.10            # closes may stick out of the lines by 10%
TOUCH_SPREAD = 1 / 3        # a line's touches span a third of the pattern
APEX = 0.20                 # no breakout once the lines are this close
MIN_BARS = 10

TREND_BARS = 30             # prior trend: looked for in this many candles, or
TREND_HEIGHTS = 1.5         # the pattern's own length; at least 1.5x its height
POLE_BARS = 20              # flagpole: at most this long,
POLE_HEIGHTS = 2.0          # at least 2x the flag's height
POLE_ATR = 3.0              # and at least 3 average ranges;
POLE_GIVEBACK = 0.5         # the flag gives back at most half of it
POLE_SPEED = 0.30           # it covers at least 0.3 average ranges a candle
POLE_PULLBACK = 0.5         # one impulse: no counter-move above half of it
FLAG_MAX_BARS = 40
FLAG_MAX_POLES = 1.25       # the flag lasts at most 1.25x as long as its pole
FLAG_WIDTH = 0.70           # a flag keeps its width (else: pennant or wedge)
FLAG_STOP_ATR = 0.25        # the stop's distance beyond the flag

BROADEN_MAX = 4.0           # wider growth from 2+2 touches: one jump, no waves
TRIANGLE_SKEW = 2.0         # symmetric: one side at most 2x as steep
MAX_WICK_ATR = 2.0          # patterns 1-5: a longer wick is a spike, no swing
MAX_WAIT = 0.75             # and the breakout comes within 75% of their length

SHOULDER_TOL = 0.25         # shoulders level / neckline flat, vs head height
SHOULDER_MIN = 0.20         # the head sticks out at least this much
SHOULDER_TIME = 1.5         # one shoulder at most 1.5x as far from the head
SHOULDER_WICK = 0.55        # at most 55% of a shoulder is one candle's wick
DOUBLE_TOL = 0.15           # the two bottoms are level, vs pattern height
DOUBLE_ATR = 2.0            # at least this many average ranges high
DOUBLE_TURN = 2             # candles from the first bottom to the neckline
DOUBLE_WICK = 1 / 3         # not both bottoms are wicks longer than this
SAME_LEVEL = 0.25           # an earlier bottom this close: a zone, not a double

ARC_BEND = 0.25             # how far the arc bows from a straight line
ARC_SLOWDOWN = 0.5          # by its end the trend is half as steep, or reversed
ARC_EARLIEST = 0.35         # the arc's peak comes no earlier than this
ARC_GAIN = 0.20             # predicts left-out swings 20% better than a line
ARC_GAP = 0.25              # price comes this close to the arc's peak (heights)
ARC_TURNED = 0.85           # peak within the first 85%: the arc has turned over

ENGULFING_ATR = 0.5         # engulfing: smallest body, in average ranges;
ZONE_ATR = 0.5              #  distance from a support/resistance
ZONE_BARS = 100             # zone, i.e. a swing point of the last 100 candles

VOLUME_PERIOD = 20
BODY_PERIOD = 10


class Pattern(NamedTuple):
    number: int             # chapter in the course
    name_hu: str
    direction: int
    claimed: int            # the author's own "reliability", % (an opinion)


PATTERNS: dict[str, Pattern] = {
    "bull_flag": Pattern(1, "Emelkedő zászló", +1, 72),
    "bear_flag": Pattern(2, "Csökkenő zászló", -1, 67),
    "symmetric_triangle_up": Pattern(3, "Szimmetrikus háromszög", +1, 64),
    "symmetric_triangle_down": Pattern(3, "Szimmetrikus háromszög", -1, 64),
    "broadening_triangle_up": Pattern(4, "Táguló háromszög", +1, 62),
    "broadening_triangle_down": Pattern(4, "Táguló háromszög", -1, 62),
    "horizontal_flag_up": Pattern(5, "Vízszintes zászló", +1, 70),
    "horizontal_flag_down": Pattern(5, "Vízszintes zászló", -1, 70),
    "arc_down": Pattern(6, "Az ív", -1, 63),
    "arc_up": Pattern(6, "Az ív", +1, 63),
    "rising_channel": Pattern(7, "Emelkedő csatorna", -1, 64),
    "falling_channel": Pattern(8, "Csökkenő csatorna", +1, 63),
    "rising_wedge": Pattern(9, "Emelkedő ék", -1, 68),
    "falling_wedge": Pattern(10, "Csökkenő ék", +1, 69),
    "head_shoulders": Pattern(11, "Fej-váll", -1, 71),
    "inverse_head_shoulders": Pattern(12, "Fordított fej-váll", +1, 70),
    "double_top": Pattern(13, "Dupla csúcs", -1, 69),
    "double_bottom": Pattern(14, "Dupla alj", +1, 71),
    "engulfing_up": Pattern(15, "Elnyelő alakzat", +1, 72),
    "engulfing_down": Pattern(15, "Elnyelő alakzat", -1, 72),
}

# Upward-breakout shape -> (name as is, name when found upside down)
TWINS = {
    "flag": ("bull_flag", "bear_flag"),
    "symmetric": ("symmetric_triangle_up", "symmetric_triangle_down"),
    "broadening": ("broadening_triangle_up", "broadening_triangle_down"),
    "horizontal": ("horizontal_flag_up", "horizontal_flag_down"),
    "arc": ("arc_up", "arc_down"),
    "channel": ("falling_channel", "rising_channel"),
    "wedge": ("falling_wedge", "rising_wedge"),
    "head": ("inverse_head_shoulders", "head_shoulders"),
    "double": ("double_bottom", "double_top"),
}


class Swing(NamedTuple):
    bar: int
    price: float
    confirmed: int          # first candle at which this swing is known
    side: int               # +1 high, -1 low


@dataclass(frozen=True)
class Hit:
    pattern: str
    direction: int
    start: int              # first swing of the pattern
    end: int                # breakout candle; the signal exists at its close
    swings: tuple[Swing, ...]
    lines: tuple[tuple[tuple[float, float], ...], ...]  # (bar, price) polylines
    entry: float            # close of the breakout candle
    stop: float
    target: float
    body_atr: float         # breakout candle's body, in average ranges before it
    breakout_atr: Optional[float]  # close beyond the line, in the same unit
    passive: Optional[bool]  # the line moved to price more than price to the line
    gapped: Optional[bool]  # the breakout candle opened beyond the line
    volume_ratio: float     # breakout volume vs what is usual at that hour
    volume_trend: float     # the same, pattern's second half vs its first
    pennant: bool = False   # a triangle that also fits a flagpole
    turned: Optional[bool] = None  # arcs: did it turn over before breaking?
    flat_side: Optional[bool] = None  # wedges: one side nearly flat, as in a triangle

    @property
    def reward_risk(self) -> float:
        return abs(self.target - self.entry) / abs(self.entry - self.stop)


class _Shape(NamedTuple):
    """An unbroken pattern, in the upward-breakout orientation."""
    name: str
    upper: Callable[[float], float]
    lower: Callable[[float], float]
    height: float           # the course's price target, from the breakout
    stop: str               # "extreme", "last_low", "lower_line" or "flag"
    max_end: float = np.inf
    pennant: bool = False
    turned: Optional[bool] = None
    flat_side: Optional[bool] = None


def average_range(df: pd.DataFrame) -> np.ndarray:
    prev = df["close"].shift(1)
    true_range = np.maximum(df["high"], prev.fillna(df["high"])) - np.minimum(df["low"], prev.fillna(df["low"]))
    return true_range.rolling(ATR_PERIOD).mean().to_numpy()


def relative_volume(df: pd.DataFrame) -> pd.Series:
    """Volume vs the mean of the 20 candles before it at the same hour in
    New York (gold trades far more at some hours than at others)."""
    if isinstance(df.index, pd.DatetimeIndex) and df.index.tz is not None:
        # A candle is stamped with its first trade, which may come late.
        step = df.index.to_series().diff().median()
        local = df.index.tz_convert("America/New_York").tz_localize(None).floor(step)
        usual = df["volume"].groupby(local.hour * 60 + local.minute).transform(
            lambda v: v.rolling(VOLUME_PERIOD).mean().shift(1))
    else:
        usual = df["volume"].rolling(VOLUME_PERIOD).mean().shift(1)
    return df["volume"] / usual


def find_swings(h: np.ndarray, l: np.ndarray, atr: np.ndarray, k: float) -> list[Swing]:
    """Alternating swing highs and lows, each with its confirmation bar."""
    swings: list[Swing] = []
    side, start = 0, ATR_PERIOD - 1
    hi = lo = start
    for i in range(start, len(h)):
        need = k * atr[i]
        if side >= 0 and h[i] > h[hi]:
            hi = i
        elif side > 0 and h[hi] - l[i] >= need:
            swings.append(Swing(hi, h[hi], i, 1))
            side, lo = -1, hi + 1 + int(np.argmin(l[hi + 1:i + 1]))
            continue
        if side <= 0 and l[i] < l[lo]:
            lo = i
        elif side < 0 and h[i] - l[lo] >= need:
            swings.append(Swing(lo, l[lo], i, -1))
            side, hi = 1, lo + 1 + int(np.argmax(h[lo + 1:i + 1]))
            continue
        if side == 0:
            fell, rose = h[hi] - l[i] >= need and hi < i, h[i] - l[lo] >= need and lo < i
            if fell and not rose:
                swings.append(Swing(hi, h[hi], i, 1))
                side, lo = -1, hi + 1 + int(np.argmin(l[hi + 1:i + 1]))
            elif rose and not fell:
                swings.append(Swing(lo, l[lo], i, -1))
                side, hi = 1, lo + 1 + int(np.argmax(h[lo + 1:i + 1]))
    return swings


def _fit(points: list[Swing]) -> tuple[float, float]:
    """Least-squares line: (slope, intercept)."""
    n = len(points)
    mx, my = sum(p.bar for p in points) / n, sum(p.price for p in points) / n
    slope = (sum((p.bar - mx) * (p.price - my) for p in points)
             / sum((p.bar - mx) ** 2 for p in points))
    return slope, my - slope * mx


class _Chart:
    """Price arrays in the upward-breakout orientation."""

    def __init__(self, o: np.ndarray, h: np.ndarray, l: np.ndarray, c: np.ndarray, atr: np.ndarray) -> None:
        self.o, self.h, self.l, self.c, self.atr = o, h, l, c, atr

    def spiky(self, p: Swing) -> bool:
        """The swing is little more than one candle's long wick."""
        o, c = self.o[p.bar], self.c[p.bar]
        wick = p.price - max(o, c) if p.side > 0 else min(o, c) - p.price
        return wick > MAX_WICK_ATR * self.atr[p.bar]

    def low_wick(self, p: Swing) -> float:
        return min(self.o[p.bar], self.c[p.bar]) - p.price

    def pole_into(self, swing: Swing) -> tuple[float, int]:
        """(height, candles) of the flagpole ending at this swing high:
        the longest single impulse, i.e. without a counter-move above
        half its height. (0, 0) unless it ends at a new high."""
        if self.rise_into(swing, POLE_BARS) == 0:
            return 0.0, 0
        best, later_low, low, pullback = (0.0, 0), swing.price, np.inf, 0.0
        for i in range(swing.bar - 1, max(swing.bar - POLE_BARS, 0) - 1, -1):
            pullback = max(pullback, self.h[i] - later_low)
            if self.l[i] < low:
                low = self.l[i]
                if pullback <= POLE_PULLBACK * (swing.price - low):
                    best = swing.price - low, swing.bar - i
            later_low = min(later_low, self.l[i])
        return best

    def is_flagpole(self, pole: float, bars: int, first: Swing, lows: list[Swing], height: float, length: int) -> bool:
        return (pole >= max(POLE_HEIGHTS * height, POLE_ATR * self.atr[first.bar])
                and pole >= POLE_SPEED * bars * self.atr[first.bar]
                and first.price - min(p.price for p in lows) <= POLE_GIVEBACK * pole
                and length <= FLAG_MAX_POLES * bars)

    def rise_into(self, swing: Swing, bars: int) -> float:
        """Size of the uptrend that ends at this swing high: from the
        lowest low of the last ``bars`` candles, 0 unless it is also
        their (and the last TREND_BARS candles') highest high."""
        begin = max(swing.bar - max(bars, TREND_BARS), 0)
        if begin == swing.bar or self.h[begin:swing.bar].max() > swing.price:
            return 0.0
        return swing.price - self.l[max(swing.bar - bars, 0):swing.bar].min()

    def fall_into(self, swing: Swing, bars: int) -> float:
        """The same for the downtrend that ends at a swing low."""
        begin = max(swing.bar - max(bars, TREND_BARS), 0)
        if begin == swing.bar or self.l[begin:swing.bar].min() < swing.price:
            return 0.0
        return self.h[max(swing.bar - bars, 0):swing.bar].max() - swing.price

    def contained(self, s: int, e: int, upper: Callable, lower: Callable, tol: float) -> bool:
        x = np.arange(s, e + 1)
        closes = self.c[s:e + 1]
        return bool((closes <= upper(x) + tol).all() and (closes >= lower(x) - tol).all())


def _legs_grow(window: list[Swing]) -> bool:
    """The swings widen overall: the smallest leg is one of the first
    two, the largest one of the last two."""
    legs = [abs(b.price - a.price) for a, b in zip(window, window[1:])]
    return min(legs) in legs[:2] and max(legs) in legs[-2:]


def _line_shapes(chart: _Chart, window: list[Swing], flags: bool) -> list[_Shape]:
    """Shapes bounded by two straight lines."""
    highs, lows = [p for p in window if p.side > 0], [p for p in window if p.side < 0]
    s, e = window[0].bar, window[-1].bar
    if len(highs) < 2 or len(lows) < 2 or e - s < MIN_BARS:
        return []
    if min(side[-1].bar - side[0].bar for side in (highs, lows)) < TOUCH_SPREAD * (e - s):
        return []
    (us, ui), (ls, li) = _fit(highs), _fit(lows)
    upper, lower = (lambda x: us * x + ui), (lambda x: ls * x + li)
    w0, w1 = upper(s) - lower(s), upper(e) - lower(e)
    if w0 <= 0 or w1 <= 0:
        return []
    height, length = max(w0, w1), e - s
    if (any(abs(p.price - upper(p.bar)) > TOUCH_TOL * height for p in highs)
            or any(abs(p.price - lower(p.bar)) > TOUCH_TOL * height for p in lows)):
        return []
    up, low = us * length / height, ls * length / height
    three_each = len(highs) >= 3 and len(lows) >= 3
    first, found = window[0], []
    trusted = not any(chart.spiky(p) for p in window)
    until = e + MAX_WAIT * length
    if flags:
        if first.side > 0 and trusted and length <= FLAG_MAX_BARS and FLAG_WIDTH <= w1 / w0 <= 1 / FLAG_WIDTH:
            pole, pole_bars = chart.pole_into(first)
            if chart.is_flagpole(pole, pole_bars, first, lows, height, length):
                if up <= -FLAT and low <= -FLAT:
                    found.append(_Shape("flag", upper, lower, pole, "flag", until))
                elif abs(up) < FLAT and abs(low) < FLAT and len(window) >= 6:
                    # With 2+2 touches a sideways range and a pennant look alike.
                    found.append(_Shape("horizontal", upper, lower, pole, "flag", until))
    else:
        bars = max(TREND_BARS, length)
        # A triangle's trend is compared with its width where the trend
        # ends (the drawing of the broadening one makes no sense otherwise).
        if first.side > 0 and trusted and chart.rise_into(first, bars) >= TREND_HEIGHTS * w0:
            if (up <= -FLAT and low >= FLAT and w1 * PARALLEL < w0 and len(window) >= 6
                    and 1 / TRIANGLE_SKEW <= -up / low <= TRIANGLE_SKEW):
                pennant = length <= FLAG_MAX_BARS and chart.is_flagpole(
                    *chart.pole_into(first), first, lows, height, length)
                found.append(_Shape("symmetric", upper, lower, height, "lower_line", until, pennant))
            elif up >= FLAT and low <= -FLAT and w0 * PARALLEL < w1 and _legs_grow(window) and (
                    three_each or w1 <= BROADEN_MAX * w0):
                found.append(_Shape("broadening", upper, lower, height, "extreme", until))
        if up <= -FLAT and chart.fall_into(lows[0], bars) >= TREND_HEIGHTS * height:
            if three_each and low <= -FLAT and CHANNEL_WIDTH <= w1 / w0 <= 1 / CHANNEL_WIDTH:
                found.append(_Shape("channel", upper, lower, height, "last_low"))
            elif low <= -WEDGE_SLOPE and w1 / w0 < (CHANNEL_WIDTH if three_each else 1 / PARALLEL):
                found.append(_Shape("wedge", upper, lower, height, "last_low", flat_side=bool(low > -FLAT)))
    if found and not chart.contained(s, e, upper, lower, CLOSE_TOL * height):
        return []
    if us < ls:                                     # converging: valid until nearly closed
        apex = (APEX * height + li - ui) / (us - ls)
        found = [f._replace(max_end=min(f.max_end, apex)) for f in found]
    return found


def _left_out_error(x: np.ndarray, y: np.ndarray) -> float:
    """RMS error on each point when the fit has not seen it. Unlike the
    plain fit error it does not favour the model with more parameters."""
    hat = x @ np.linalg.pinv(x)
    return float(np.sqrt(np.mean(((y - hat @ y) / np.maximum(1 - np.diag(hat), 1e-9)) ** 2)))


def _arc(chart: _Chart, window: list[Swing]) -> Optional[_Shape]:
    """A fall that slows down along a curve: both sides of the band share
    one parabola, a constant height apart."""
    highs, lows = sum(p.side > 0 for p in window), sum(p.side < 0 for p in window)
    s, e = window[0].bar, window[-1].bar
    if highs < 3 or lows < 3 or e - s < MIN_BARS:
        return None
    t = np.array([(p.bar - s) / (e - s) for p in window])
    y = np.array([p.price for p in window])
    is_high = np.array([p.side > 0 for p in window], dtype=float)
    base = y.mean()                                 # keeps the fit well conditioned
    curve = np.column_stack([np.ones_like(t), is_high, t, t * t])
    (a, height, b, c), *_ = np.linalg.lstsq(curve, y - base, rcond=None)
    if height <= 0 or c <= 0 or b >= 0:
        return None
    residual = np.abs(a + height * is_high + b * t + c * t * t - (y - base)).max()
    if residual > TOUCH_TOL * height or c / 4 < ARC_BEND * height or b + 2 * c < ARC_SLOWDOWN * b:
        return None

    if _left_out_error(curve, y - base) > (1 - ARC_GAIN) * _left_out_error(curve[:, :3], y - base):
        return None                                 # a straight channel does as well

    def lower(x):
        u = (x - s) / (e - s)
        return base + a + b * u + c * u * u

    def upper(x):
        return lower(x) + height

    turn = -b / (2 * c)                             # the arc's extreme, 0..1 = inside
    if turn < ARC_EARLIEST:
        return None
    if turn < 1:
        bars = np.arange(s, e + 1)
        around = np.abs((bars - s) / (e - s) - turn) <= 0.15
        if (chart.l[s:e + 1] - lower(bars))[around].min() > ARC_GAP * height:
            return None                             # drawn through empty space
    low1 = next(p for p in window if p.side < 0)
    trend = chart.fall_into(low1, max(TREND_BARS, e - s))
    if trend < TREND_HEIGHTS * height or not chart.contained(s, e, upper, lower, CLOSE_TOL * height):
        return None
    return _Shape("arc", upper, lower, height, "extreme", turned=bool(turn <= ARC_TURNED))


def _head(chart: _Chart, window: list[Swing]) -> Optional[_Shape]:
    left, neck1, head, neck2, right = window
    slope, icept = _fit([neck1, neck2])
    neck = lambda x: slope * x + icept
    height = neck(head.bar) - head.price
    if height <= 0 or right.bar - left.bar < MIN_BARS:
        return None
    before, after = head.bar - left.bar, right.bar - head.bar
    if (abs(neck1.price - neck2.price) > SHOULDER_TOL * height
            or abs(left.price - right.price) > SHOULDER_TOL * height
            or min(left.price, right.price) - head.price < SHOULDER_MIN * height
            or max(before, after) > SHOULDER_TIME * min(before, after)
            or any(chart.low_wick(p) > SHOULDER_WICK * (n.price - p.price) for p, n in ((left, neck1), (right, neck2)))):
        return None
    # The left shoulder is itself a stop on the way down: 1x is enough.
    if chart.fall_into(left, max(TREND_BARS, right.bar - left.bar)) < height:
        return None
    floor = lambda x: head.price + 0 * x
    return _Shape("head", neck, floor, height, "last_low", right.bar + MAX_WAIT * (right.bar - left.bar))


def _double(chart: _Chart, window: list[Swing], earlier: list[Swing]) -> Optional[_Shape]:
    first, neck, second = window
    height = neck.price - (first.price + second.price) / 2
    if neck.bar - first.bar < DOUBLE_TURN or min(map(chart.low_wick, (first, second))) > DOUBLE_WICK * height:
        return None
    if second.bar - first.bar < MIN_BARS or abs(first.price - second.price) > DOUBLE_TOL * height:
        return None
    bars = max(TREND_BARS, second.bar - first.bar)
    if height < DOUBLE_ATR * chart.atr[second.bar] or chart.fall_into(first, bars) < TREND_HEIGHTS * height:
        return None
    if any(p.side < 0 and first.bar - p.bar <= bars and p.price - first.price <= SAME_LEVEL * height
           for p in earlier):
        return None                                 # a third bottom at the same level
    bottom = min(first.price, second.price)
    return _Shape("double", lambda x: neck.price + 0 * x, lambda x: bottom + 0 * x, height, "last_low")


def _breakout(chart: _Chart, shape: _Shape, last: Swing, until: int) -> Optional[int]:
    """First candle from the last swing's confirmation on that closes
    above the upper line, unless one closed below the lower line."""
    for i in range(last.bar + 1, until):
        if i >= shape.max_end or chart.c[i] < shape.lower(i):
            return None
        if i >= last.confirmed and chart.c[i] > shape.upper(i):
            return i
    return None


def _scan(chart: _Chart, swings: list[Swing], flags: bool) -> list[tuple[_Shape, list[Swing], int]]:
    """All upward breakouts, one per shape and breakout candle. What
    passes as a channel (the stricter shape) is not a wedge as well."""
    found: dict[tuple[str, int], tuple[_Shape, list[Swing], int]] = {}
    for j, last in enumerate(swings):
        if last.side > 0:
            continue
        # Once the next swing high is confirmed, a longer window takes over.
        until = swings[j + 1].confirmed if j + 1 < len(swings) else len(chart.c)
        for size in range(8, 2, -1):                # most touches first
            if j + 1 < size:
                continue
            window = swings[j + 1 - size:j + 1]
            shapes = _line_shapes(chart, window, flags) if size >= 4 else []
            if not flags:
                extra = [_arc(chart, window) if size >= 6 else None,
                         _head(chart, window) if size == 5 else None,
                         _double(chart, window, swings[max(j + 1 - size - ZONE_BARS, 0):j + 1 - size]) if size == 3 else None]
                shapes = shapes + [x for x in extra if x]
            for shape in shapes:
                end = _breakout(chart, shape, last, until)
                if end is not None:
                    found.setdefault((shape.name, end), (shape, window, end))
    return [hit for (name, end), hit in found.items() if name != "wedge" or ("channel", end) not in found]


def _engulfing(df: pd.DataFrame, swings: list[Swing], atr: np.ndarray) -> list[tuple[int, int, Swing]]:
    """(direction, bar, zone): engulfing candles after a trend, larger
    than average, at an earlier swing low (bullish) or high (bearish).
    Swallowing a doji proves nothing and does not count."""
    marks = detect(df)
    body = (df["close"] - df["open"]).abs()
    large = ((body > body.rolling(BODY_PERIOD).mean().shift(1))
             & (body >= ENGULFING_ATR * pd.Series(atr, index=df.index).shift(1))
             & ~Candles(df).doji(1)).to_numpy(dtype=bool)
    out = []
    for direction, name, prices in ((1, "engulfing_bullish", df["low"]), (-1, "engulfing_bearish", df["high"])):
        prices = prices.to_numpy()
        zones = [p for p in swings if p.side == -direction]
        known = np.array([p.confirmed for p in zones])
        for i in np.flatnonzero(marks[name].to_numpy() & large):
            edge = min(direction * prices[i], direction * prices[i - 1]) * direction
            k = int(np.searchsorted(known, i - 1))  # known before the pair began
            near = [p for p in reversed(zones[max(k - ZONE_BARS, 0):k])
                    if i - p.bar <= ZONE_BARS and abs(p.price - edge) <= ZONE_ATR * atr[i]]
            if near:
                out.append((direction, int(i), near[0]))
    return out


def find_patterns(df: pd.DataFrame, swing_atr: float = SWING_ATR) -> list[Hit]:
    """Every completed pattern in ``df`` (open/high/low/close/volume),
    ordered by breakout candle."""
    o, h, l, c = (df[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
    atr = average_range(df)
    before = np.r_[np.nan, atr[:-1]]                # the breakout candle must not measure itself
    body = np.abs(c - o) / before
    volume = relative_volume(df).to_numpy()
    scales = {flags: find_swings(h, l, atr, swing_atr * (FLAG_SCALE if flags else 1)) for flags in (False, True)}

    hits = []
    for sign in (1, -1):
        chart = _Chart(o, h, l, c, atr) if sign > 0 else _Chart(-o, -l, -h, -c, atr)
        for flags, swings in scales.items():
            view = [Swing(p.bar, sign * p.price, p.confirmed, sign * p.side) for p in swings]
            for shape, window, end in _scan(chart, view, flags):
                start = window[0].bar
                extreme, middle = chart.l[start:end + 1].min(), (start + end) // 2
                stop = {"extreme": extreme, "last_low": window[-1].price, "lower_line": shape.lower(end),
                        "flag": min(extreme, shape.lower(end)) - FLAG_STOP_ATR * atr[end]}[shape.stop]
                bars = np.unique(np.linspace(start, end, 24 if shape.name == "arc" else 2).round())
                lines = tuple(tuple((float(x), float(sign * edge(x))) for x in bars)
                              for edge in ((shape.upper,) if shape.name in ("head", "double")
                                           else (shape.upper, shape.lower)))
                gain, drop = chart.c[end] - chart.c[end - 1], shape.upper(end - 1) - shape.upper(end)
                hits.append(Hit(
                    pattern=TWINS[shape.name][0 if sign > 0 else 1], direction=sign, start=start, end=end,
                    swings=tuple(Swing(p.bar, sign * p.price, p.confirmed, sign * p.side) for p in window),
                    lines=lines, entry=float(c[end]), stop=float(sign * stop),
                    target=float(c[end] + sign * shape.height),
                    body_atr=float(body[end]), breakout_atr=float((chart.c[end] - shape.upper(end)) / before[end]),
                    passive=bool(drop > max(gain, 0)),
                    gapped=bool(chart.o[end] > shape.upper(end) >= chart.c[end - 1]),
                    volume_ratio=float(volume[end]),
                    volume_trend=float(volume[middle:end].mean() / volume[start:middle].mean()),
                    pennant=shape.pennant, turned=shape.turned, flat_side=shape.flat_side))
    for direction, i, zone in _engulfing(df, scales[False], atr):
        stop = l[i] if direction > 0 else h[i]
        hits.append(Hit(
            pattern="engulfing_up" if direction > 0 else "engulfing_down", direction=direction,
            start=i - 1, end=i, swings=(zone,), lines=(((float(zone.bar), zone.price), (float(i), zone.price)),),
            entry=float(c[i]), stop=float(stop), target=float(c[i] + direction * (h[i] - l[i])),
            body_atr=float(body[i]), breakout_atr=None, passive=None, gapped=None, volume_ratio=float(volume[i]), volume_trend=1.0))
    return sorted(hits, key=lambda x: (x.end, x.pattern))
