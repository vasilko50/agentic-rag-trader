"""Candlestick pattern detectors.

The catalogue is the user's course material ("+47 gyertyaalakzat"): its
47 distinct multi-candle/reversal patterns (it lists 48; the bearish
doji star appears twice with the same definition), the directional
single-candle types, and the neutral ones.

The course gives shapes but almost no numbers. Every missing number is
fixed HERE, before any outcome was looked at, and follows TA-Lib's
long-standing defaults instead of a choice of ours:

- long / short body: above / below the mean body of the 10 prior candles
- doji: body <= 10% of the mean high-low range of the 10 prior candles
- "no wick": wick <= 10% of that same mean range
- "equal" prices: within 5% of the mean range of the 5 prior candles

Two things TA-Lib leaves to the user are ours:

- prior trend: the 10-candle change up to the candle BEFORE the pattern
  is larger than one mean range (else: no trend, trend patterns can't fire)
- "gap" means a body gap for stars and a full high/low gap for windows,
  kickings and abandoned babies

Where the course contradicts itself, the bearish form is the exact
mirror of the bullish one (bearish tri-star, whose text is a copy of the
bullish one; evening star's third open). A follow-up candle is part of a
pattern only where the course makes it a requirement (hanging man).

Causal: the value at t uses candles <= t, so a signal is known at t's
close and can be traded at t+1's open at the earliest.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import pandas as pd

AVG_PERIOD = 10
EQUAL_PERIOD = 5
DOJI_FACTOR = 0.10
NO_WICK_FACTOR = 0.10
EQUAL_FACTOR = 0.05
TREND_PERIOD = 10
TREND_MIN_RANGES = 1.0
# Course: a "long candle" is at least 3x the bodies before it.
LONG_CANDLE_MULTIPLE = 3.0

OHLC = ("open", "high", "low", "close")


class Candles:
    """Candle anatomy with lag access: ``c.C(2)`` is the close two
    candles ago. ``flip=True`` turns the chart upside down, which is how
    every bearish twin is derived from its bullish definition."""

    def __init__(self, df: pd.DataFrame, flip: bool = False) -> None:
        o, h, l, c = (df[k].astype(float) for k in OHLC)
        if flip:
            o, h, l, c = -o, -l, -h, -c
        self._o, self._h, self._l, self._c = o, h, l, c
        self._top = pd.concat([o, c], axis=1).max(axis=1)
        self._bot = pd.concat([o, c], axis=1).min(axis=1)
        self._body = self._top - self._bot
        rng = h - l
        self._avg_body = self._body.rolling(AVG_PERIOD).mean().shift(1)
        self._avg_range = rng.rolling(AVG_PERIOD).mean().shift(1)
        self._equal = EQUAL_FACTOR * rng.rolling(EQUAL_PERIOD).mean().shift(1)
        change = c - c.shift(TREND_PERIOD)
        self._up = change > TREND_MIN_RANGES * self._avg_range
        self._down = change < -TREND_MIN_RANGES * self._avg_range

    # -- prices, n candles ago
    def O(self, n: int = 0) -> pd.Series: return self._o.shift(n)
    def H(self, n: int = 0) -> pd.Series: return self._h.shift(n)
    def L(self, n: int = 0) -> pd.Series: return self._l.shift(n)
    def C(self, n: int = 0) -> pd.Series: return self._c.shift(n)
    def top(self, n: int = 0) -> pd.Series: return self._top.shift(n)
    def bot(self, n: int = 0) -> pd.Series: return self._bot.shift(n)
    def mid(self, n: int = 0) -> pd.Series: return ((self._top + self._bot) / 2).shift(n)
    def body(self, n: int = 0) -> pd.Series: return self._body.shift(n)
    def upper(self, n: int = 0) -> pd.Series: return (self._h - self._top).shift(n)
    def lower(self, n: int = 0) -> pd.Series: return (self._bot - self._l).shift(n)
    def avg_body(self, n: int = 0) -> pd.Series: return self._avg_body.shift(n)
    def avg_range(self, n: int = 0) -> pd.Series: return self._avg_range.shift(n)

    # -- candle classes, n candles ago
    def white(self, n: int = 0) -> pd.Series: return self.C(n) > self.O(n)
    def black(self, n: int = 0) -> pd.Series: return self.C(n) < self.O(n)
    def long(self, n: int = 0) -> pd.Series: return self.body(n) > self.avg_body(n)
    def short(self, n: int = 0) -> pd.Series: return self.body(n) < self.avg_body(n)
    def doji(self, n: int = 0) -> pd.Series: return self.body(n) <= DOJI_FACTOR * self.avg_range(n)
    def no_upper(self, n: int = 0) -> pd.Series: return self.upper(n) <= NO_WICK_FACTOR * self.avg_range(n)
    def no_lower(self, n: int = 0) -> pd.Series: return self.lower(n) <= NO_WICK_FACTOR * self.avg_range(n)
    def white_marubozu(self, n: int = 0) -> pd.Series:
        return self.white(n) & self.long(n) & self.no_upper(n) & self.no_lower(n)
    def black_marubozu(self, n: int = 0) -> pd.Series:
        return self.black(n) & self.long(n) & self.no_upper(n) & self.no_lower(n)

    # -- relations
    def equal(self, a: pd.Series, b: pd.Series, n: int = 0) -> pd.Series:
        return (a - b).abs() <= self._equal.shift(n)
    def body_gap_up(self, n: int = 0) -> pd.Series: return self.bot(n) > self.top(n + 1)
    def body_gap_down(self, n: int = 0) -> pd.Series: return self.top(n) < self.bot(n + 1)
    def window_up(self, n: int = 0) -> pd.Series: return self.L(n) > self.H(n + 1)
    def window_down(self, n: int = 0) -> pd.Series: return self.H(n) < self.L(n + 1)
    def uptrend(self, length: int) -> pd.Series: return self._up.shift(length, fill_value=False)
    def downtrend(self, length: int) -> pd.Series: return self._down.shift(length, fill_value=False)


# --- Definitions. Mirrored pairs are written once, in the bullish form.

def _long_candle(c: Candles) -> pd.Series:
    wick = 0.25 * c.body()
    return c.white() & (c.body() >= LONG_CANDLE_MULTIPLE * c.avg_body()) & (c.upper() <= wick) & (c.lower() <= wick)

def _marubozu(c: Candles) -> pd.Series:
    return c.white_marubozu()

def _long_lower_wick(c: Candles) -> pd.Series:
    return (c.downtrend(1) & (c.lower() >= 2 * c.body()) & (c.lower() >= 0.5 * c.avg_range()) & c.no_upper())

def _hammer(c: Candles) -> pd.Series:
    return c.downtrend(1) & c.short() & ~c.doji() & (c.lower() >= 2 * c.body()) & c.no_upper()

def _dragonfly(c: Candles) -> pd.Series:
    return c.downtrend(1) & c.doji() & c.no_upper() & (c.lower() >= 0.5 * c.avg_range())

def _hanging_man(c: Candles) -> pd.Series:
    shape = c.short(1) & ~c.doji(1) & (c.lower(1) >= 2 * c.body(1)) & c.no_upper(1)
    return c.uptrend(2) & shape & (c.C() < c.bot(1))

def _belt_hold(c: Candles) -> pd.Series:
    return c.downtrend(1) & c.white() & c.long() & c.no_lower() & (c.O() < c.L(1))

def _inverse_shooting_star(c: Candles) -> pd.Series:
    # Only the flipped (bearish) form is in the catalogue.
    return (c.downtrend(1) & c.black(1) & c.body_gap_down() & c.short() & c.no_upper()
            & (c.lower() >= 3 * c.body()))

def _piercing(c: Candles) -> pd.Series:
    return (c.downtrend(2) & c.black(1) & c.long(1) & c.white() & (c.O() < c.L(1))
            & (c.C() > c.mid(1)) & (c.C() < c.O(1)))

def _harami(c: Candles) -> pd.Series:
    return c.downtrend(2) & c.long(1) & c.short() & (c.top() <= c.top(1)) & (c.bot() >= c.bot(1))

def _engulfing(c: Candles) -> pd.Series:
    return (c.downtrend(2) & c.black(1) & c.white() & (c.top() >= c.top(1)) & (c.bot() <= c.bot(1))
            & (c.body() > c.body(1)))

def _kicking(c: Candles) -> pd.Series:
    return c.black_marubozu(1) & c.white_marubozu() & c.window_up()

def _separating_lines(c: Candles) -> pd.Series:
    return c.uptrend(2) & c.black(1) & c.white() & c.long() & c.no_lower() & c.equal(c.O(), c.O(1))

def _on_neck(c: Candles) -> pd.Series:
    return (c.downtrend(2) & c.black(1) & c.long(1) & c.white() & (c.O() < c.L(1))
            & (c.C() <= c.L(1)) & c.equal(c.C(), c.L(1)))

def _tweezer(c: Candles) -> pd.Series:
    return c.downtrend(2) & (c.equal(c.L(), c.L(1)) | c.equal(c.bot(), c.bot(1)))

def _morning_star(c: Candles) -> pd.Series:
    return (c.downtrend(3) & c.black(2) & c.long(2) & c.short(1) & c.body_gap_down(1)
            & c.white() & (c.O() > c.L(1)) & (c.C() > c.mid(2)))

def _doji_star(c: Candles) -> pd.Series:
    return c.downtrend(2) & c.black(1) & c.long(1) & c.doji() & c.body_gap_down()

def _morning_doji_star(c: Candles) -> pd.Series:
    return c.downtrend(3) & c.black(2) & c.long(2) & c.doji(1) & c.body_gap_down(1) & c.white()

def _abandoned_baby(c: Candles) -> pd.Series:
    return c.downtrend(3) & c.black(2) & c.long(2) & c.doji(1) & c.window_down(1) & c.white() & c.window_up()

def _tri_star(c: Candles) -> pd.Series:
    return c.downtrend(3) & c.doji(2) & c.doji(1) & c.doji() & c.body_gap_down(1) & (c.C() > c.C(1))

def _stick_sandwich(c: Candles) -> pd.Series:
    return (c.downtrend(3) & c.black_marubozu(2) & c.white(1) & (c.O(1) > c.C(2))
            & c.black_marubozu() & c.equal(c.C(), c.C(2)))

def _three_soldiers(c: Candles) -> pd.Series:
    out = c.downtrend(3)
    for n in (2, 1, 0):
        out = out & c.white(n) & c.long(n) & (c.upper(n) <= 0.5 * c.body(n)) & (c.lower(n) <= 0.5 * c.body(n))
    for n in (1, 0):
        out = out & (c.O(n) > c.mid(n + 1)) & (c.O(n) <= c.C(n + 1)) & (c.C(n) > c.C(n + 1))
    return out

def _rest_inside(c: Candles) -> pd.Series:
    """Long white, then three small blacks closing lower inside its body."""
    out = c.uptrend(5) & c.white(4) & c.long(4)
    for n in (3, 2, 1):
        out = out & c.black(n) & c.short(n) & (c.top(n) <= c.top(4)) & (c.bot(n) >= c.bot(4))
    return out & (c.C(2) < c.C(3)) & (c.C(1) < c.C(2)) & c.white() & c.long()

def _three_methods(c: Candles) -> pd.Series:
    return _rest_inside(c) & (c.C() > c.C(4))

def _gap_formation(c: Candles) -> pd.Series:
    return _rest_inside(c) & c.body_gap_up()

def _mat_hold(c: Candles) -> pd.Series:
    out = c.uptrend(5) & c.white(4) & c.long(4) & c.body_gap_up(3)
    for n in (3, 2, 1):
        out = out & c.black(n) & c.short(n)
    highest = pd.concat([c.H(n) for n in (4, 3, 2, 1)], axis=1).max(axis=1, skipna=False)
    return out & (c.C(2) < c.C(3)) & (c.C(1) < c.C(2)) & c.white() & c.long() & (c.C() > highest)

def _breakaway(c: Candles) -> pd.Series:
    return (c.downtrend(5) & c.black(4) & c.long(4) & c.body_gap_down(3)
            & c.black(2) & c.short(2) & c.black(1) & c.short(1)
            & c.white() & c.long() & (c.C() > c.top(3)) & (c.C() < c.bot(4)))

def _inverse_two_crows(c: Candles) -> pd.Series:
    # Only the flipped (bearish) form is in the catalogue.
    return (c.downtrend(3) & c.black(2) & c.long(2) & c.white(1) & c.short(1) & c.body_gap_down(1)
            & c.white() & (c.O() >= c.bot(1)) & (c.O() <= c.top(1)) & (c.C() > c.bot(2)) & (c.C() < c.top(2)))

def _concealing_swallow(c: Candles) -> pd.Series:
    return (c.downtrend(4) & c.black_marubozu(3) & c.black_marubozu(2)
            & (c.O(1) < c.C(2)) & (c.H(1) > c.C(2)) & (c.upper(1) >= 2 * c.body(1))
            & c.black_marubozu() & (c.O() > c.H(1)) & (c.C() < c.L(1)))

def _three_line_strike(c: Candles) -> pd.Series:
    out = c.uptrend(4)
    for n in (3, 2, 1):
        out = out & c.white(n)
    for n in (2, 1):
        out = out & (c.H(n) > c.H(n + 1)) & (c.C(n) > c.C(n + 1))
    return out & c.black() & (c.O() > c.C(1)) & (c.C() < c.O(3))

def _window(c: Candles) -> pd.Series:
    return c.uptrend(2) & c.white(1) & c.window_up() & (c.white() | c.doji())

def _inverse_gap_two_crows(c: Candles) -> pd.Series:
    # Only the flipped (bearish) form is in the catalogue.
    return (c.downtrend(3) & c.black(2) & c.long(2) & c.white(1) & c.body_gap_down(1)
            & c.white() & (c.body() > c.body(1)) & (c.C() < c.C(2)))

def _ladder_bottom(c: Candles) -> pd.Series:
    out = c.downtrend(5) & c.black(4) & c.black(3) & c.black(2)
    for n in (3, 2):
        out = out & (c.O(n) < c.O(n + 1)) & (c.H(n) < c.H(n + 1)) & (c.C(n) < c.C(n + 1))
    return out & c.short(1) & (c.upper(1) >= 2 * c.body(1)) & c.no_lower(1) & c.white()

def _inverse_deliberation(c: Candles) -> pd.Series:
    # Only the flipped (bearish) form is in the catalogue.
    return (c.downtrend(3) & c.black(2) & c.long(2) & c.black(1) & c.long(1) & (c.C(1) < c.C(2))
            & c.white() & c.short() & c.body_gap_down())

# Neutral candle types (course part 2); no trade direction.
def _short_candle(c: Candles) -> pd.Series:
    return c.short() & (c.body() > c.upper()) & (c.body() > c.lower())

def _spinning_top(c: Candles) -> pd.Series:
    return ~c.doji() & c.upper().between(c.body(), 2 * c.body()) & c.lower().between(c.body(), 2 * c.body())

def _high_wave(c: Candles) -> pd.Series:
    return ~c.doji() & (c.upper() > 2 * c.body()) & (c.lower() > 2 * c.body())

def _doji(c: Candles) -> pd.Series:
    small = pd.concat([c.upper(), c.lower()], axis=1).min(axis=1)
    large = pd.concat([c.upper(), c.lower()], axis=1).max(axis=1)
    return c.doji() & (small >= 0.5 * large) & (large > 0)


@dataclass(frozen=True)
class Pattern:
    fn: Callable[[Candles], pd.Series]
    direction: int          # +1 bullish, -1 bearish, 0 neutral
    length: int             # candles from first to last, incl. confirmation
    name_hu: str
    course_reliability: str  # the author's opinion, not a statistic
    flip: bool = False      # evaluate fn on the upside-down chart


PATTERNS: dict[str, Pattern] = {
    # Single candles with a direction (course part 2)
    "long_bullish": Pattern(_long_candle, +1, 1, "Hosszú bikás gyertya", "magas"),
    "long_bearish": Pattern(_long_candle, -1, 1, "Hosszú medvés gyertya", "magas", True),
    "marubozu_bullish": Pattern(_marubozu, +1, 1, "Bikás marubozu", "magas"),
    "marubozu_bearish": Pattern(_marubozu, -1, 1, "Medvés marubozu", "magas", True),
    # The course prints "bullish" here, but its own text describes a top.
    "long_upper_wick": Pattern(_long_lower_wick, -1, 1, "Hosszú felső kanóc", "közepes", True),
    "long_lower_wick": Pattern(_long_lower_wick, +1, 1, "Hosszú alsó kanóc", "közepes"),
    "hammer": Pattern(_hammer, +1, 1, "Kalapács", "alacsony-közepes"),
    # The catalogue (course part 3), in its order
    "dragonfly_doji": Pattern(_dragonfly, +1, 1, "Szitakötő doji", "közepes-magas"),
    "hanging_man": Pattern(_hanging_man, -1, 2, "Akasztott ember", "magas"),
    "belt_hold_bullish": Pattern(_belt_hold, +1, 1, "Bikás övtartó", "alacsony"),
    "belt_hold_bearish": Pattern(_belt_hold, -1, 1, "Medvés övtartó", "alacsony", True),
    "shooting_star": Pattern(_inverse_shooting_star, -1, 2, "Hullócsillag", "alacsony-közepes", True),
    "dark_cloud_cover": Pattern(_piercing, -1, 2, "Sötét felhőtakaró", "közepes-magas", True),
    "piercing": Pattern(_piercing, +1, 2, "Átszúró alakzat", "közepes-magas"),
    "harami_bullish": Pattern(_harami, +1, 2, "Bikás harami", "alacsony"),
    "harami_bearish": Pattern(_harami, -1, 2, "Medvés harami", "alacsony", True),
    "engulfing_bearish": Pattern(_engulfing, -1, 2, "Medvés elnyelő", "magas", True),
    "engulfing_bullish": Pattern(_engulfing, +1, 2, "Bikás elnyelő", "magas"),
    "kicking_bullish": Pattern(_kicking, +1, 2, "Bikás rúgás", "magas"),
    "kicking_bearish": Pattern(_kicking, -1, 2, "Medvés rúgás", "magas", True),
    "separating_lines_bearish": Pattern(_separating_lines, -1, 2, "Medvés elválasztó vonalak", "alacsony", True),
    "separating_lines_bullish": Pattern(_separating_lines, +1, 2, "Bikás elválasztó vonalak", "alacsony"),
    "on_neck": Pattern(_on_neck, -1, 2, "Nyakvonal", "közepes"),
    "tweezer_bottom": Pattern(_tweezer, +1, 2, "Csipesz alj", "közepes-magas"),
    "tweezer_top": Pattern(_tweezer, -1, 2, "Csipesz csúcs", "közepes-magas", True),
    "morning_star": Pattern(_morning_star, +1, 3, "Hajnalcsillag", "magas"),
    "doji_star_bearish": Pattern(_doji_star, -1, 2, "Medvés doji csillag", "alacsony / közepes", True),
    "morning_doji_star": Pattern(_morning_doji_star, +1, 3, "Hajnali doji csillag", "magas"),
    "evening_star": Pattern(_morning_star, -1, 3, "Esticsillag", "magas", True),
    "evening_doji_star": Pattern(_morning_doji_star, -1, 3, "Esti doji csillag", "magas", True),
    "abandoned_baby_bullish": Pattern(_abandoned_baby, +1, 3, "Bikás elhagyott bébi", "igen magas"),
    "abandoned_baby_bearish": Pattern(_abandoned_baby, -1, 3, "Medvés elhagyott bébi", "igen magas", True),
    "tri_star_bullish": Pattern(_tri_star, +1, 3, "Bikás hármas csillag", "közepes"),
    "tri_star_bearish": Pattern(_tri_star, -1, 3, "Medvés hármas csillag", "közepes", True),
    "stick_sandwich": Pattern(_stick_sandwich, +1, 3, "Szendvics", "közepes"),
    "three_white_soldiers": Pattern(_three_soldiers, +1, 3, "Három fehér katona", "magas"),
    "three_black_crows": Pattern(_three_soldiers, -1, 3, "Három fekete varjú", "magas", True),
    "falling_three_methods": Pattern(_three_methods, -1, 5, "Csökkenő három módszer", "magas", True),
    "rising_three_methods": Pattern(_three_methods, +1, 5, "Emelkedő három módszer", "magas"),
    "mat_hold": Pattern(_mat_hold, +1, 5, "Szőnyegtartó", "magas"),
    "gap_formation_bullish": Pattern(_gap_formation, +1, 5, "Bikás rés-alakzat", "igen magas"),
    "gap_formation_bearish": Pattern(_gap_formation, -1, 5, "Medvés rés-alakzat", "igen magas", True),
    "breakaway_bullish": Pattern(_breakaway, +1, 5, "Bikás kiszakadás", "közepes"),
    "breakaway_bearish": Pattern(_breakaway, -1, 5, "Medvés kiszakadás", "közepes", True),
    "two_crows": Pattern(_inverse_two_crows, -1, 3, "Két fekete varjú", "közepes", True),
    "concealing_baby_swallow": Pattern(_concealing_swallow, +1, 4, "Rejtőző fecskefióka", "magas"),
    "three_line_strike_bearish": Pattern(_three_line_strike, -1, 4, "Medvés hármas csapás", "alacsony", True),
    "three_line_strike_bullish": Pattern(_three_line_strike, +1, 4, "Bikás hármas csapás", "alacsony"),
    "rising_window": Pattern(_window, +1, 2, "Emelkedő ablak", "magas"),
    "falling_window": Pattern(_window, -1, 2, "Csökkenő ablak", "magas", True),
    "doji_star_bullish": Pattern(_doji_star, +1, 2, "Bikás doji csillag", "közepes"),
    "upside_gap_two_crows": Pattern(_inverse_gap_two_crows, -1, 3, "Felfelé rés két varjúval", "magas", True),
    "ladder_bottom": Pattern(_ladder_bottom, +1, 5, "Létraalj", "közepes"),
    "deliberation": Pattern(_inverse_deliberation, -1, 3, "Megfontolás", "közepes", True),
    # Neutral candle types (course part 2)
    "short_candle": Pattern(_short_candle, 0, 1, "Rövid gyertya", "csekély"),
    "spinning_top": Pattern(_spinning_top, 0, 1, "Pörgettyű", "alacsony"),
    "high_wave": Pattern(_high_wave, 0, 1, "Magas hullámú gyertya", "alacsony"),
    "doji": Pattern(_doji, 0, 1, "Doji", "alacsony"),
}

DIRECTIONAL = [name for name, p in PATTERNS.items() if p.direction]


def detect(df: pd.DataFrame) -> pd.DataFrame:
    """One boolean column per pattern; True on the candle whose close
    completes it. ``df`` needs open/high/low/close columns."""
    views = {False: Candles(df), True: Candles(df, flip=True)}
    return pd.DataFrame(
        {name: p.fn(views[p.flip]).astype(bool) for name, p in PATTERNS.items()},
        index=df.index,
    )
