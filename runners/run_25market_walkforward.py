"""The pre-registered 26-market walk-forward test from
docs/trend_following_25market_preregistration.md — entry/exit period
fixed at 55/20 (the middle of the earlier 5-window sweep, not the
best-performing one), non-overlapping ~3yr windows, full expanded symbol
set. Not meant to be re-parameterized casually — see the pre-
registration doc before changing anything here.

Runs the FULL continuous history ONCE and slices the resulting trades
by window post-hoc, rather than re-running the backtest 5 times with
different --start-date/--end-date. That first approach was tried and
found wrong: each independently-started run cold-starts the Donchian
channels at its own window boundary (same warmup bug caught earlier on
the single-instrument MCL analysis, recurring here) — the 5 segments'
summed PnL didn't match the full-period total by 3.7x. Slicing one
continuously-warmed run by ts_opened reconciles exactly (verified: the
sliced sum equals the full-period total to the cent), because there's
only ever one backtest run, with one warmup, from one start.

Usage:
    python runners/run_25market_walkforward.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import re
import subprocess

import pandas as pd

SYMBOLS = [
    "CL", "NG", "GC", "HG", "6E", "6J", "ZC", "ZN",
    "RB", "HO", "SI", "PL", "ZS", "ZW", "ZM", "LE",
    "ZB", "ZF", "ZT", "6A", "6B", "6C", "6S", "RTY", "YM", "NKD",
]

WINDOWS = [
    ("2010-06-07", "2013-06-07"),
    ("2013-06-07", "2016-06-07"),
    ("2016-06-07", "2019-06-07"),
    ("2019-06-07", "2022-06-07"),
    ("2022-06-07", "2024-12-30"),
]

CLUSTERS = {
    "Energy": ["CL", "NG", "RB", "HO"],
    "Metals": ["GC", "SI", "HG", "PL"],
    "Ags": ["ZC", "ZS", "ZW", "ZM", "LE"],
    "Rates": ["ZN", "ZB", "ZF", "ZT"],
    "FX": ["6E", "6J", "6A", "6B", "6C", "6S"],
    "Equity Index": ["RTY", "YM", "NKD"],
}

ENTRY_PERIOD = 55
EXIT_PERIOD = 20

# $4/contract/side commission (PerContractFeeModel, verified correctly
# charged). Slippage is NOT modeled via a Nautilus FillModel — tried
# (OneTickSlippageFillModel) and found unreliable on daily bars; instead
# it's built into signals/trend_following.py's entry_price itself (1
# tick against the position), paired with MARKET_IF_TOUCHED entries so
# the backtest isn't assuming a favorable limit fill on a breakout. Both
# are load-bearing parts of this pre-registered specification now, not
# incidental settings — changing either requires a new pre-registration.
PESSIMISTIC = True

POSITIONS_CSV = "./data/trend_25market_walkforward_positions.csv"


def main() -> int:
    print(f"Symbols ({len(SYMBOLS)}): {SYMBOLS}")
    print(f"Entry/exit: {ENTRY_PERIOD}/{EXIT_PERIOD} (fixed, pre-registered)")
    print(f"Pessimistic (commission + tick-adverse entries): {PESSIMISTIC}")
    print()

    print("Running the full continuous history once...")
    cmd = [
        sys.executable, "runners/run_trend_portfolio_backtest.py",
        "--symbols", *SYMBOLS,
        "--disable-circuit-breaker",
        "--entry-period", str(ENTRY_PERIOD),
        "--exit-period", str(EXIT_PERIOD),
        "--start-date", WINDOWS[0][0],
        "--end-date", WINDOWS[-1][1],
        "--run-tag", "25mkt_wf_full_csv",
        "--audit-db-dir", "./data/robustness_audit/25mkt_wf_full_csv",
        "--circuit-breaker-dir", "./data/robustness_cb/25mkt_wf_full_csv",
        "--positions-csv", POSITIONS_CSV,
    ]
    if PESSIMISTIC:
        cmd.append("--pessimistic")
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if result.returncode != 0:
        print("FAILED to regenerate positions CSV:", result.stderr.strip().splitlines()[-1])
        return 1

    df = pd.read_csv(POSITIONS_CSV)
    df["pnl"] = df["realized_pnl"].astype(str).str.replace(" USD", "").astype(float)
    df["ts_opened"] = pd.to_datetime(df["ts_opened"])
    df["symbol"] = df["instrument_id"].astype(str).str.split(".").str[0]

    total_pnl = df["pnl"].sum()
    total_trades = len(df)
    print(f"\nTotal (from CSV): trades={total_trades} pnl={total_pnl:,.2f}")
    pnl_match = re.search(r"Total realized PnL: (-?[\d,]+\.\d+) USD", result.stdout)
    if pnl_match:
        engine_pnl = float(pnl_match.group(1).replace(",", ""))
        if abs(total_pnl - engine_pnl) > 1.0:
            print(f"  WARNING: CSV total ({total_pnl:,.2f}) doesn't match engine summary ({engine_pnl:,.2f})")

    print("\n=== Walk-forward segments (sliced from the one continuous run) ===")
    print("| Window | Trades | PnL (USD) | Win Rate |")
    print("|---|---|---|---|")
    positive = 0
    segment_sum = 0.0
    segment_trades = 0
    for start, end in WINDOWS:
        mask = (df["ts_opened"] >= start) & (df["ts_opened"] < end)
        seg = df[mask]
        pnl = seg["pnl"].sum()
        n = len(seg)
        wins = int((seg["pnl"] > 0).sum())
        segment_sum += pnl
        segment_trades += n
        if pnl > 0:
            positive += 1
        win_pct = wins / n * 100 if n else 0.0
        print(f"| {start} to {end} | {n} | {pnl:,.2f} | {wins}/{n} ({win_pct:.1f}%) |")

    print(f"\nSum check: segments sum to {segment_sum:,.2f} over {segment_trades} trades "
          f"(should equal the total above)")
    print(f"\n**{positive}/{len(WINDOWS)} segments PnL-positive** (need >=3 to pass criterion 1)")

    print("\n=== Concentration checks (criterion 2) ===")
    gross_wins = df[df["pnl"] > 0].groupby("symbol")["pnl"].sum().sort_values(ascending=False)
    total_gross = gross_wins.sum()
    print(f"Total gross profit: {total_gross:,.2f}")
    print(f"Largest single market: {gross_wins.index[0]} at {gross_wins.iloc[0] / total_gross * 100:.1f}%")
    print(f"(need <=25% to pass criterion 2)")

    print("\nCluster gross-profit shares (not pre-registered, informational):")
    for cname, syms in CLUSTERS.items():
        cluster_gross = gross_wins[gross_wins.index.isin(syms)].sum()
        pct = cluster_gross / total_gross * 100
        print(f"  {cname}: {pct:.1f}%")

    return 0


if __name__ == "__main__":
    sys.exit(main())
