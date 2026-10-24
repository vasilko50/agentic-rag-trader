# Research harness: validation notes

What was checked before trusting `research/` numbers, and how the
in-harness Donchian 55/20 reference relates to the earlier Nautilus
result. Written after the reference run
(`docs/research/results/donchian_55_20_baseline.md`), before any
Trend v2 / carry run.

## Checks on synthetic data (`tests/unit/test_research_harness.py`, `test_prereg.py`)

- Roll-day return is measured on the incoming contract (its prior close
  from `v.1`); a roll whose incoming contract wasn't `v.1` the day before
  is flagged and its gap dropped.
- Next-open execution: day P&L equals `old_pos x (open - prev_close) +
  new_pos x (close - open)` to the cent.
- Causality: rewriting all prices after row k leaves every position up
  to row k unchanged (engine and legacy Donchian); the expanding-window
  forecast scalar on a truncated series equals the full-series value on
  the overlap.
- Sizing equals the vol-target formula; commission + real tick per side,
  two sides per roll; the buffer reduces turnover; an event veto blocks
  increases but lets reductions through.
- Every committed pre-registration's code path runs end to end on
  synthetic 26-market panels.

## Checks on the real data (no strategy performance looked at)

- 26 markets + ES, 2010-06-07 → 2024-12-30: 58-219 rolls per market,
  roll fallbacks only in ags (ZC 7, ZM 8, ZS 3, ZW 2) and SI (1).
- Largest daily moves are the known events: 6S -19% on 2015-01-15 (SNB
  floor removal), 6B -6% on 2016-06-24 (Brexit vote), CL -34% on
  2020-04-21 (June contract; the expiring May contract — which went
  negative — had already been rolled out of), equity indices 2020-03-12.
- Carry signal signs match known curve states: CL contango 2015-17 and
  backwardation 2022, NG contango throughout, gold contango widening
  with 2023-24 rates.
- Databento's volume-ranked front contract occasionally flips back to
  the old contract for a day (RB 26 times, ZM 15, ZC 13, HO 5, NG 2, CL
  0). P&L stays correct (the flipped-to contract was `v.1` the day
  before), but each flip is charged as a roll, so costs are slightly
  **over**stated for those markets.
- Databento flags a handful of days as reduced quality (e.g. 2014-06-11
  to 06-13); kept as delivered.

## The Donchian 55/20 reference vs. the Nautilus number

Same window (2011-07-01 → 2024-12-30):

| | Total return | Sharpe | Max DD |
|---|---|---|---|
| Nautilus run (`data/account_equity_curve.csv`, no notional cap) | +21.2% | 0.17 | -51.9% |
| Harness, rule as designed | -38.1% | -0.06 | -67.2% |

Daily correlation between the two is only ~0.2, although the yearly
pattern agrees in the big years (2014, 2017, 2020, 2023). They are
different strategies in practice:

1. **Entry semantics.** The Nautilus strategy enters with a
   MARKET_IF_TOUCHED order placed after the breakout bar; a BUY MIT
   triggers on `ask <= trigger` (nautilus_trader
   `execution/matching_core.pyx`), so it buys the *pullback* to the
   level, at or below it. The harness enters on the breakout itself
   (stop at the level, filled at `max(open, level)`).
2. **Stacking — measured.** `DonchianTrendStrategy._process_signal` never
   checks for resting entry orders, so every new channel high while
   flat adds another GTC MIT. Re-running the 26-market backtest once
   NautilusTrader could load again (identical result: 1838 positions,
   +$378,306.72) with the fills report saved
   (`runners/run_trend_portfolio_backtest.py --fills-csv`):
   **399 of 2,217 entry fills (18%) landed on an already-open
   same-direction position**, up to 4 layers in one position; 105
   entries filled more than 20 days after submission, the oldest after
   **413 days**. The paper strategy runs the same code path.
3. **Sizing on back-adjusted prices.** Ratio back-adjustment scales old
   prices (CL ~0.7x in 2020), so ATR-risk sizing and notional caps on
   the catalog series mis-size every position except the most recent
   contract's.
4. **Costs.** The Nautilus run's "one tick" slippage used the catalog's
   price grid (ZN $0.001 instead of $15.625 per contract, ZC $0.50
   instead of $12.50, ...); the harness charges the real tick.
5. **Bars.** Nautilus counted CME Sunday-session bars as days (a
   55-bar channel was ~46 weekdays); the harness uses weekdays.

The harness accounting was also spot-checked trade by trade (e.g. CL
long 2020-11-23 → 2021-02-24 take-profit: price gain $40.1k on 2
contracts, booked $39.3k — the difference is contango roll cost and
commissions, as it should be).

**Conclusion.** The earlier "+37.8% over 14.5 years" describes a
pullback-entry variant with stacked entries (18% of fills), not the breakout
rule. Measured as designed, the breakout rule lost money over
2011-07 → 2024-12. That strengthens, rather than changes, the case for
Trend v2 — and means the paper strategy should not be judged on the
old number.

The 112 take-profit exits netted +$3.7M while everything else lost:
the 12-ATR backstop cut short exactly the trends the system lives on.

## Event-risk gate in a real NautilusTrader run

Same 26-market backtest with `--event-gate shadow`: 110
`EVENT_RISK_SHADOW` audit rows (109 FOMC, 1 abnormal gap) and a
result identical to the cent to `--event-gate off` — shadow mode
records, it never changes a trade.
