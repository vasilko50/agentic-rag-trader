# Pre-registration: the course's chart patterns on gold, 1h and 4h

Written and approved by the user **before any outcome after a pattern was
computed**. The finder (`research/chart_patterns.py`) and the trading rules
(`research/pattern_study.py`) are committed together with this document and
the runner refuses to start if either was changed since.

## The question

The course "15 gyertyaalakzat" says its patterns are right 62-72% of the
time. Do trades taken exactly as it teaches make money on gold after costs?

## What has been seen beforehand

- How often each pattern occurs, and how large its stop, target and cost are.
- 120 charts, all ending at the breakout candle, rated by the user for
  shape only (`docs/research/chart_pattern_ratings.csv`). The first 60 were
  used to refine the rules. On 60 fresh ones the user called 37 good, 19
  unsure and 4 wrong; those 4 led to the last changes. The rules are now
  frozen: more rounds would fit them to the eye, not to profit.
- Earlier trials on the same history: the 1h candle test failed (Sharpe -0.58).

## Trades

- **Patterns:** chapters 1-14, on 1h and 4h, all together and all always on.
  Each is far too rare to be judged or selected alone (4-92 times on 1h).
- **Signals:** about 450 in 14.5 years (318 candles on 1h, 135 on 4h).
- **Entry:** next candle's open after the breakout candle closes.
- **Stop:** where the course puts it.
- **Target:** the pattern's height (flags: the pole), measured from the
  entry. The course gives the distance but not the starting point.
- **Time limit:** out at the open after three times the pattern's own
  length. The course gives none.
- **No entry** if that open is already beyond the stop.
- **Order of stop and target inside a candle:** from 1-minute data; within
  one minute the stop counts first. Gaps through the stop fill at the open.
- **One position at a time** over both timeframes. Several patterns on one
  move are therefore one trade; opposite signals at the same moment cancel.
  Of several in one direction the pattern that began first is traded.
- **No trade in a dying contract:** skipped if the median volume of the last
  10 candles is below 10% of what is usual at those hours (13 signals).
- **Size and costs:** one 1-ounce contract on a $1,000 account, $0.91 per
  side as in the candle test, plus one round trip if held over a roll.

## Pass: ALL must hold (the bar every earlier strategy here had to clear)

1. Sharpe ratio, daily, net > 0.40
2. Maximum drawdown better than -30% of the account
3. At least 3 of the 5 walk-forward windows positive
4. Placebo p < 0.05: 1,000 repeats with all signals moved by a random
   number of sessions (same hour, same clustering), stops and targets
   rescaled to the average range there; the real Sharpe must beat 95% of them

What the numbers can show: the median trade risks 1 to win 1.8-1.9, so with
costs about 41% (1h) or 39% (4h) of trades must win to break even. With this
many trades an average edge of roughly 0.15-0.2 of the risked amount would
probably be noticed; a smaller one could be missed. The course's 62-72%
would be far above that.

## Reported, but unable to turn a fail into a pass

- target measured from the broken line instead of the entry
- each pattern; 1h and 4h separately
- breakouts: active / passive, minimal (< 0.1 average range) / deeper, gapped
- arcs that turned over / had not; wedges with a nearly flat side
- 15m, where costs are about 0.19 of the risk (1h 0.09, 4h 0.04)
- engulfing candles (chapter 15): 1,016 on 1h alone would drown the shapes,
  and their 1h version already took part in the failed candle test

## Afterwards

- **Pass:** the 2025-2026 gold minutes are bought and the frozen rule runs
  on them once. Only then paper trading.
- **Fail:** the patterns are not traded automatically and not re-tuned on
  this history. The finder can still point shapes out to a person, labelled
  as having no proven edge.

```json prereg
{
  "id": "gold_chart_patterns",
  "title": "The course's chart patterns 1-14 on gold, 1h and 4h together, 2010-2024",
  "kind": "chart_patterns",
  "dataset": "glbx_gc_intraday_2010_2024",
  "root": "GC",
  "chapters": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14],
  "timeframes": ["1h", "4h"],
  "study": {"time_limit": 3, "min_activity_pct": 10, "activity_bars": 10, "placebo_runs": 1000, "seed": 20261231},
  "criteria": [
    {"metric": "sharpe", "op": ">", "value": 0.4, "label": "Sharpe > 0.40"},
    {"metric": "max_drawdown_abs", "op": "<", "value": 0.30, "label": "Max drawdown better than -30%"},
    {"metric": "windows_positive", "op": ">=", "value": 3, "label": "At least 3 of 5 walk-forward windows positive"},
    {"metric": "placebo_p", "op": "<", "value": 0.05, "label": "Beats 95% of placebo runs (p < 0.05)"}
  ]
}
```
