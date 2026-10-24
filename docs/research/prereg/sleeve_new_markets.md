# Pre-registration: a Trend v2 sleeve built only from never-tested markets

Written and committed **before any price data for these markets was
downloaded**.

## The hypothesis, and where it came from

`sleeve_60_40` (informational) showed that 20% of `trend_v2` next to a
passive 60/40 raised the Sharpe from 0.78 to 0.85 and cut the maximum
drawdown from -20.9% to -13.3%, even though `trend_v2` failed as a
standalone strategy. That observation was made on the 26 markets it
came from, so it can't be confirmed there. This test asks the same
question on data that played no part in forming it:

> A 20% sleeve of Trend v2, trading only markets no earlier test used,
> improves a passive 60/40 portfolio over 2011-07 → 2026-09.

The candidate is fixed: `trend_v2_new_markets`, whatever its own
standalone outcome — the sleeve claim is what's being tested here, and
it was stated before this data existed in the repo. Unlike
`sleeve_60_40` (which only allowed a *passed* strategy as candidate),
this test's result is therefore pass/fail, not informational.

## Setup

- Benchmark: 60% ES / 40% ZN futures, unlevered, constant weights,
  excess returns (as in `sleeve_60_40.md`). Both legs' 2010-2024 data
  has been seen before; only the strategy side is new.
- Blend: `(1 - s) x 60/40 + s x trend_v2_new_markets`, daily, s = 20%
  (judged) and 30% (reported), 2011-07-01 → 2026-09-30.

## Success criteria, at s = 20% (same as `sleeve_60_40`)

1. Blend Sharpe at least 0.05 above the 60/40 proxy's.
2. Blend maximum drawdown no worse than the 60/40 proxy's.

## What happens on each outcome

- **Pass:** evidence that Trend v2's value is as a diversifier. Next
  step is a forward paper test of Trend v2 as a sleeve (on the markets
  the account can actually size — see the $400k sensitivity of both
  trend tests), with its own pre-registered forward criteria. It does
  not make Trend v2 a standalone strategy and doesn't put capital on it.
- **Fail:** the trend-sleeve idea is dropped along with the standalone
  one.

```json prereg
{
  "id": "sleeve_new_markets",
  "title": "Trend v2 on never-tested markets as a 20-30% sleeve next to a 60/40 (ES/ZN) proxy, 2011-07 → 2026-09",
  "kind": "sleeve",
  "candidate": "trend_v2_new_markets",
  "data_span": "full",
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
