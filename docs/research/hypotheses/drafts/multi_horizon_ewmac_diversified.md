# DRAFT pre-registration: Multi-Horizon EWMAC Trend Portfolio

> Drafted by the LLM research assistant (`route-llm`) on 2026-10-24 13:51 UTC. **Not reviewed.** To run it: review every line, move this file to `docs/research/prereg/`, commit, then `python runners/run_preregistered.py docs/research/prereg/multi_horizon_ewmac_diversified.md`. Running it adds one trial to the ledger whatever the outcome.

## Causal story

Macro and structural price trends emerge gradually as institutional capital adjusts to monetary policy shifts, real growth shocks, and supply/demand mismatches. Market participants systematically under-react due to institutional constraints, capital deployment schedules, and disposition effects, creating multi-speed trending behaviour. By utilizing volatility-standardized moving average crossovers across medium and long horizons, the strategy extracts this trend premium while avoiding the cliff-edge whipsaw typical of extreme Donchian band breakouts.

## How this differs from earlier trials

All prior trend trials (donchian_8mkt_*, donchian_26mkt_*, donchian_55_20_baseline, and trend_v2) exclusively tested Donchian breakout/position rules. This hypothesis introduces the EWMAC rule class for the first time, testing volatility-standardized smooth moving average signals instead of channel extrema.

## Expected outcome

Sharpe ratio above 0.35 with controlled drawdowns under 28% across the 26-market universe, benefiting from smoother exposure transitions provided by volatility-scaled continuous EWMAC relative to pure Donchian position sizing.

## What would falsify it

Sharpe ratio <= 0.30 or max_drawdown_abs >= 0.28 indicates that volatility-standardized moving average trend extraction across these horizons fails to clear realistic execution and rollover drag on this universe.

## Fixed conventions

Same harness conventions as `docs/research/prereg/trend_v2.md`: next-open execution, $4 + one real tick per contract per side, 4x/2x notional caps, 12% vol target unless overridden below, trading 2011-07-01 → 2024-12-30, holdout not loaded.

```json prereg
{
  "id": "multi_horizon_ewmac_diversified",
  "title": "Multi-Horizon EWMAC Trend Portfolio",
  "kind": "portfolio",
  "universe": "all",
  "rules": [
    {
      "rule": "ewmac",
      "params": {
        "fast": 16,
        "slow": 64
      },
      "weight": 0.5
    },
    {
      "rule": "ewmac",
      "params": {
        "fast": 32,
        "slow": 128
      },
      "weight": 0.5
    }
  ],
  "period": {
    "trade_start": "2011-07-01"
  },
  "criteria": [
    {
      "metric": "sharpe",
      "op": ">",
      "value": 0.35,
      "label": "Sharpe exceeds house floor"
    },
    {
      "metric": "max_drawdown_abs",
      "op": "<",
      "value": 0.28,
      "label": "Max drawdown within limits"
    },
    {
      "metric": "windows_positive",
      "op": ">=",
      "value": 3,
      "label": "At least 3 positive windows"
    }
  ],
  "sensitivity": {
    "cost_multipliers": [
      2.0
    ],
    "capitals": [
      400000
    ]
  },
  "compare_with": [
    "trend_v2",
    "donchian_55_20_baseline"
  ],
  "portfolio": {
    "vol_target": 0.12,
    "vol_span": 60,
    "buffer_frac": 0.1
  }
}
```
