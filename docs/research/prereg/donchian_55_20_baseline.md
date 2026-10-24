# Pre-registration: Donchian 55/20, re-measured in the research harness (reference)

Written and committed before this harness has been run on any real
market data. Not a new hypothesis: it re-measures the rule the
26-market walk-forward test (`docs/trend_following_25market_preregistration.md`)
already passed, so that Trend v2 and carry are compared against it on
**identical data, timing and costs** rather than against a number from a
different engine.

## Why re-measure instead of reusing the Nautilus result

Three problems in the existing number (+37.8% over 14.5 years, Sharpe
~0.21 from the account report) found while building the harness:

1. **The entry order isn't a breakout entry.** `DonchianTrendStrategy`
   submits a `MARKET_IF_TOUCHED` buy after the breakout bar closes. In
   the installed nautilus_trader a BUY MIT triggers on `ask <= trigger`
   (`execution/matching_core.pyx`, `is_touch_triggered`) — it fills on a
   pullback *to* the level, not on a move *through* it. The entry branch
   also never checks for already-resting entry orders, so a market that
   keeps making new highs without a pullback can accumulate several GTC
   MITs that all fill on the eventual decline. What was measured is a
   buy-the-pullback variant with possible order stacking.
2. **Slippage used the catalog's price grid, not the real tick.**
   `10 ** -price_precision` is $0.001/contract for ZN (real tick
   $15.625), $0.50 for ZC (real $12.50), and similarly too small for
   ZB/ZF/ZT/HG/6J.
3. **Roll-day returns were zeroed** by the ratio back-adjustment
   (`new_close[t] / old_close[t-1]` as the ratio), and CME Sunday-session
   bars counted as separate "days" (a 55-bar channel was ~46 weekdays).

## What's tested

The rule as designed (see `research/legacy_donchian.py` docstring for
the exact fill model): resting stop entries at the prior 55-day channel,
exits at the 2xATR(14) stop, the trailing 20-day channel, or the
12xATR backstop take-profit; 1% equity risk per trade, 30% notional cap
per position; 26 markets; one shared $1M compounding account. Next-open
/ intraday-stop fills on raw prices of the contract actually held, $4
commission + one real tick per contract per side, two sides per roll.

Trading allowed from 2011-07-01 (the common start for every strategy in
this round, see `trend_v2.md`) through 2024-12-30. The 2025-2026
holdout is not loaded.

## Criteria

The same bar Trend v2 is held to, so the two outcomes are directly
comparable. Nothing is decided by this result — the rule's fate was
already settled by the earlier pre-registration — but the outcome is
recorded honestly either way.

```json prereg
{
  "id": "donchian_55_20_baseline",
  "title": "Donchian 55/20 breakout as designed (harness reference)",
  "kind": "legacy_donchian",
  "universe": "all",
  "period": {"trade_start": "2011-07-01"},
  "legacy": {"entry_period": 55, "exit_period": 20},
  "criteria": [
    {"metric": "sharpe", "op": ">", "value": 0.4, "label": "Sharpe > 0.40"},
    {"metric": "max_drawdown_abs", "op": "<", "value": 0.30, "label": "Max drawdown better than -30%"},
    {"metric": "windows_positive", "op": ">=", "value": 3, "label": "At least 3 of 5 walk-forward windows positive"},
    {"metric": "max_market_share", "op": "<=", "value": 0.25, "label": "No market above 25% of positive P&L"}
  ],
  "sensitivity": {"cost_multipliers": [2.0], "capitals": [400000]}
}
```
