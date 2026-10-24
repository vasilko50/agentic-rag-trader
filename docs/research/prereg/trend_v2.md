# Pre-registration: Trend v2 — continuous multi-speed Donchian, volatility-targeted

Written and committed **before** this rule set has been run on any
market data. The runner (`runners/run_preregistered.py`) executes the
JSON block at the end of this file verbatim and refuses to run if this
file has uncommitted changes. This document is not edited after the
result exists; the result goes to `docs/research/results/trend_v2.md`.

## What problem this addresses

The Donchian 55/20 portfolio passed its walk-forward bar but is not
worth trading: ~2% a year with a -52% drawdown and a Sharpe near 0.2
(`docs/trend_following_25market_preregistration.md` and the account
report behind commit 83c48f3). Almost all of its profit came from
2020-2022. The diagnosis behind Trend v2 is that the *idea* (trend
premium across diversified futures) is sound but the *construction* is
crude:

- **One speed.** A single 55-day window either catches a given trend's
  timing or doesn't — a lot of the 2017 and 2023 losses were whipsaw at
  that one horizon.
- **Binary on/off.** Full size the day after a breakout, zero after the
  exit — the position doesn't express how strong the trend is.
- **Risk sized at entry, never after.** 1% risk per trade fixed when
  the trade opens; if the market's volatility doubles the position
  doesn't shrink. Nothing looks at the portfolio as a whole, which is
  how the backtest reached ~6.4x gross leverage with 20 of 26 markets
  open in one correlated episode.
- **A 12-ATR take-profit** that, by construction, exits the largest
  trends early — and those are where trend following makes its money.

## Causal story (unchanged from the earlier pre-registrations)

Hedgers pay a risk-transfer premium to speculators, and market
participants incorporate information gradually, producing time-series
momentum across asset classes (Moskowitz, Ooi & Pedersen 2012; Hurst,
Ooi & Pedersen, "A Century of Evidence on Trend-Following Investing").
The edge is small per market and shows up only across many markets and
years, which is why the construction — diversification and risk
control — matters as much as the signal.

## The rule set

All lookbacks and constants below are standard values from the
practitioner literature (Carver, *Systematic Trading* / *Leveraged
Trading*), chosen without looking at this data. Nothing is optimized.

**Signal** — three speeds of a *continuous* Donchian channel position,
the direct generalization of the old rule:

- For lookback L in {20, 55, 120} trading days:
  `raw_L = (close - (high_L + low_L)/2) / (high_L - low_L)` in [-0.5, +0.5],
  where high_L/low_L is the channel of the last L days (adjusted for
  rolls), smoothed by an EWMA of span L/4.
- Each speed scaled to an average absolute value of 1, cap +-2. The
  scalar is an **expanding-window** estimate pooled across markets: on
  any date it uses only data up to that date.
- Equal-weight average of the three, times a forecast-diversification
  multiplier `1/sqrt(w'Cw)` (C: expanding pooled correlation of the
  three speeds, floored at 0; FDM capped at 2.5), capped at +-2.

**Sizing** — volatility targeting:

- Contracts at forecast 1 = `equity x 12% x weight x IDM / (annualized vol x notional per contract)`.
- Instrument weights: equal per cluster (Energy, Metals, Ags, Rates, FX,
  Equity Index — the same clusters as `risk/notional_limits.py`), equal
  within a cluster.
- Volatility: 0.7 x EWMA(35-day) of daily returns + 0.3 x its trailing
  10-year mean.
- IDM: `1/sqrt(w'Hw)` from trailing 104-week correlations of weekly
  returns, floored at 0, re-estimated monthly, capped at 2.5.
- Target position = forecast x contracts-at-forecast-1.

**Risk controls**, applied to the targets in this order:

1. Portfolio risk overlay: if the ex-ante portfolio vol (trailing
   125-day covariance) exceeds 2x the 12% target, scale everything down
   to 24%.
2. The live system's own caps: gross notional <= 4x equity, any one
   cluster <= 2x equity.
3. No-trade buffer: trade only when the position is more than 10% of
   the forecast-1 position away from its target, and then only to the
   edge of the buffer; whole contracts.

