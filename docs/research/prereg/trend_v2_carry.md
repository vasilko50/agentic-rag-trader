# Pre-registration: Trend v2 + carry, combined (50/50)

Written and committed before either component has been run. Tests the
claim that motivated adding carry at all: two premia with low mutual
correlation make a better portfolio than either alone.

## The combination

One portfolio, one set of positions: the forecast is a weighted blend of
the four rules — the three Trend v2 speeds at 1/6 each and carry at 1/2
(i.e. 50% trend, 50% carry by forecast weight) — times the
forecast-diversification multiplier estimated (expanding window) across
all four. Everything else (sizing, risk overlay, caps, buffer, costs,
execution, window) is identical to `trend_v2.md`.

50/50 is fixed in advance, not fitted. Optimizing the split on this data
would be exactly the kind of in-sample choice this process exists to
avoid.

## Success criteria (ALL must hold)

1. **Diversification is real:** Sharpe strictly higher than the better
   of the two components' Sharpes (as recorded in the ledger by their
   own runs).
2. Maximum drawdown better than -30%.
3. At least 3 of the 5 walk-forward windows positive (mark-to-market).
4. No single market above 25% of the positive per-market net P&L.

**Gate:** the combination is a deployment candidate only if *both*
`trend_v2` and `carry` passed their own pre-registrations. If either
failed, this test still runs and is recorded, but as *informational* —
a strong blend can't rescue a component that failed on its own terms.

```json prereg
{
  "id": "trend_v2_carry",
  "title": "Trend v2 (20/55/120 continuous Donchian) + carry, 50/50 forecast weights",
  "kind": "portfolio",
  "universe": "all",
  "rules": [
    {"rule": "donchian_position", "params": {"lookback": 20}, "weight": 0.1666666667},
    {"rule": "donchian_position", "params": {"lookback": 55}, "weight": 0.1666666667},
    {"rule": "donchian_position", "params": {"lookback": 120}, "weight": 0.1666666666},
    {"rule": "carry", "params": {"smooth_span": 90}, "weight": 0.5}
  ],
  "portfolio": {"vol_target": 0.12, "buffer_frac": 0.10},
  "period": {"trade_start": "2011-07-01"},
  "deployable_requires": ["trend_v2", "carry"],
  "criteria": [
    {"metric": "sharpe_minus_max_dependency", "op": ">", "value": 0.0, "label": "Sharpe above the better component's Sharpe"},
    {"metric": "max_drawdown_abs", "op": "<", "value": 0.30, "label": "Max drawdown better than -30%"},
    {"metric": "windows_positive", "op": ">=", "value": 3, "label": "At least 3 of 5 walk-forward windows positive"},
    {"metric": "max_market_share", "op": "<=", "value": 0.25, "label": "No market above 25% of positive P&L"}
  ],
  "sensitivity": {"cost_multipliers": [2.0], "capitals": [400000]},
  "compare_with": ["trend_v2", "carry", "donchian_55_20_baseline"]
}
```
