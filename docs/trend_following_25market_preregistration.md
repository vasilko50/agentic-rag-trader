# Pre-registration: Donchian breakout, ~25-market portfolio, walk-forward gate

Written and committed BEFORE pulling any new data, replacing the 8-market
portfolio pre-registration's conclusion — not its recorded result, which
stands. That test found the portfolio result robust to parameter choice
(5/5 windows PnL-positive) and to any single market's removal (8/8
leave-one-out variants PnL-positive), but those two checks reuse the same
data and both are dominated by the same 2019-2022 episode: removing that
episode would very likely flip all 13 of those runs negative, so
"insensitive to specification" is not the same claim as "wins from
multiple independent sources." The one check that does split the sample
independently — 5 non-overlapping ~3-year walk-forward segments — found
only 1 clearly positive (a second barely so), with the whole 14.5-year
result coming from that single window.

Verdict on the 8-market result, stated plainly: **neither failed nor
validated.** Two hypotheses currently explain the data equally well —
(a) a genuine managed-futures profile that simply doesn't have enough
markets to guarantee an active trend within any given few-year window, or
(b) a rule set that happened to fit one large macro episode (COVID crash,
2021-22 commodity/inflation shock, BoJ policy divergence pushing JPY to
extremes). The data cannot currently discriminate between these — that is
the actual finding, not a disappointing result to explain away.

## Why more markets, not more tests

Trend following's statistical basis is the number of markets, not the
number of parameter variants tried on the same eight. Adding 15-17 more
markets is the one change that adds *no* degree of freedom to the rule
itself — the signal, its parameters, and the entry/exit logic are held
completely fixed. What it adds is more chances for *some* market to be
trending within any given walk-forward window, which is the actual
mechanism managed-futures diversification relies on.

## What's being tested

- **Instruments**: the 8 already validated (CL, NG, GC, HG, 6E, 6J, ZC,
  ZN) plus, subject to confirmed GLBX.MDP3 availability at pull time:
  energies RB (RBOB gasoline), HO (heating oil); metals SI (silver), PL
  (platinum); ags ZS (soybeans), ZW (wheat), ZM (soybean meal), LE (live
  cattle); rates ZB (30Y bond), ZF (5Y note), ZT (2Y note); FX 6A (AUD),
  6B (GBP), 6C (CAD), 6S (CHF); equity index RTY (Russell 2000), YM
  (Dow), NKD (Nikkei 225) if listed on CME/GLBX. Bund is explicitly
  excluded — it's Eurex-listed, not covered by Databento's GLBX.MDP3
  dataset. FDAX likewise excluded for the same reason. Any symbol that
  fails to resolve or has materially shorter history gets logged and
  dropped, not substituted after the fact.
- **Strategy**: Donchian breakout, **entry/exit fixed at 55/20** — the
  middle of the 5-window sweep (20/10, 40/20, 55/20, 80/40, 100/50), not
  the best-performing one (100/50). Picking the best in hindsight would
  itself be a fitting decision; the sweep's job was to confirm the
  approach isn't uniquely dependent on one window, not to select a
  winner.
- **Data**: same continuous front-month + ratio back-adjustment pipeline
  as the 8-market build, longest available GLBX.MDP3 history per symbol.
- **Evaluation**: portfolio-level (one shared account, one
  DonchianTrendStrategy instance per instrument), walk-forward segmented
  — non-overlapping ~3-year windows across the full available history,
  same as the 8-market robustness check.

## Success criteria (ALL must hold; decided now, not after seeing results)

1. **At least 3 of 5 walk-forward segments PnL-positive** (portfolio-wide,
   each segment independently).
2. **No single market contributes more than 25% of gross portfolio
   profit** (summed across all positive-PnL trades, not net — a
   concentration check on the *win* side specifically, since that's
   where the 6J episode showed up).

## What happens on each outcome

- **Both hold**: real, multi-episode evidence — proceed toward sandbox
  validation (paper trading infrastructure, live risk governance
  wiring), not further backtesting on this same data.
- **Either fails**: the rule does not go to sandbox. This is not a
  tuning trigger and not an exception to negotiate — per the explicit
  guidance this follows, if even ~25 markets still show ~1/5 positive
  segments, the answer is not "add more markets," it's "this rule
  doesn't clear the bar." The project's value in that case is the
  infrastructure and governance already built (data pipeline, risk
  engine, circuit breaker, audit trail, IS/OOS and walk-forward
  harnesses) — not nothing, but a different strategy signal would be
  needed on top of it.

## Known open question, not addressed by this test

Zero commission/slippage is currently modeled anywhere in this project's
backtests (confirmed: no fee model attached to any `add_venue()` call).
This doesn't bias the specific question this pre-registration asks
(walk-forward segment consistency doesn't depend on absolute cost level),
but it does mean every PnL number in this project so far, including
whatever comes out of this test, overstates real achievable returns.
Worth fixing before any live/paper deployment decision, independent of
this test's outcome.

As before: this document is not to be edited after the results are in.