No stop-losses and no take-profit: the forecast going to zero *is* the
exit, and position size already shrinks with rising volatility.

## Simulation conventions (shared by every test in this round)

- Data: GLBX.MDP3 daily bars, 26 markets (same set as the 25-market
  test), front contract by volume, raw prices of the contract actually
  held; roll-day returns measured on the incoming contract. Built by
  `research/data.py`.
- Decisions at day t's close, execution at day t+1's **open**.
- Costs: $4 commission + one real exchange tick per contract per side
  (`core/futures_specs.TICK_VALUE_USD`); a roll is two sides.
- $1,000,000 starting capital, compounding, no interest credited (the
  P&L is an excess return).
- Trading from **2011-07-01**: the 120-day channel, the forecast scalar
  (needs ~half a year of pooled history) and the IDM (52 weeks) need
  the first year of data to warm up. Walk-forward window 1
  (2010-06-07 → 2013-06-07) therefore covers only ~2 years of trading.
- Evaluation window: 2011-07-01 → 2024-12-30. **The 2025-01-02 →
  2026-09-30 holdout is not loaded** (`research/data.load_panels`
  physically skips those files); it is used once, under
  `holdout_2025_2026.md`.

## What this test can and cannot show

This is the same 2010-2024 data every trend test in this repo has used,
and its broad shape is known (2020-2022 strong, 2017 and 2023-24 poor).
The rule set wasn't fitted to it, but the decision to try "a better
trend system" was made after seeing it — so this is **not** a clean
out-of-sample test. Two things partly compensate: the research ledger
counts every trial on this data and the result reports a deflated
Sharpe ratio, and the untouched 2025-2026 holdout gets a single look.

## Success criteria (ALL must hold)

1. Sharpe ratio (daily, net of costs, 2011-07-01 → 2024-12-30) > 0.40.
2. Maximum drawdown better than -30%.
3. At least 3 of the 5 walk-forward windows positive, measured as
   **mark-to-market equity change within the window** (not trades by
   open date — that method produced the retracted "-140%" figure).
4. No single market contributes more than 25% of the sum of the
   positive per-market net P&L.

Reported but not pass/fail: costs x2, $400k starting capital (roughly
the IB paper account — integer contracts bind much harder there),
correlation with the Donchian baseline and with a 60/40 proxy, yearly
returns, deflated Sharpe.

## What happens on each outcome

- **Pass:** Trend v2 becomes the trend candidate. Next step is
  implementing it as a Nautilus strategy (daily rebalancing to target
  positions, with the existing risk gates) and running it in paper —
  not more backtesting on this data. The holdout red-flag check still
  applies before any paper deployment.
- **Fail:** Trend v2 is not deployed and is **not** re-tuned on this
  data. Any successor needs its own pre-registration and counts as
  another trial in the ledger.

```json prereg
{
  "id": "trend_v2",
  "title": "Trend v2 — continuous multi-speed Donchian (20/55/120), vol-targeted at 12%",
  "kind": "portfolio",
  "universe": "all",
  "rules": [
    {"rule": "donchian_position", "params": {"lookback": 20}, "weight": 0.3333333333},
    {"rule": "donchian_position", "params": {"lookback": 55}, "weight": 0.3333333333},
    {"rule": "donchian_position", "params": {"lookback": 120}, "weight": 0.3333333334}
  ],
  "portfolio": {"vol_target": 0.12, "buffer_frac": 0.10},
  "period": {"trade_start": "2011-07-01"},
  "criteria": [
    {"metric": "sharpe", "op": ">", "value": 0.4, "label": "Sharpe > 0.40"},
    {"metric": "max_drawdown_abs", "op": "<", "value": 0.30, "label": "Max drawdown better than -30%"},
    {"metric": "windows_positive", "op": ">=", "value": 3, "label": "At least 3 of 5 walk-forward windows positive"},
    {"metric": "max_market_share", "op": "<=", "value": 0.25, "label": "No market above 25% of positive P&L"}
  ],
  "sensitivity": {"cost_multipliers": [2.0], "capitals": [400000]},
  "compare_with": ["donchian_55_20_baseline"]
}
```
