"""Run the Phase 3 validation matrix (symbols x agent modes) in one shot.

Wraps ``runners/run_backtest.py`` as a subprocess per combination — kept
as separate processes rather than calling its ``main()`` in-loop because
each run needs its own BacktestEngine plus fresh audit-db / circuit-breaker
state files, and Nautilus's Rust-backed engine isn't designed to be
constructed repeatedly in one interpreter.

Usage:
    python runners/run_validation_suite.py
    python runners/run_validation_suite.py --symbols SPY QQQ --agent-modes off full
    python runners/run_validation_suite.py --pessimistic
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from orchestrator.config import Config

ORDERS_RE = re.compile(r"Orders filled: (?P<orders>\d+)")
POSITIONS_RE = re.compile(r"^Positions: (?P<positions>\d+)$", re.MULTILINE)
# total_pnl is printed with a thousands separator (f"{total_pnl:,.2f}"); the
# PnL/win-rate lines are only printed at all when there's at least one
# closed position, so both groups are optional (zero-trade runs are valid,
# not failures).
PNL_RE = re.compile(r"Total realized PnL: (?P<pnl>-?[\d,]+\.\d+) USD")
WIN_RATE_RE = re.compile(r"Win rate: (?P<wins>\d+)/(?P<total>\d+) \((?P<win_pct>[\d.]+)%\)")


def run_one(
    symbol: str,
    agent_mode: str,
    catalog_path: str,
    pessimistic: bool,
    tag_suffix: str = "",
    rsi_oversold: float | None = None,
    rsi_overbought: float | None = None,
    bb_touch_tolerance_pct: float | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict:
    tag = f"{symbol}_{agent_mode}{tag_suffix}" + ("_pessimistic" if pessimistic else "")
    cmd = [
        sys.executable,
        "runners/run_backtest.py",
        "--symbol", symbol,
        "--agent-mode", agent_mode,
        "--catalog-path", catalog_path,
        "--audit-db-path", f"./data/validation_audit_{tag}.db",
        "--circuit-breaker-state-path", f"./data/validation_cb_{tag}.json",
    ]
    if pessimistic:
        cmd.append("--pessimistic")
    if rsi_oversold is not None:
        cmd += ["--rsi-oversold", str(rsi_oversold)]
    if rsi_overbought is not None:
        cmd += ["--rsi-overbought", str(rsi_overbought)]
    if bb_touch_tolerance_pct is not None:
        cmd += ["--bb-touch-tolerance-pct", str(bb_touch_tolerance_pct)]
    if start_date is not None:
        cmd += ["--start-date", start_date]
    if end_date is not None:
        cmd += ["--end-date", end_date]

    result = subprocess.run(cmd, capture_output=True, text=True, timeout=900)

    row = {
        "symbol": symbol,
        "agent_mode": agent_mode,
        "pessimistic": pessimistic,
        "ok": result.returncode == 0,
        "orders": None,
        "positions": None,
        "pnl": None,
        "win_rate": None,
        "error": None,
    }

    if result.returncode != 0:
        row["error"] = result.stderr.strip().splitlines()[-1] if result.stderr.strip() else "unknown error"
        return row

    orders_match = ORDERS_RE.search(result.stdout)
    positions_match = POSITIONS_RE.search(result.stdout)
    if not orders_match or not positions_match:
        row["error"] = "could not parse BACKTEST SUMMARY from output"
        return row

    row["orders"] = int(orders_match["orders"])
    row["positions"] = int(positions_match["positions"])

    pnl_match = PNL_RE.search(result.stdout)
    win_match = WIN_RATE_RE.search(result.stdout)
    row["pnl"] = float(pnl_match["pnl"].replace(",", "")) if pnl_match else 0.0
    row["win_rate"] = f"{win_match['wins']}/{win_match['total']} ({win_match['win_pct']}%)" if win_match else "n/a (0 trades)"
    return row


def format_report(rows: list[dict]) -> str:
    lines = [
        "# Validation Suite Report",
        "",
        "| Symbol | Mode | Pessimistic | Orders | Positions | PnL (USD) | Win Rate | Status |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        if r["ok"]:
            status = "OK"
            cells = [r["orders"], r["positions"], f"{r['pnl']:.2f}", r["win_rate"]]
        else:
            status = f"FAILED: {r['error']}"
            cells = ["-", "-", "-", "-"]
        lines.append(
            f"| {r['symbol']} | {r['agent_mode']} | {r['pessimistic']} | "
            f"{cells[0]} | {cells[1]} | {cells[2]} | {cells[3]} | {status} |"
        )
    return "\n".join(lines) + "\n"


def parse_args() -> argparse.Namespace:
    config = Config.load_from_file()
    # NVDA's raw historical data has a known unadjusted 10:1 split
    # (2024-06-10) that would corrupt any backtest touching that date —
    # excluded by default until that's resolved, not forgotten.
    default_symbols = [s for s in config.strategy.symbols if s != "NVDA"]

    parser = argparse.ArgumentParser(description="Run the Phase 3 validation matrix")
    parser.add_argument("--symbols", nargs="+", default=default_symbols)
    parser.add_argument("--agent-modes", nargs="+", default=["off", "fallback_only"])
    parser.add_argument("--pessimistic", action="store_true", help="Also run each combination with pessimistic fill/latency")
    parser.add_argument("--catalog-path", default="./data/catalog")
    parser.add_argument("--report-path", default="./data/validation_report.md")
    parser.add_argument(
        "--rsi-oversold", type=float, default=None,
        help="Override strategy.rsi_oversold for every run in this suite (A/B comparison, doesn't touch config.yaml)",
    )
    parser.add_argument("--rsi-overbought", type=float, default=None)
    parser.add_argument("--bb-touch-tolerance-pct", type=float, default=None)
    parser.add_argument("--tag-suffix", default="", help="Extra label in audit-db/circuit-breaker filenames, so an A/B run's files don't collide with the default run's")
    return parser.parse_args()


def main() -> int:
    args = parse_args()

    rows: list[dict] = []
    combos = [(s, m, False) for s in args.symbols for m in args.agent_modes]
    if args.pessimistic:
        combos += [(s, m, True) for s in args.symbols for m in args.agent_modes]

    for symbol, agent_mode, pessimistic in combos:
        print(f"--- Running {symbol} / {agent_mode} / pessimistic={pessimistic} ---")
        row = run_one(
            symbol, agent_mode, args.catalog_path, pessimistic,
            tag_suffix=args.tag_suffix,
            rsi_oversold=args.rsi_oversold,
            rsi_overbought=args.rsi_overbought,
            bb_touch_tolerance_pct=args.bb_touch_tolerance_pct,
        )
        rows.append(row)
        if row["ok"]:
            print(f"    positions={row['positions']} pnl={row['pnl']:.2f} win_rate={row['win_rate']}")
        else:
            print(f"    FAILED: {row['error']}")

    report = format_report(rows)
    report_path = Path(args.report_path)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(report, encoding="utf-8")

    print("\n" + report)
    print(f"Report saved to: {report_path}")

    failed = [r for r in rows if not r["ok"]]
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
