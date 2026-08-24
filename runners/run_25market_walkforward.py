"""The pre-registered 26-market walk-forward test from
docs/trend_following_25market_preregistration.md — entry/exit period
fixed at 55/20 (the middle of the earlier 5-window sweep, not the
best-performing one), non-overlapping ~3yr windows, full expanded symbol
set. Not meant to be re-parameterized casually — see the pre-
registration doc before changing anything here.

Usage:
    python runners/run_25market_walkforward.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from runners.run_trend_robustness_suite import run_portfolio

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

ENTRY_PERIOD = 55
EXIT_PERIOD = 20


def main() -> int:
    print(f"Symbols ({len(SYMBOLS)}): {SYMBOLS}")
    print(f"Entry/exit: {ENTRY_PERIOD}/{EXIT_PERIOD} (fixed, pre-registered)")
    print()

    rows = []
    for start, end in WINDOWS:
        tag = f"25mkt_wf_{start}_{end}"
        print(f"Running {start} to {end}...")
        row = run_portfolio(SYMBOLS, start, end, ENTRY_PERIOD, EXIT_PERIOD, tag)
        rows.append((start, end, row))
        if row["ok"]:
            print(f"  positions={row['positions']} pnl={row['pnl']:,.2f} sharpe={row['sharpe']} win_rate={row['win_rate']}")
        else:
            print(f"  FAILED: {row['error']}")

    print("\n=== SUMMARY ===")
    positive = 0
    for start, end, row in rows:
        if row["ok"] and row["pnl"] > 0:
            positive += 1
        status = f"pnl={row.get('pnl'):,.2f}" if row["ok"] else f"FAILED: {row.get('error')}"
        print(f"{start} to {end}: {status}")
    print(f"\n{positive}/{len(rows)} segments PnL-positive (need >=3 to pass criterion 1)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
