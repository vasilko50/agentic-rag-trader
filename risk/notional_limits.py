"""Portfolio-level notional/leverage caps — ex-ante order rejection at
the point a new entry would be submitted, not a post-hoc diagnostic.

Built after runners/diagnose_margin_constraint.py found the 26-market
backtest's gross exposure hit ~6.4x equity on 2023-10-06 ($11.39M
notional on $1.78M equity, 20 of 26 markets concurrently open — the
2023 rates/dollar macro episode collapsing a nominally-diversified
basket into one correlated bet), implying ~51% of equity tied up in
margin under an approximate 8% SPAN-like rate. Too close to a plausible
margin call to trust the backtested -51.85% drawdown as achievable on a
real account.

A liquidation-simulation model was considered and rejected: its answer
would only be as good as a reconstructed CME SPAN estimate (dynamic,
volatility-based, portfolio-netted — not something historically
reconstructible with confidence), so it would relocate the uncertainty
into a new, itself-unverified MarginCallActor code path rather than
resolve it. A structural notional cap sidesteps needing a margin model
at all: it directly controls the one thing that was actually oversized
(concurrent correlated exposure), enforced live exactly as backtested —
not a simulation-only safeguard.

Two caps, both expressed as a multiple of current portfolio equity:
- Gross: total notional across every open position, portfolio-wide.
- Cluster: total notional within one correlated-market cluster (the
  2023-10-06 episode was a single cluster — Rates — dominating; a
  gross-only cap wouldn't necessarily catch a repeat if it happened to
  net against unrelated exposure elsewhere in the portfolio).

Cluster definitions match docs/trend_following_25market_preregistration.md
and runners/run_25market_walkforward.py's CLUSTERS — same 26-market
grouping used throughout validation, not a new taxonomy.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Optional

CLUSTERS: dict[str, list[str]] = {
    "Energy": ["CL", "NG", "RB", "HO"],
    "Metals": ["GC", "SI", "HG", "PL"],
    "Ags": ["ZC", "ZS", "ZW", "ZM", "LE"],
    "Rates": ["ZN", "ZB", "ZF", "ZT"],
    "FX": ["6E", "6J", "6A", "6B", "6C", "6S"],
    "Equity Index": ["RTY", "YM", "NKD"],
}

_SYMBOL_TO_CLUSTER: dict[str, str] = {
    symbol: cluster for cluster, symbols in CLUSTERS.items() for symbol in symbols
}


def cluster_of(symbol_root: str) -> Optional[str]:
    return _SYMBOL_TO_CLUSTER.get(symbol_root)


@dataclass(frozen=True)
class NotionalCapConfig:
    """Both caps are multiples of current portfolio equity, not fixed
    dollar amounts — they scale with the account automatically.

    gross_leverage_cap=4.0: chosen directly from the diagnostic's worst
    point (6.4x observed) — 4x brings implied margin usage from ~51% to
    ~32% of equity under the same 8% proxy rate, leaving real headroom
    for a genuinely stressed, higher SPAN rate (see
    runners/diagnose_margin_constraint.py's stressed-rate re-check).

    cluster_leverage_cap=2.0: not derived from a specific historical
    number — a deliberate choice that a single cluster may use at most
    half the total allowed gross exposure, so one macro episode
    (Rates in 2023-10) can't alone consume the whole gross budget.
    Revisit if a real cluster legitimately needs more room and the
    gross cap is the one actually binding in practice.
    """

    gross_leverage_cap: float = 4.0
    cluster_leverage_cap: float = 2.0


def position_notional(quantity: Decimal, avg_px: Decimal, multiplier: Decimal) -> Decimal:
    return abs(Decimal(str(quantity))) * Decimal(str(avg_px)) * Decimal(str(multiplier))


def check_notional_caps(
    existing_gross_notional: Decimal,
    existing_cluster_notional: Decimal,
    new_position_notional: Decimal,
    equity: Decimal,
    cluster: Optional[str],
    config: NotionalCapConfig,
) -> Optional[str]:
    """Returns a rejection reason string, or None if the new position
    would keep both caps satisfied. Order of checks doesn't matter for
    correctness (both are checked against the SAME hypothetical
    post-entry state) — gross first only because it's the coarser,
    always-applicable one."""
    if equity <= 0:
        return "REJECTED_NOTIONAL_CAP"

    new_gross = existing_gross_notional + new_position_notional
    gross_cap = equity * Decimal(str(config.gross_leverage_cap))
    if new_gross > gross_cap:
        return "REJECTED_NOTIONAL_CAP"

    if cluster is not None:
        new_cluster = existing_cluster_notional + new_position_notional
        cluster_cap = equity * Decimal(str(config.cluster_leverage_cap))
        if new_cluster > cluster_cap:
            return "REJECTED_CLUSTER_CAP"

    return None
