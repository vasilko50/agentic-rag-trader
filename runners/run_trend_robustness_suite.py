"""Robustness checks for the Donchian trend-following portfolio result —
run BEFORE any further expansion (more instruments, regime filtering,
portfolio sizing), per the explicit guidance this follows: those add
degrees of freedom on top of a single observation; these three checks
add none, only information about how fragile that one observation is.

Three checks, each a different question about the same $148k OOS result:

1. **Parameter sweep** — is the result a fluke of 20/10 specifically, or
   does a family of nearby Donchian windows also show positive
   structure? A wide plateau of positive results across 20/10, 40/20,
   55/20, 80/40, 100/50 is a different kind of evidence than one working
   window surrounded by failures. Run over the FULL history (not
   IS/OOS) — the point here is structural breadth, not re-validating a
   single config out of sample.

2. **Leave-one-market-out** — 8 reruns, each excluding one market from
   the 8, over the full history. Quantifies how much the portfolio
   result depends on any single market — the standing concern being 6J
   (JPY), which alone was ~85% of the OOS result.

3. **Walk-forward segments** — chops the full history into several
   non-overlapping ~3-year windows and reports each independently
   (still with the fixed 20/10 default, no re-fitting per window). A
   single IS/OOS split is one data point; several independent segments
   from the same underlying data show whether the 2010-2020 flatness
   found earlier was a regime, or the system's baseline state.

None of this re-runs the pre-registered IS/OOS test itself — that
result stands as recorded. This is a fragility check on top of it.

Usage:
    python runners/run_trend_robustness_suite.py
    python runners/run_trend_robustness_suite.py --checks param-sweep
    python runners/run_trend_robustness_suite.py --checks leave-one-out walk-forward
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

DEFAULT_SYMBOLS = ["CL", "NG", "GC", "HG", "6E", "6J", "ZC", "ZN"]
FULL_START = "2010-06-07"
FULL_END = "2024-12-30"

ORDERS_RE = re.compile(r"Orders filled: (?P<orders>\d+)")
POSITIONS_RE = re.compile(r"^Positions: (?P<positions>\d+)$", re.MULTILINE)
PNL_RE = re.compile(r"Total realized PnL: (?P<pnl>-?[\d,]+\.\d+) USD")
WIN_RE = re.compile(r"Win rate: (?P<wins>\d+)/(?P<total>\d+) \((?P<pct>[\d.]+)%\)")
SHARPE_RE = re.compile(r"'Sharpe Ratio \(252 days\)': (?P<sharpe>-?[\d.]+|nan)")


def run_portfolio(
    symbols: list[str],
    start_date: str | None,
    end_date: str | None,
    entry_period: int,
    exit_period: int,
    run_tag: str,
    catalog_path: str = "./data/catalog",
    pessimistic: bool = False,
) -> dict:
    cmd = [
        sys.executable, "runners/run_trend_portfolio_backtest.py",
        "--symbols", *symbols,
        "--disable-circuit-breaker",
        "--entry-period", str(entry_period),
        "--exit-period", str(exit_period),
        "--run-tag", run_tag,
        "--catalog-path", catalog_path,
        "--audit-db-dir", f"./data/robustness_audit/{run_tag}",
        "--circuit-breaker-dir", f"./data/robustness_cb/{run_tag}",
    ]
    if start_date:
        cmd += ["--start-date", start_date]
    if end_date:
        cmd += ["--end-date", end_date]
    if pessimistic:
        cmd += ["--pessimistic"]

    result = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    row = {"ok": result.returncode == 0, "error": None}
    if not row["ok"]:
        row["error"] = result.stderr.strip().splitlines()[-1] if result.stderr.strip() else "unknown error"
        return row

    orders_m = ORDERS_RE.search(result.stdout)
    positions_m = POSITIONS_RE.search(result.stdout)
    pnl_m = PNL_RE.search(result.stdout)
    win_m = WIN_RE.search(result.stdout)
    sharpe_m = SHARPE_RE.search(result.stdout)

    row["orders"] = int(orders_m["orders"]) if orders_m else 0
    row["positions"] = int(positions_m["positions"]) if positions_m else 0
    row["pnl"] = float(pnl_m["pnl"].replace(",", "")) if pnl_m else 0.0
    row["win_rate"] = f"{win_m['wins']}/{win_m['total']} ({win_m['pct']}%)" if win_m else "n/a"
    row["sharpe"] = sharpe_m["sharpe"] if sharpe_m else "n/a"
    return row


def check_param_sweep() -> str:
    combos = [(20, 10), (40, 20), (55, 20), (80, 40), (100, 50)]
    lines = ["## 1. Parameter sweep (full history, all 8 markets)", ""]
    lines.append("| Entry/Exit | Positions | PnL (USD) | Win Rate | Sharpe |")
    lines.append("|---|---|---|---|---|")
    print("\n=== Parameter sweep ===")
    positive_count = 0
    for entry_p, exit_p in combos:
        tag = f"sweep_{entry_p}_{exit_p}"
        print(f"  Running {entry_p}/{exit_p}...")
        row = run_portfolio(DEFAULT_SYMBOLS, FULL_START, FULL_END, entry_p, exit_p, tag)
        if not row["ok"]:
            lines.append(f"| {entry_p}/{exit_p} | FAILED: {row['error']} | | | |")
            continue
        if row["pnl"] > 0:
            positive_count += 1
        lines.append(f"| {entry_p}/{exit_p} | {row['positions']} | {row['pnl']:,.2f} | {row['win_rate']} | {row['sharpe']} |")
        print(f"    positions={row['positions']} pnl={row['pnl']:,.2f} sharpe={row['sharpe']}")
    lines.append("")
    lines.append(f"**{positive_count}/{len(combos)} parameter windows PnL-positive over the full history.**")
    lines.append(
        "A wide plateau (most windows positive) supports structure over "
        "one lucky configuration; a lone positive window surrounded by "
        "losses is the signature of noise, not edge."
    )
    return "\n".join(lines)


def check_leave_one_out() -> str:
    lines = ["## 2. Leave-one-market-out (full history, default 20/10)", ""]
    lines.append("| Excluded market | Positions | PnL (USD) | Win Rate | Sharpe |")
    lines.append("|---|---|---|---|---|")
    print("\n=== Leave-one-market-out ===")
    for excluded in DEFAULT_SYMBOLS:
        remaining = [s for s in DEFAULT_SYMBOLS if s != excluded]
        tag = f"loo_ex_{excluded}"
        print(f"  Excluding {excluded}...")
        row = run_portfolio(remaining, FULL_START, FULL_END, 20, 10, tag)
        if not row["ok"]:
            lines.append(f"| -{excluded} | FAILED: {row['error']} | | | |")
            continue
        lines.append(f"| -{excluded} | {row['positions']} | {row['pnl']:,.2f} | {row['win_rate']} | {row['sharpe']} |")
        print(f"    positions={row['positions']} pnl={row['pnl']:,.2f} sharpe={row['sharpe']}")
    lines.append("")
    lines.append(
        "The row excluding 6J is the one that matters most given the "
        "OOS result's concentration there: if the portfolio stays "
        "PnL-positive (even if smaller) without 6J, that's compatible "
        "with a broader effect the 6J episode simply amplified. If it "
        "goes clearly negative, the earlier OOS pass reflects one "
        "market's regime, not a portfolio-level edge."
    )
    return "\n".join(lines)


def check_walk_forward() -> str:
    windows = [
        ("2010-06-07", "2013-06-07"),
        ("2013-06-07", "2016-06-07"),
        ("2016-06-07", "2019-06-07"),
        ("2019-06-07", "2022-06-07"),
        ("2022-06-07", "2024-12-30"),
    ]
    lines = ["## 3. Walk-forward segments (non-overlapping ~3yr windows, default 20/10, all 8 markets)", ""]
    lines.append("| Window | Positions | PnL (USD) | Win Rate | Sharpe |")
    lines.append("|---|---|---|---|---|")
    print("\n=== Walk-forward segments ===")
    positive_segments = 0
    total_segments = 0
    for start, end in windows:
        tag = f"wf_{start}_{end}"
        print(f"  Running {start} to {end}...")
        row = run_portfolio(DEFAULT_SYMBOLS, start, end, 20, 10, tag)
        if not row["ok"]:
            lines.append(f"| {start} to {end} | FAILED: {row['error']} | | | |")
            continue
        total_segments += 1
        if row["pnl"] > 0:
            positive_segments += 1
        lines.append(f"| {start} to {end} | {row['positions']} | {row['pnl']:,.2f} | {row['win_rate']} | {row['sharpe']} |")
        print(f"    positions={row['positions']} pnl={row['pnl']:,.2f} sharpe={row['sharpe']}")
    lines.append("")
    lines.append(f"**{positive_segments}/{total_segments} segments PnL-positive.**")
    lines.append(
        "Several independent segments from the same data show whether "
        "the earlier-observed 2010-2020 flatness is a regime "
        "(some segments positive, some flat/negative — expected for "
        "trend following) or the system's baseline state (nearly all "
        "segments flat/negative, with only the most recent one carrying "
        "the whole result)."
    )
    return "\n".join(lines)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Robustness checks for the Donchian trend-following portfolio")
    parser.add_argument(
        "--checks", nargs="+",
        choices=["param-sweep", "leave-one-out", "walk-forward"],
        default=["param-sweep", "leave-one-out", "walk-forward"],
    )
    parser.add_argument("--report-path", default="./data/trend_robustness_report.md")
    return parser.parse_args()


def main() -> int:
    args = parse_args()

    sections = []
    if "param-sweep" in args.checks:
        sections.append(check_param_sweep())
    if "leave-one-out" in args.checks:
        sections.append(check_leave_one_out())
    if "walk-forward" in args.checks:
        sections.append(check_walk_forward())

    report = "# Trend-Following Robustness Report\n\n" + "\n\n".join(sections) + "\n"
    report_path = Path(args.report_path)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(report, encoding="utf-8")

    print("\n" + report)
    print(f"Report saved to: {report_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
