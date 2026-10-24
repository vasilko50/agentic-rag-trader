# DRAFT pre-registration: Rates and FX Macro Carry

> Drafted by the LLM research assistant (`route-llm`) on 2026-10-24 13:51 UTC. **Not reviewed.** To run it: review every line, move this file to `docs/research/prereg/`, commit, then `python runners/run_preregistered.py docs/research/prereg/financial_carry_fixed_income_fx.md`. Running it adds one trial to the ledger whatever the outcome.

## Causal story

Fixed income term premia and currency interest rate differentials reflect risk compensations paid by hedgers, borrowers, and central bank reserve managers to liquidity providers and capital providers. Unlike physical commodities where convenience yields, physical storage costs, and supply squeezes introduce severe tail risk, financial futures (interest rates and foreign exchange) exhibit cleaner structural carry dynamics governed by cash-and-carry arbitrage and central bank rate spreads.

## How this differs from earlier trials

The prior trial 'carry' applied carry blindly to all 26 markets (including notoriously volatile ags and energy term structures) with smooth_span=90, failing heavily (-0.26 Sharpe). This test restricts the universe strictly to financial futures (Bonds and FX) where CIP/UIP economic premia operate, and evaluates carry as a dedicated macro financial risk premium.

## Expected outcome

Positive risk-adjusted returns (Sharpe > 0.35) and lower drawdowns compared to all-asset carry, as restricting the universe to financial futures eliminates the commodity-specific inventory and term structure spikes that degraded earlier trials.

## What would falsify it

A Sharpe ratio <= 0.30 or max_drawdown_abs >= 0.25 falsifies the thesis that carry risk premia are sustainably extractable within financial futures under current implementation and cost models.

## Fixed conventions

Same harness conventions as `docs/research/prereg/trend_v2.md`: next-open execution, $4 + one real tick per contract per side, 4x/2x notional caps, 12% vol target unless overridden below, trading 2011-07-01 → 2024-12-30, holdout not loaded.

```json prereg
{
  "id": "financial_carry_fixed_income_fx",
  "title": "Rates and FX Macro Carry",
  "kind": "portfolio",
  "universe": [
    "6E",
    "6J",
    "ZN",
    "ZB",
    "ZF",
    "ZT",
    "6A",
    "6B",
    "6C",
    "6S"
  ],
  "rules": [
    {
      "rule": "carry",
      "params": {
        "smooth_span": 60
      },
      "weight": 1.0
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
      "value": 0.25,
      "label": "Max drawdown under 25%"
    },
    {
      "metric": "windows_positive",
      "op": ">=",
      "value": 3,
      "label": "Consistent positive windows"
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
    "vol_target": 0.1,
    "vol_span": 45,
    "buffer_frac": 0.15
  }
}
```
