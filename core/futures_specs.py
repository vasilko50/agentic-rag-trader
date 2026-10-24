"""Futures contract specs, kept free of any Nautilus import.

Moved out of ``runners/backfill_futures_continuous.py`` so code that
must run without NautilusTrader's native extensions (the pandas-only
research harness in ``research/``) can share the exact same multipliers
the backtest catalog and the live runners use. That module re-exports
both names, so existing ``from runners.backfill_futures_continuous
import FUTURES_SPECS`` imports keep working.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class FuturesSpec:
    multiplier: float  # dollars of P&L per 1.0 move in the *adjusted price series*
    price_precision: int
    exchange: str
    underlying: str


# Multiplier here is NOT always Databento's raw `unit_of_measure_qty` —
# ZC (corn, quoted in cents/bushel) and ZN (10Y note, quoted in % of par)
# need it scaled down; verified by cross-checking against each product's
# well-known real tick dollar-value (see conversation record / PR
# description): CL $10, NG $10, GC $10, HG $12.50, 6E $6.25, 6J $6.25,
# ZC $12.50, ZN $15.625 — all match with these multipliers.
FUTURES_SPECS: dict[str, FuturesSpec] = {
    "CL": FuturesSpec(multiplier=1_000, price_precision=2, exchange="XNYM", underlying="CL"),
    "NG": FuturesSpec(multiplier=10_000, price_precision=3, exchange="XNYM", underlying="NG"),
    "GC": FuturesSpec(multiplier=100, price_precision=1, exchange="XCEC", underlying="GC"),
    "HG": FuturesSpec(multiplier=25_000, price_precision=4, exchange="XCEC", underlying="HG"),
    "6E": FuturesSpec(multiplier=125_000, price_precision=5, exchange="XCME", underlying="6E"),
    "6J": FuturesSpec(multiplier=12_500_000, price_precision=7, exchange="XCME", underlying="6J"),
    "ZC": FuturesSpec(multiplier=50, price_precision=2, exchange="XCBT", underlying="ZC"),
    "ZN": FuturesSpec(multiplier=1_000, price_precision=6, exchange="XCBT", underlying="ZN"),
    "MCL": FuturesSpec(multiplier=100, price_precision=2, exchange="XNYM", underlying="CL"),
    # --- 25-market expansion (docs/trend_following_25market_preregistration.md) ---
    # All multipliers below cross-checked against each product's known
    # real tick dollar-value (min_price_increment x multiplier should
    # equal that figure) before trusting them — same cents-quoted-grain
    # and percent-of-par-note traps as ZC/ZN caught two of these
    # (ZS/ZW/LE quote in cents/lb or cents/bushel like corn; ZB/ZF/ZT
    # quote in % of par like ZN).
    "RB": FuturesSpec(multiplier=42_000, price_precision=4, exchange="XNYM", underlying="RB"),   # RBOB gasoline, tick $4.20
    "HO": FuturesSpec(multiplier=42_000, price_precision=4, exchange="XNYM", underlying="HO"),   # heating oil, tick $4.20
    "SI": FuturesSpec(multiplier=5_000, price_precision=3, exchange="XCEC", underlying="SI"),    # silver, tick $25.00
    "PL": FuturesSpec(multiplier=50, price_precision=2, exchange="XNYM", underlying="PL"),        # platinum, tick $5.00
    "ZS": FuturesSpec(multiplier=50, price_precision=2, exchange="XCBT", underlying="ZS"),        # soybeans (cents/bu), tick $12.50
    "ZW": FuturesSpec(multiplier=50, price_precision=2, exchange="XCBT", underlying="ZW"),        # wheat (cents/bu), tick $12.50
    "ZM": FuturesSpec(multiplier=100, price_precision=2, exchange="XCBT", underlying="ZM"),       # soybean meal ($/ton), tick $10.00
    "LE": FuturesSpec(multiplier=400, price_precision=3, exchange="XCME", underlying="LE"),       # live cattle (cents/lb), tick $10.00
    "ZB": FuturesSpec(multiplier=1_000, price_precision=5, exchange="XCBT", underlying="ZB"),     # 30Y bond (% of par), tick $31.25
    "ZF": FuturesSpec(multiplier=1_000, price_precision=7, exchange="XCBT", underlying="ZF"),     # 5Y note (% of par), tick $7.8125
    "ZT": FuturesSpec(multiplier=2_000, price_precision=8, exchange="XCBT", underlying="ZT"),     # 2Y note (% of par), tick $7.8125
    "6A": FuturesSpec(multiplier=100_000, price_precision=5, exchange="XCME", underlying="6A"),   # AUD, tick $5.00
    "6B": FuturesSpec(multiplier=62_500, price_precision=4, exchange="XCME", underlying="6B"),    # GBP, tick $6.25
    "6C": FuturesSpec(multiplier=100_000, price_precision=5, exchange="XCME", underlying="6C"),   # CAD, tick $5.00
    "6S": FuturesSpec(multiplier=125_000, price_precision=5, exchange="XCME", underlying="6S"),   # CHF, tick $6.25
    "RTY": FuturesSpec(multiplier=50, price_precision=2, exchange="XCME", underlying="RTY"),      # Russell 2000, tick $5.00
    "YM": FuturesSpec(multiplier=5, price_precision=0, exchange="XCBT", underlying="YM"),         # Dow, tick $5.00
    "NKD": FuturesSpec(multiplier=5, price_precision=0, exchange="XCME", underlying="NKD"),       # Nikkei 225/USD, tick $25.00
}

# Dollar value of ONE real minimum tick, per contract.
#
# Deliberately separate from ``price_precision``: precision is the
# catalog's decimal grid for the *back-adjusted* series, not the
# exchange's tick. Treating ``10 ** -price_precision`` as "one tick"
# (as signals/trend_following.py's entry-price slippage does) undercharges
# badly wherever the two differ — ZN's precision-6 grid is $0.001 per
# contract, its real tick $15.625; ZC's grid is $0.50, its real tick
# $12.50; same story for ZB/ZF/ZT/HG/6J. These are the real values,
# matching the per-symbol tick comments above.
TICK_VALUE_USD: dict[str, float] = {
    "CL": 10.0, "NG": 10.0, "GC": 10.0, "HG": 12.5, "6E": 6.25, "6J": 6.25,
    "ZC": 12.5, "ZN": 15.625, "MCL": 1.0, "RB": 4.2, "HO": 4.2, "SI": 25.0,
    "PL": 5.0, "ZS": 12.5, "ZW": 12.5, "ZM": 10.0, "LE": 10.0, "ZB": 31.25,
    "ZF": 7.8125, "ZT": 7.8125, "6A": 5.0, "6B": 6.25, "6C": 5.0, "6S": 6.25,
    "RTY": 5.0, "YM": 5.0, "NKD": 25.0,
    "ES": 12.5,
    # Research-only markets (RESEARCH_SPECS below).
    "NQ": 5.0, "EMD": 10.0, "UB": 31.25, "TN": 15.625, "6N": 5.0, "6M": 5.0,
    "PA": 50.0, "KE": 12.5, "ZL": 6.0, "HE": 10.0,
    "KC": 18.75, "SB": 11.2, "CC": 10.0, "CT": 5.0,
}

# Benchmark-only contracts: never traded by any strategy, used by the
# research harness to proxy a passive equity/bond portfolio (see
# docs/sleeve_and_holdout_preregistration.md).
BENCHMARK_SPECS: dict[str, FuturesSpec] = {
    "ES": FuturesSpec(multiplier=50, price_precision=2, exchange="XCME", underlying="ES"),
}

# Research-only markets: never part of any test before
# docs/research/prereg/trend_v2_new_markets.md, never traded live, so
# deliberately NOT in FUTURES_SPECS (whose keys are the default symbol
# list of the catalog backfill and the live runners). Multipliers are
# dollars per 1.0 of the price as Databento quotes it, derived from each
# product's Databento `definition` record on 2024-12-02
# (unit_of_measure_qty, min_price_increment, quote unit) — e.g. ZL is
# quoted in cents/lb on 60,000 lb, so $600 per cent and a $6.00 tick.
RESEARCH_SPECS: dict[str, FuturesSpec] = {
    "NQ": FuturesSpec(multiplier=20, price_precision=2, exchange="XCME", underlying="NQ"),          # $20 x index, tick 0.25 = $5
    "EMD": FuturesSpec(multiplier=100, price_precision=2, exchange="XCME", underlying="EMD"),       # $100 x S&P 400, tick 0.10 = $10
    "UB": FuturesSpec(multiplier=1_000, price_precision=5, exchange="XCBT", underlying="UB"),       # ultra bond, % of par, tick 1/32 = $31.25
    "TN": FuturesSpec(multiplier=1_000, price_precision=6, exchange="XCBT", underlying="TN"),       # ultra 10y, tick 1/64 = $15.625
    "6N": FuturesSpec(multiplier=100_000, price_precision=5, exchange="XCME", underlying="6N"),     # NZD, tick 0.00005 = $5
    "6M": FuturesSpec(multiplier=500_000, price_precision=6, exchange="XCME", underlying="6M"),     # MXN, tick 0.00001 = $5
    "PA": FuturesSpec(multiplier=100, price_precision=2, exchange="XNYM", underlying="PA"),         # palladium 100 oz, tick 0.50 = $50
    "KE": FuturesSpec(multiplier=50, price_precision=2, exchange="XCBT", underlying="KE"),          # KC HRW wheat, cents/bu, tick $12.50
    "ZL": FuturesSpec(multiplier=600, price_precision=2, exchange="XCBT", underlying="ZL"),         # soybean oil, cents/lb, tick $6.00
    "HE": FuturesSpec(multiplier=400, price_precision=3, exchange="XCME", underlying="HE"),         # lean hogs, cents/lb, tick $10
    # ICE Futures US (IFUS.IMPACT, history from 2018-12-23 only).
    "KC": FuturesSpec(multiplier=375, price_precision=2, exchange="IFUS", underlying="KC"),         # coffee, cents/lb on 37,500 lb, tick 0.05 = $18.75
    "SB": FuturesSpec(multiplier=1_120, price_precision=2, exchange="IFUS", underlying="SB"),       # sugar #11, cents/lb on 112,000 lb, tick $11.20
    "CC": FuturesSpec(multiplier=10, price_precision=0, exchange="IFUS", underlying="CC"),          # cocoa, $/t on 10 t, tick $10
    "CT": FuturesSpec(multiplier=500, price_precision=2, exchange="IFUS", underlying="CT"),         # cotton, cents/lb on 50,000 lb, tick $5
}
RESEARCH_DATASETS: dict[str, str] = {r: "GLBX.MDP3" for r in RESEARCH_SPECS} | {
    "KC": "IFUS.IMPACT", "SB": "IFUS.IMPACT", "CC": "IFUS.IMPACT", "CT": "IFUS.IMPACT",
}
