# Pre-registration: Trend v2, frozen, on 14 markets no test has touched

Written and committed **before any price data for these markets was
downloaded** (only their contract definitions, for multipliers and tick
sizes). The rule is `trend_v2.md`'s, unchanged.

## Why this test

`trend_v2` failed its own bar on the 26-market universe (Sharpe 0.21 vs.
> 0.40), and every other way of re-using 2010-2024 data on those 26
markets is now contaminated: the rules, the outcome by year and by
market are all known. As a 20% sleeve next to a 60/40 it looked useful
(`sleeve_60_40`, informational only). The cleanest new evidence
available for the same period is **markets that have never been part of
any test** — a cross-sectional out-of-sample check of a frozen rule.

## Universe (chosen from contract metadata, before seeing any prices)

| Cluster | Markets | Data from |
|---|---|---|
| Equity Index | NQ (Nasdaq-100), EMD (S&P 400) | 2010 |
| Rates | UB (ultra bond), TN (ultra 10y) | 2010 / 2016 |
| FX | 6N (NZD), 6M (MXN) | 2010 |
| Metals | PA (palladium) | 2010 |
| Ags | KE (KC HRW wheat), ZL (soybean oil), HE (lean hogs) | 2010 |
| Softs | KC (coffee), SB (sugar #11), CC (cocoa), CT (cotton) — ICE US | 2019 |

Excluded, with the reason decided up front: ES (it is the 60/40
benchmark), NIY (same index as NKD, in yen), e-mini/micro duplicates
(QM, QG, E7, J7, MES, ...), interest-rate strips (ZQ, SR3, GE — the
volume-ranked "front" jumps among many listed months), BZ and other
products whose volume-ranked front contract flips constantly, BTC/ETH
(history from 2017/2021), Eurex (from 2025 only) and ICE Europe
(non-USD; from 2019 only).

Contract specs: `core/futures_specs.RESEARCH_SPECS`, from Databento
definitions (2024-12-02). Clusters: `research/engine.EXTRA_CLUSTERS`.

## What is fixed

Everything in `trend_v2.md`: three continuous Donchian speeds
(20/55/120) equally weighted, expanding-window forecast scaling and
FDM, 12% vol target, cluster-equal weights, IDM, risk overlay at 2x
target, 4x gross / 2x cluster notional caps, 10% buffer, next-open
execution, $4 + one real tick per contract per side, $1M compounding,
trading from 2011-07-01.

One difference, because it is what makes this data new: the evaluation
runs **through 2026-09-30**. For these markets 2025-26 is as untouched
as the rest. The five walk-forward windows are the same as before; the
2025-01 → 2026-09 stretch is reported as a sixth window and does not
count toward the 3-of-5 criterion.

Known effects of the frozen engine, accepted rather than patched: there
is no Energy market in this universe (5 clusters until 2019, 6 after);
until the softs start in 2019 their sixth of the risk budget is unused
(the engine doesn't renormalize weights over markets with data — the
same behaviour `trend_v2` had with RTY before 2017), partly offset by a
higher IDM.

## How independent this really is

Partly. These markets trade in the same years, and several are close
relatives of the original 26 (NQ/EMD vs. YM/RTY, UB vs. ZB, KE vs. ZW,
ZL vs. ZS/ZM, PA vs. PL), so their trend P&L will be correlated in time
with what is already known. The softs are the genuinely different
assets, but only from 2019. A pass here is evidence, not proof; only
future data (paper trading) is fully new.

## Success criteria (ALL must hold) — identical to `trend_v2`

1. Sharpe ratio (daily, net, 2011-07-01 → 2026-09-30) > 0.40.
2. Maximum drawdown better than -30%.
3. At least 3 of the 5 walk-forward windows (2010-2024) positive,
   mark-to-market.
4. No single market above 25% of the positive per-market net P&L.

## What happens on each outcome

- **Pass:** the main-universe failure and this pass conflict; neither
  overrides the other. Trend v2 becomes a candidate for a forward
  (paper) test, not for capital.
- **Fail:** consistent with the main result: Trend v2 is rejected as a
  standalone strategy. Its value as a sleeve is judged separately by
  `sleeve_new_markets.md`.

```json prereg
{
  "id": "trend_v2_new_markets",
  "title": "Trend v2 (frozen) on 14 never-tested markets, 2011-07 → 2026-09",
  "kind": "portfolio",
  "dataset": "glbx_ifus_new_markets_2010_2026",
  "data_span": "full",
  "universe": ["NQ", "EMD", "UB", "TN", "6N", "6M", "PA", "KE", "ZL", "HE", "KC", "SB", "CC", "CT"],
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
  "compare_with": ["trend_v2"]
}
```
