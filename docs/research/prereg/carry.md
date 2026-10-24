# Pre-registration: Futures carry (roll yield), volatility-targeted

Written and committed **before** carry has been computed as a strategy
on any data (the only look at the carry *signal* so far was a data
sanity check on four markets — CL contango in 2015-17 and backwardation
in 2022, NG persistently in contango, gold's contango widening with
2023-24 interest rates — confirming the sign convention, not
performance). Carry is tested independently of Trend v2: it is a
different premium, so its result must not depend on how Trend v2 did.

## Causal story

A futures contract's price converges to spot as it approaches
expiry. When the curve slopes down (backwardation), a long position
rolls into cheaper contracts and earns the difference if spot doesn't
move; in contango, a short earns it. Across asset classes that slope
encodes the cost of storage and convenience yield (commodities), the
interest-rate differential (FX), the term premium plus roll-down
(bonds) and dividend yield minus financing (equity indices). Koijen,
Moskowitz, Pedersen & Vrugt ("Carry", JFE 2018) document a positive
carry premium in every one of these classes, with low correlation to
trend — which is why it's the natural second leg.

## The rule

- `carry = ln(front / next) x 12 / months_between_them` — the
  annualized roll yield between the held contract and the second
  contract by volume (`research/rules.carry`). Contract months come
  from Databento's raw symbols; days where the second contract isn't a
  later delivery month than the front (right after a roll) carry the
  last reading forward for up to 5 days, then go flat.
- Divided by the market's annualized volatility (a Sharpe-like carry),
  EWMA-smoothed with span 90 days — the smoothing also damps the
  seasonal curve shapes of ags and natural gas, which this simple
  front-vs-next measure does not otherwise correct for.
- Scaled to average |forecast| 1, cap +-2, with the same
  expanding-window pooled scalar as Trend v2.
- Sizing, risk overlay, notional caps, buffer, costs, execution,
  capital, start date and evaluation window: **identical to
  `trend_v2.md`** (see its "Simulation conventions").

Known weakness, accepted: front-vs-second carry is noisy for markets
with irregular contract cycles (ags, livestock) and for natural gas's
winter/summer curve. A 12-month-apart carry would fix that but needs
deeper curve data than this test pulls; adding it later is a separate
pre-registration.

## Success criteria (ALL must hold)

Lower Sharpe bar than Trend v2's: carry is valued here mainly as a
diversifier, and the literature's diversified-carry Sharpe after costs
is typically in the 0.3-0.6 range.

1. Sharpe ratio (daily, net, 2011-07-01 → 2024-12-30) > 0.30.
2. Maximum drawdown better than -30%.
3. At least 3 of the 5 walk-forward windows positive (mark-to-market).
4. No single market above 25% of the positive per-market net P&L.

## What happens on each outcome

- **Pass:** carry becomes a candidate leg; whether it's deployed
  depends on the combined test (`trend_v2_carry.md`).
- **Fail:** carry is not deployed and not re-tuned on this data.

```json prereg
{
  "id": "carry",
  "title": "Futures carry (front vs next roll yield / vol, 90-day smoothing), vol-targeted at 12%",
  "kind": "portfolio",
  "universe": "all",
  "rules": [
    {"rule": "carry", "params": {"smooth_span": 90}, "weight": 1.0}
  ],
  "portfolio": {"vol_target": 0.12, "buffer_frac": 0.10},
  "period": {"trade_start": "2011-07-01"},
  "criteria": [
    {"metric": "sharpe", "op": ">", "value": 0.3, "label": "Sharpe > 0.30"},
    {"metric": "max_drawdown_abs", "op": "<", "value": 0.30, "label": "Max drawdown better than -30%"},
    {"metric": "windows_positive", "op": ">=", "value": 3, "label": "At least 3 of 5 walk-forward windows positive"},
    {"metric": "max_market_share", "op": "<=", "value": 0.25, "label": "No market above 25% of positive P&L"}
  ],
  "sensitivity": {"cost_multipliers": [2.0], "capitals": [400000]},
  "compare_with": ["trend_v2", "donchian_55_20_baseline"]
}
```
