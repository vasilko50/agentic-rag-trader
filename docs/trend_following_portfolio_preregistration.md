# Pre-registration: Donchian breakout, 8-market portfolio, long history

Written and committed BEFORE running the OOS test, replacing
``docs/trend_following_mcl_preregistration.md`` — that test's own
outcome (11 trades, all clustered in a single ~12-month episode, then
2+ years of silence) showed the single-instrument/3.4-year design was
underpowered: ~1 statistical observation, no read possible in either
direction. What it did prove is that the pipeline itself works
end-to-end (continuous-contract pull, ratio back-adjustment, warmup-
correct signal, hard risk engine, IS/OOS harness).

Two criteria from that first pre-registration are explicitly retired,
not reused, because they were mismatched to trend-following's actual
payoff shape (thanks to external review that caught this before the
mistake compounded):

- **"OOS Sharpe > 0.3" stays**, but is now evaluated at the *portfolio*
  level, not per-instrument — trend following is inherently a portfolio
  strategy; a single market's result is noise by construction.
- **"No single month > 50% of profit" is dropped.** Managed-futures
  returns are documented to concentrate in a handful of large trend
  episodes (2008, 2014-15 oil, 2022 inflation) — that concentration is
  trend following's base case, not a red flag. Penalizing it would have
  penalized the strategy for behaving as designed.
- **"≥15 trades" becomes "≥100 trades, portfolio-wide"** — the old bar
  was sized for one instrument; widening to 8 markets is specifically
  meant to fix the sample-size problem, so the bar should scale with it.
- **New: "profit comes from at least 3 different markets and at least 2
  different years."** This is the correct diversification check for
  this strategy family — not "is profit smooth over time" (it won't be),
  but "is profit dependent on one lucky market/year, or does the edge
  show up in more than one place." A single dominant market or year
  isn't disqualifying on its own, but the strategy shouldn't be *entirely*
  dependent on one.

## What's being tested

- **Instruments** (full-size, not micro — micro contracts exist for
  live capital efficiency, not backtest history; several only launched
  2019-2021 and would re-introduce the short-history problem):
  CL (WTI crude), NG (Henry Hub gas), GC (gold), HG (copper), 6E (EUR),
  6J (JPY), ZC (corn), ZN (10Y note) — the same 6-factor spread
  (energy, energy, metal, metal, FX, FX, ag, rate) from the original
  proposed basket, dropping only the equity-index legs (ES/NQ), which
  the mean-reversion work already covers a version of via SPY/QQQ.
- **Strategy**: identical Donchian breakout, identical default
  parameters (20-bar entry, 10-bar exit) — no tuning, no per-market
  variants. The point is still whether the raw idea holds up, now with
  adequate sample size, not a better-tuned version of it.
- **Data**: continuous front-month (volume-roll, ``{root}.v.0``),
  ratio back-adjusted (same method as MCL, verified against known real
  tick values per instrument before backtesting — see contract-spec
  verification in ``runners/backfill_futures_continuous.py``). Longest
  history Databento's GLBX.MDP3 coverage provides for each symbol.
- **Evaluation**: one shared account, one ``DonchianTrendStrategy``
  instance per instrument, combined portfolio equity curve. Per-market
  breakdown is reported for the diversification check, but the pass/fail
  reads off the portfolio, not any single market.

## Split

IS: first ~70% of the combined date range across all 8 markets (by
calendar date, not by trade count). OOS: final ~30%, untouched until
the IS run (informational only — no parameter variants are being
tried, so there's nothing to select between) is complete.

## Success criteria (ALL must hold; decided now, not after seeing OOS results)

1. **Portfolio OOS Sharpe ratio > 0.3**
2. **Portfolio OOS total PnL > 0**
3. **At least 100 closed OOS trades, portfolio-wide**
4. **OOS profit is not entirely attributable to one market or one year**
   — at least 3 of the 8 markets and at least 2 different calendar years
   each contribute positive net PnL to the OOS total.

## What happens on each outcome

- **All four hold**: real, broad-based evidence worth taking seriously —
  proceed toward the fuller design (correlation-gated instrument
  expansion, regime classification, portfolio position sizing).
- **Any fail**: this specific signal family (naive Donchian, default
  parameters) doesn't clear the bar even with adequate sample size —
  stop tuning this exact approach and reconsider direction, per the
  standing guidance that repeated tuning without a one-sentence causal
  story just finds more noise.

As before: this document is not to be edited after the OOS run to fit
whatever the result turns out to be.
