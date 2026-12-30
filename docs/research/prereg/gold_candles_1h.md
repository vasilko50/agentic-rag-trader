# Pre-registration: candlestick patterns on gold, 1-hour candles

Written **before any pattern was related to the price that followed it**.
Seen beforehand: how often each pattern occurs
(`docs/research/gold_candle_frequency.md`), the overall size of gold's
hourly moves, and - from earlier tests in this repo - that daily
trend-following on gold as part of a portfolio did not pass.

## The idea

The course "+47 gyertyaalakzat" describes shapes that are said to
precede a move in a known direction. The user's idea: implement all of
them and use whichever one is working. "Working" has to be decided with
the information available at the time, so the rule is:

> On 1 January a pattern is switched on for the year if its own past
> trades, all closed before that day, made money on average after costs
> (at least 30 of them). Otherwise it stays off for the year.

## Which patterns

All 54 directional patterns are implemented; the 17 that occur at least
100 times on hourly gold in 2010-2024 take part. The rest are too rare
to be judged - the four the course calls most reliable occur 0 times.
The choice uses counts only.

## Trade

- Signal at a candle's close, entry at the next candle's open, exit at
  the open 4 candles later. Neither the course's text nor its figures
  give a holding time; 4 was fixed here and 2, 8 and 23 are reported,
  not chosen from.
- No stop or target: the catalogue defines none for these patterns.
- One position at a time; opposite signals on one candle cancel out.
- One 1-ounce COMEX contract ($4,000 notional) on a $1,000 account.
- Costs per side: $0.66 in fees + one $0.25 tick = $0.91, i.e. 0.046% of
  notional per round trip, applied as a percentage in every year. The
  commission is IBKR's published rate; for the exchange fee the higher
  of two published figures ($0.50, not $0.25) is used.
- Signals come from GC (roll-adjusted, session-anchored hourly candles).
  The 1-ounce contract only exists since 2025; it tracks the same price
  but is less liquid, so real slippage may be worse than one tick.

Data 2010-06 to 2024-12; the first trading year is 2013, so the first
selection has two and a half years to look back on.

## Success criteria (ALL must hold)

1. Sharpe ratio (daily, net, 2013-2024) > 0.40 - the bar every earlier
   strategy here had to clear.
2. Maximum drawdown better than -30% of the account.
3. At least 3 of the 5 walk-forward windows positive (the first only
   counts from 2013).
4. Placebo p < 0.05: the complete procedure, yearly selection included,
   is repeated 1,000 times with all signals moved by a random number of
   sessions (same hour of day, same clustering). The real result must
   beat at least 95% of them. This is what separates "the patterns know
   something" from "gold went up".

The per-pattern event study (Holm-corrected for 17 tests) is reported
for understanding. A single good-looking pattern in it does not turn a
failed test into a pass.

## What happens on each outcome

- **Pass:** the 2025-2026 gold minute data is bought and the frozen rule
  is run on it once. Only then paper trading.
- **Fail:** the hourly "use whichever works" rule is rejected. It is not
  re-tuned (holding time, thresholds, pattern list) on this data. The
  15-minute and 4-hour versions remain separate tests with their own
  documents, and count as further trials on the same history.

```json prereg
{
  "id": "gold_candles_1h",
  "title": "Candlestick patterns on gold, 1h, yearly walk-forward selection, 2013-2024",
  "kind": "candles",
  "dataset": "glbx_gc_intraday_2010_2024",
  "root": "GC",
  "timeframe": "1h",
  "patterns": [
    "long_bullish", "long_bearish", "marubozu_bullish", "marubozu_bearish",
    "long_upper_wick", "long_lower_wick", "hammer", "dragonfly_doji", "hanging_man",
    "harami_bullish", "harami_bearish", "engulfing_bullish", "engulfing_bearish",
    "tweezer_bottom", "tweezer_top", "doji_star_bullish", "doji_star_bearish"
  ],
  "study": {"hold_bars": 4, "min_history": 30, "first_year": 2013, "placebo_runs": 1000, "seed": 20261230},
  "criteria": [
    {"metric": "sharpe", "op": ">", "value": 0.4, "label": "Sharpe > 0.40"},
    {"metric": "max_drawdown_abs", "op": "<", "value": 0.30, "label": "Max drawdown better than -30%"},
    {"metric": "windows_positive", "op": ">=", "value": 3, "label": "At least 3 of 5 walk-forward windows positive"},
    {"metric": "placebo_p", "op": "<", "value": 0.05, "label": "Beats 95% of placebo runs (p < 0.05)"}
  ],
  "sensitivity": {"hold_bars": [2, 8, 23]}
}
```
