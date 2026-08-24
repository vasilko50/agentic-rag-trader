# Pre-registration: Donchian breakout on MCL (Micro WTI Crude), smallest-step test

Written and committed BEFORE running the OOS test on this instrument, per
the methodology lesson from the mean-reversion IS/OOS run: IWM looked
"consistently bad" on IS data (3 trades, 0% win rate) and reversed to
profitable on OOS — a result that would have been easy to rationalize
after the fact in either direction. Fixing the bar in advance removes
that degree of freedom.

## What's being tested

- **Instrument**: MCL (Micro WTI Crude Oil futures), continuous front-month
  contract, CME Globex (Databento dataset `GLBX.MDP3`).
- **Strategy**: Donchian channel breakout — classic/default parameters
  (20-day entry breakout, 10-day exit breakout; no optimization, no
  variants tried). Daily bars, not intraday — trend-following on
  commodities is conventionally a daily-bar system, and this is meant to
  be the simplest version of the idea, not a tuned one.
- **No agent review, no regime filter, no portfolio construction.** Just
  the raw signal against the existing hard risk engine, single instrument.
- **Rationale for existence** (the one-sentence story the RSI/BB
  mean-reversion approach never had): hedgers in commodity/FX futures
  pay a risk-transfer premium to speculators, and participant reaction to
  new information is gradual rather than instant, producing documented
  autocorrelation in returns that trend-following systems harvest. This
  is a testable hypothesis, not a proof.

## Split

- IS: first ~70% of available MCL history.
- OOS: final ~30%, untouched until the IS-only comparison (if any
  parameter variants are tried at all — default is to try none) is
  locked in.

## Success criteria (ALL must hold; decided now, not after seeing OOS results)

1. **OOS Sharpe ratio > 0.3**
2. **OOS total PnL > 0**
3. **At least 15 closed OOS trades** — fewer than that and any Sharpe/PnL
   number is not distinguishable from noise (see: IWM's 3-trade IS result).
4. **No single calendar month contributes more than 50% of total OOS
   profit** — a concentration check against the result being driven by
   one lucky move rather than a repeatable process.

## What happens on each outcome

- **All four hold**: there's something worth scaling up — proceed to
  more instruments (MGC, ZN, 6E, etc.) and the full basket, per the
  originally proposed factor-diversified set.
- **Any fail**: stop here. Per the explicit guidance this is built on —
  building out the rest of the futures pipeline (more instruments,
  regime filtering, cross-sectional momentum) before a single instrument
  clears this bar would just add more ways to find noise, not more
  information.

This document is not to be edited after the OOS run to make the
criteria fit whatever the result turns out to be. If the criteria turn
out to be wrong in hindsight, that's a lesson for the *next*
pre-registration, not a reason to retouch this one.
