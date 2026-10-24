"""The research ledger: an append-only, committed record of every test
ever run (or proposed) on this project's futures data.

Why it exists: each extra variant tried on the same 2010-2024 data
raises the odds that the best one looks good by luck. The ledger keeps
the honest trial count that ``research.metrics.deflated_sharpe`` needs,
and gives the LLM research assistant the history of what was already
tried (so it doesn't re-propose a failed idea with new parameters).

One JSON object per line, never rewritten in place: a later status for
the same id is a NEW line; ``latest()`` folds them.
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

LEDGER_PATH = Path("docs/research/ledger.jsonl")

# Dataset tag for trials run on the GLBX.MDP3 futures data 2010-2024 —
# the data every trend test in this repo so far has used.
MAIN_DATASET = "glbx_futures_2010_2024"

# Statuses that mean "this configuration was actually evaluated on the
# data" — the ones that count as trials for the deflated Sharpe.
EVALUATED = {"passed", "failed", "informational", "historical"}

# Used when fewer than three evaluated trials report a Sharpe: a
# deliberately wide dispersion, which makes the deflation stricter.
DEFAULT_TRIAL_SHARPE_STD = 0.5


def read(path: Path | None = None) -> list[dict[str, Any]]:
    path = path or LEDGER_PATH
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def append(entry: dict[str, Any], path: Path | None = None) -> dict[str, Any]:
    path = path or LEDGER_PATH
    entry = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), **entry}
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")
    return entry


def latest(path: Path | None = None) -> dict[str, dict[str, Any]]:
    """id -> most recent entry for that id."""
    out: dict[str, dict[str, Any]] = {}
    for row in read(path):
        out[row["id"]] = row
    return out


def status_of(test_id: str, path: Path | None = None) -> str | None:
    row = latest(path).get(test_id)
    return row.get("status") if row else None


def trial_stats(dataset: str = MAIN_DATASET, path: Path | None = None) -> tuple[int, float]:
    """(number of evaluated trials, std of their annualized Sharpes) on
    one dataset, counting every evaluated entry — re-runs included."""
    rows = [r for r in read(path) if r.get("dataset") == dataset and r.get("status") in EVALUATED]
    sharpes = [r["sharpe"] for r in rows if isinstance(r.get("sharpe"), (int, float)) and not math.isnan(r["sharpe"])]
    if len(sharpes) >= 3:
        mean = sum(sharpes) / len(sharpes)
        std = math.sqrt(sum((s - mean) ** 2 for s in sharpes) / (len(sharpes) - 1))
    else:
        std = DEFAULT_TRIAL_SHARPE_STD
    return max(1, len(rows)), std
