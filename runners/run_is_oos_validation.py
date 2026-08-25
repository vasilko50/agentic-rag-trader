"""In-sample / out-of-sample validation harness (Phase 3 methodology fix).

Why this exists: comparing parameter sets on the *whole* date range and
picking whichever looked better (as ``run_validation_suite.py`` alone
invites) is exactly how you fool yourself — the winning config may just
have fit the noise in that specific range. This script enforces the
correct order of operations:

    1. Split the catalog's date range into an in-sample (IS) period and
       a later, untouched out-of-sample (OOS) period.
    2. Compare candidate parameter sets *only* on IS data.
    3. Pick a winner using one pre-declared aggregate metric (total PnL
       across all symbols) — not per-symbol cherry-picking.
    4. Run the winner on OOS data exactly once. That number, not the IS
       number, is the honest estimate of how the strategy performs.

If OOS contradicts IS (sign flip, most symbols firing zero trades in
OOS, etc.), that is itself the finding — it means the IS result was
noise, not edge. This script surfaces that rather than hiding it.

Usage:
    python runners/run_is_oos_validation.py
    python runners/run_is_oos_validation.py --symbols SPY QQQ --is-end 2024-03-31
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from orchestrator.config import Config
from runners.run_validation_suite import run_one


@dataclass(frozen=True)
class ParamSet:
    label: str
    rsi_oversold: float
    rsi_overbought: float
    bb_touch_tolerance_pct: float


CANDIDATES = [
    ParamSet("baseline (30/70, 1.0%)", 30.0, 70.0, 1.0),
    ParamSet("tuned (35/65, 1.5%)", 35.0, 65.0, 1.5),
]


def run_period(
    symbols: list[str],
    catalog_path: str,
    params: ParamSet,
    start_date: str,
    end_date: str,
    period_label: str,
) -> list[dict]:
    rows = []
    for symbol in symbols:
        row = run_one(
            symbol, "off", catalog_path, pessimistic=False,
            tag_suffix=f"_{period_label}_{params.label.split()[0]}",
            rsi_oversold=params.rsi_oversold,
            rsi_overbought=params.rsi_overbought,
            bb_touch_tolerance_pct=params.bb_touch_tolerance_pct,
            start_date=start_date,
            end_date=end_date,
        )
        row["symbol"] = symbol
        rows.append(row)
    return rows


def aggregate_pnl(rows: list[dict]) -> float:
    return sum(r["pnl"] for r in rows if r["ok"] and r["pnl"] is not None)


def format_rows(rows: list[dict]) -> str:
    lines = ["| Symbol | Positions | PnL (USD) | Win Rate |", "|---|---|---|---|"]
    for r in rows:
        if r["ok"]:
            lines.append(f"| {r['symbol']} | {r['positions']} | {r['pnl']:.2f} | {r['win_rate']} |")
        else:
            lines.append(f"| {r['symbol']} | - | - | FAILED: {r['error']} |")
    return "\n".join(lines)


def parse_args() -> argparse.Namespace:
    config = Config.load_from_file()
    # NVDA excluded for the same reason as run_validation_suite.py: its raw
    # historical data has a known unadjusted 10:1 split (2024-06-10).
    default_symbols = [s for s in config.strategy.symbols if s != "NVDA"]

    parser = argparse.ArgumentParser(description="In-sample/out-of-sample validation")
    parser.add_argument("--symbols", nargs="+", default=default_symbols)
    parser.add_argument("--catalog-path", default="./data/catalog")
    # Catalog spans 2023-04-03 to 2024-12-30 (~21 months). ~70/30 split.
    parser.add_argument("--is-start", default="2023-04-01")
    parser.add_argument("--is-end", default="2024-06-30")
    parser.add_argument("--oos-start", default="2024-07-01")
    parser.add_argument("--oos-end", default="2024-12-31")
    parser.add_argument("--report-path", default="./data/is_oos_report.md")
    return parser.parse_args()


def main() -> int:
    args = parse_args()

    report_lines = [
        "# In-Sample / Out-of-Sample Validation Report",
        "",
        f"IS period: {args.is_start} to {args.is_end}",
        f"OOS period: {args.oos_start} to {args.oos_end}",
        f"Symbols: {', '.join(args.symbols)}",
        "",
        "## Step 1: Compare parameter sets on IS data only",
        "",
    ]

    is_results: dict[str, list[dict]] = {}
    is_totals: dict[str, float] = {}

    for params in CANDIDATES:
        print(f"=== IS run: {params.label} ===")
        rows = run_period(args.symbols, args.catalog_path, params, args.is_start, args.is_end, "IS")
        total = aggregate_pnl(rows)
        is_results[params.label] = rows
        is_totals[params.label] = total
        print(f"    aggregate IS PnL: {total:.2f}")

        report_lines.append(f"### {params.label} — aggregate PnL: {total:.2f} USD")
        report_lines.append("")
        report_lines.append(format_rows(rows))
        report_lines.append("")

    winner_label = max(is_totals, key=is_totals.get)
    winner_params = next(p for p in CANDIDATES if p.label == winner_label)

    report_lines.append(f"**Winner (highest aggregate IS PnL): {winner_label}**")
    report_lines.append("")
    report_lines.append("## Step 2: Run the winner on OOS data — exactly once")
    report_lines.append("")

    print(f"\n=== Winner: {winner_label} — running OOS exactly once ===")
    oos_rows = run_period(args.symbols, args.catalog_path, winner_params, args.oos_start, args.oos_end, "OOS")
    oos_total = aggregate_pnl(oos_rows)
    print(f"    aggregate OOS PnL: {oos_total:.2f}")

    report_lines.append(f"### {winner_label} on OOS — aggregate PnL: {oos_total:.2f} USD")
    report_lines.append("")
    report_lines.append(format_rows(oos_rows))
    report_lines.append("")

    is_total_for_winner = is_totals[winner_label]
    zero_trade_symbols = [r["symbol"] for r in oos_rows if r["ok"] and r["positions"] == 0]

    report_lines.append("## Interpretation")
    report_lines.append("")
    if is_total_for_winner > 0 and oos_total <= 0:
        report_lines.append(
            f"**Warning**: IS PnL was positive ({is_total_for_winner:.2f}) but OOS PnL is not "
            f"({oos_total:.2f}). This is the signature of overfitting to the IS window, not a "
            "validated edge — do not treat the IS result as predictive."
        )
    elif oos_total > 0 and is_total_for_winner > 0:
        report_lines.append(
            f"IS ({is_total_for_winner:.2f}) and OOS ({oos_total:.2f}) both positive — more "
            "consistent with a real (if still small-sample) effect than the single-period result "
            "was, but the trade count is still thin; treat as suggestive, not conclusive."
        )
    else:
        report_lines.append(
            f"IS PnL: {is_total_for_winner:.2f}, OOS PnL: {oos_total:.2f}. Neither period supports "
            "a positive edge for this parameter family on this symbol set."
        )

    if zero_trade_symbols:
        report_lines.append(
            f"\nZero OOS trades fired for: {', '.join(zero_trade_symbols)}. A symbol with no "
            "signals in the OOS window contributes no evidence either way — it isn't validated, "
            "it's untested."
        )

    report = "\n".join(report_lines) + "\n"
    report_path = Path(args.report_path)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(report, encoding="utf-8")

    print("\n" + report)
    print(f"Report saved to: {report_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
