# Pre-registration: the futures strategy as a 20-30% sleeve next to a passive 60/40

Written and committed before any of the candidate strategies has been
run. The question isn't "does the strategy beat the stock market" — over
2011-2024 almost nothing did — but "does a passive investor's portfolio
get better by giving a slice of it to this strategy?" Trend following's
case rests on behaving differently when stocks and bonds fall together
(2022), so it has to be judged inside a portfolio.

## The benchmark

A passive 60/40 proxy built from futures already in the data: 60% ES
(S&P 500 e-mini) and 40% ZN (10-year note), unlevered, constant weights
(daily-rebalanced approximation of a monthly-rebalanced ETF pair).
Futures returns are *excess* returns (no cash yield), and so are the
strategy's — so the comparison is like-for-like; adding the T-bill rate
to both sides would turn them into ETF-style total returns without
changing any difference between them. ES is benchmark-only data and is
never traded.

## The candidate

The first of these whose own pre-registration **passed** (in this order):

1. `trend_v2_carry` (only "passed" if both components passed too),
2. `trend_v2`,
3. `carry`.

If none passed, the analysis runs on `trend_v2` and is recorded as
*informational* — a failed strategy doesn't become deployable because it
diversifies.

## The blends

`(1 - s) x 60/40 + s x candidate`, daily returns, for s = 20% and 30%,
over 2011-07-01 → 2024-12-30. The candidate runs at its own 12% vol
target.

## Success criteria, judged at s = 20% (s = 30% reported)

1. Blend Sharpe at least 0.05 above the 60/40 proxy's Sharpe.
2. Blend maximum drawdown no worse than the 60/40 proxy's.

Reported alongside: CAGR, vol, the 2022 return of each portfolio, and
the candidate's correlation with the 60/40 proxy.

```json prereg
{
  "id": "sleeve_60_40",
  "title": "Futures strategy as a 20-30% sleeve next to a passive 60/40 (ES/ZN) proxy",
  "kind": "sleeve",
  "candidate_order": ["trend_v2_carry", "trend_v2", "carry"],
  "fallback_candidate": "trend_v2",
  "benchmark": {"ES": 0.6, "ZN": 0.4},
  "sleeve_weights": [0.2, 0.3],
  "primary_weight": 0.2,
  "period": {"trade_start": "2011-07-01"},
  "criteria": [
    {"metric": "sharpe_minus_benchmark", "op": ">=", "value": 0.05, "label": "Blend Sharpe >= 60/40 Sharpe + 0.05"},
    {"metric": "max_dd_abs_minus_benchmark", "op": "<=", "value": 0.0, "label": "Blend max drawdown no worse than 60/40"}
  ]
}
```
