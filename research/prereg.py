"""Machine-readable pre-registrations and the one code path that runs them.

A pre-registration is a markdown document under ``docs/research/prereg/``
whose prose explains the hypothesis and whose single fenced block

    ```json prereg
    { ...spec... }
    ```

is the exact, complete specification that gets executed. The runner
(``runners/run_preregistered.py``) refuses to execute a document that
isn't committed to git with no local modifications, records the commit
it ran from, and refuses to re-run an id that already has a result —
so "decided before seeing the results" is enforced mechanically rather
than promised. The LLM research assistant (``agentic/research_assistant.py``)
writes drafts in this same format; the same validator gates both.

Spec kinds:

- ``portfolio``: forecast rules -> research.engine.simulate.
- ``legacy_donchian``: research.legacy_donchian (the reference baseline).
- ``sleeve``: blend a passed candidate into a passive 60/40 proxy.
- ``holdout``: re-run candidates through the untouched 2025-2026 data.
- ``candles``: intraday candlestick patterns (research.candle_study).
- ``chart_patterns``: the course's 15 formations (research.pattern_study).
"""

from __future__ import annotations

import json
import math
import re
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from research import ledger
from research.candle_study import StudyConfig
from research.candles import DIRECTIONAL
from research.data import load_panels
from research.engine import PortfolioConfig, SimulationResult, simulate
from research.intraday import TIMEFRAMES
from research.legacy_donchian import LegacyDonchianConfig, simulate_legacy_donchian
from research.metrics import (
    WALK_FORWARD_WINDOWS, Criterion, correlation, deflated_sharpe, evaluate,
    max_drawdown, sharpe, summarize, window_pnl, yearly_returns,
)
from research.pattern_study import PatternConfig
from research.rules import RULES, combine_forecasts, raw_forecast, scale_forecasts

PREREG_DIR = Path("docs/research/prereg")
RESULTS_DIR = Path("docs/research/results")
RUN_ARTIFACT_DIR = Path("data/research_runs")

TRADED_ROOTS = [
    "CL", "NG", "GC", "HG", "6E", "6J", "ZC", "ZN",
    "RB", "HO", "SI", "PL", "ZS", "ZW", "ZM", "LE",
    "ZB", "ZF", "ZT", "6A", "6B", "6C", "6S", "RTY", "YM", "NKD",
]
# Markets no test touched before docs/research/prereg/trend_v2_new_markets.md
# (core/futures_specs.RESEARCH_SPECS). ICE softs only have data from 2019.
NEW_ROOTS = ["NQ", "EMD", "UB", "TN", "6N", "6M", "PA", "KE", "ZL", "HE", "KC", "SB", "CC", "CT"]
ALLOWED_ROOTS = TRADED_ROOTS + NEW_ROOTS
NEW_MARKETS_DATASET = "glbx_ifus_new_markets_2010_2026"
DATASETS = {ledger.MAIN_DATASET, NEW_MARKETS_DATASET}
MAIN_END = "2024-12-30"
HOLDOUT_START = "2025-01-02"
HOLDOUT_END = "2026-09-30"

INTRADAY_GOLD_DATASET = "glbx_gc_intraday_2010_2024"

KINDS = {"portfolio", "legacy_donchian", "sleeve", "holdout", "candles", "chart_patterns"}
METRICS = {"sharpe", "cagr", "annual_vol", "max_drawdown", "max_drawdown_abs",
           "windows_positive", "max_market_share",
           "sharpe_minus_benchmark", "max_dd_abs_minus_benchmark",
           "sharpe_minus_max_dependency", "placebo_p"}
OPS = {">", ">=", "<", "<="}
# PortfolioConfig fields a spec may override. Costs, caps and the
# trading window are deliberately NOT overridable: a hypothesis can't
# pass by assuming cheaper execution or more leverage than live allows.
OVERRIDABLE = {"vol_target", "buffer_frac", "vol_span", "idm_cap"}
OVERRIDE_RANGES = {"vol_target": (0.05, 0.20), "buffer_frac": (0.0, 0.3), "vol_span": (10, 120), "idm_cap": (1.0, 2.5)}
EVENT_VETO_POLICIES = {"fomc_day_no_increase"}

SPEC_BLOCK = re.compile(r"```json prereg\s*\n(.*?)\n```", re.DOTALL)


class SpecError(ValueError):
    """The pre-registration spec is malformed or asks for something the
    harness doesn't allow."""


# ---------------------------------------------------------------------------
# Parsing / validation
# ---------------------------------------------------------------------------

def extract_spec(markdown: str) -> dict[str, Any]:
    blocks = SPEC_BLOCK.findall(markdown)
    if len(blocks) != 1:
        raise SpecError(f"expected exactly one ```json prereg block, found {len(blocks)}")
    try:
        spec = json.loads(blocks[0])
    except json.JSONDecodeError as e:
        raise SpecError(f"prereg block is not valid JSON: {e}") from e
    validate_spec(spec)
    return spec


def load_spec(path: Path) -> dict[str, Any]:
    return extract_spec(Path(path).read_text(encoding="utf-8"))


def _criteria(raw: Any, field: str = "criteria") -> list[Criterion]:
    if not isinstance(raw, list) or not raw:
        raise SpecError(f"{field} must be a non-empty list")
    out = []
    for c in raw:
        if not isinstance(c, dict):
            raise SpecError(f"{field} entries must be objects")
        if c.get("metric") not in METRICS:
            raise SpecError(f"unknown metric {c.get('metric')!r}; allowed: {sorted(METRICS)}")
        if c.get("op") not in OPS:
            raise SpecError(f"unknown op {c.get('op')!r}")
        if not isinstance(c.get("value"), (int, float)) or isinstance(c.get("value"), bool):
            raise SpecError(f"criterion value must be a number: {c!r}")
        out.append(Criterion(c["metric"], c["op"], float(c["value"]), str(c.get("label", ""))))
    return out


def validate_spec(spec: dict[str, Any]) -> None:
    if not isinstance(spec, dict):
        raise SpecError("spec must be a JSON object")
    sid = spec.get("id")
    if not isinstance(sid, str) or not re.fullmatch(r"[a-z0-9_]{3,64}", sid):
        raise SpecError("id must match [a-z0-9_]{3,64}")
    if not isinstance(spec.get("title"), str) or not spec["title"].strip():
        raise SpecError("title is required")
    kind = spec.get("kind")
    if kind not in KINDS:
        raise SpecError(f"kind must be one of {sorted(KINDS)}")

    if kind in {"portfolio", "legacy_donchian"}:
        universe = spec.get("universe", "all")
        if universe != "all":
            if not isinstance(universe, list) or not universe or any(u not in ALLOWED_ROOTS for u in universe):
                raise SpecError(f"universe must be 'all' or a subset of {ALLOWED_ROOTS}")
        if spec.get("data_span", "main") not in ("main", "full"):
            raise SpecError("data_span must be 'main' (through 2024) or 'full' (through 2026-09-30)")
        if spec.get("dataset", ledger.MAIN_DATASET) not in DATASETS:
            raise SpecError(f"dataset must be one of {sorted(DATASETS)}")
        if spec.get("data_span") == "full" and spec.get("dataset") != NEW_MARKETS_DATASET:
            # The main universe's 2025-26 data is the one-time holdout.
            raise SpecError("data_span 'full' is only allowed on the new-markets dataset")
        _criteria(spec.get("criteria"))

    if kind == "portfolio":
        rules = spec.get("rules")
        if not isinstance(rules, list) or not rules:
            raise SpecError("portfolio spec needs a non-empty rules list")
        total = 0.0
        for r in rules:
            name = r.get("rule") if isinstance(r, dict) else None
            if name not in RULES:
                raise SpecError(f"unknown rule {name!r}; allowed: {sorted(RULES)}")
            _, ranges = RULES[name]
            params = r.get("params", {})
            if set(params) != set(ranges):
                raise SpecError(f"{name} needs exactly params {sorted(ranges)}, got {sorted(params)}")
            for k, v in params.items():
                lo, hi = ranges[k]
                if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
                    raise SpecError(f"{name}.{k}={v!r} outside allowed integer range [{lo}, {hi}]")
            if name == "ewmac" and params["fast"] >= params["slow"]:
                raise SpecError("ewmac requires fast < slow")
            w = r.get("weight")
            if not isinstance(w, (int, float)) or w <= 0:
                raise SpecError("every rule needs a positive weight")
            total += float(w)
        if not math.isclose(total, 1.0, abs_tol=1e-6):
            raise SpecError(f"rule weights must sum to 1, got {total}")
        for k, v in (spec.get("portfolio") or {}).items():
            if k not in OVERRIDABLE:
                raise SpecError(f"portfolio.{k} is not overridable (allowed: {sorted(OVERRIDABLE)})")
            lo, hi = OVERRIDE_RANGES[k]
            if not isinstance(v, (int, float)) or not lo <= v <= hi:
                raise SpecError(f"portfolio.{k}={v!r} outside [{lo}, {hi}]")
        veto = spec.get("event_veto")
        if veto is not None and veto.get("policy") not in EVENT_VETO_POLICIES:
            raise SpecError(f"event_veto.policy must be one of {sorted(EVENT_VETO_POLICIES)}")

    if kind == "sleeve":
        has_order = isinstance(spec.get("candidate_order"), list) and spec["candidate_order"]
        if not has_order and not isinstance(spec.get("candidate"), str):
            raise SpecError("sleeve spec needs candidate_order or a fixed candidate")
        if spec.get("data_span", "main") not in ("main", "full"):
            raise SpecError("data_span must be 'main' or 'full'")
        bench = spec.get("benchmark")
        if not isinstance(bench, dict) or not math.isclose(sum(bench.values()), 1.0, abs_tol=1e-9):
            raise SpecError("benchmark weights must sum to 1")
        if not spec.get("sleeve_weights"):
            raise SpecError("sleeve_weights required")
        _criteria(spec.get("criteria"))

    if kind == "holdout":
        if not isinstance(spec.get("candidates"), list) or not spec["candidates"]:
            raise SpecError("holdout spec needs candidates")
        if not isinstance(spec.get("red_flags"), dict):
            raise SpecError("holdout spec needs red_flags")

    if kind in {"candles", "chart_patterns"}:
        if kind == "chart_patterns":
            chart_patterns_config(spec)
        else:
            candles_config(spec)
            if spec.get("timeframe") not in TIMEFRAMES:
                raise SpecError(f"timeframe must be one of {sorted(TIMEFRAMES)}")
        if spec.get("root") != "GC":
            raise SpecError(f"{kind} spec: root must be 'GC' (the only market with intraday data)")
        if spec.get("dataset") != INTRADAY_GOLD_DATASET:
            raise SpecError(f"{kind} spec: dataset must be {INTRADAY_GOLD_DATASET!r}")
        _criteria(spec.get("criteria"))


# Costs are absent here on purpose: a spec can't assume cheaper trading.
CANDLE_RANGES = {"hold_bars": (1, 23), "min_history": (30, 1000), "first_year": (2012, 2020),
                 "placebo_runs": (200, 5000), "seed": (0, 2**31)}


def candles_config(spec: dict[str, Any]) -> StudyConfig:
    patterns = spec.get("patterns")
    if not isinstance(patterns, list) or not patterns or len(set(patterns)) != len(patterns):
        raise SpecError("patterns must be a non-empty list without repeats")
    unknown = sorted(set(patterns) - set(DIRECTIONAL))
    if unknown:
        raise SpecError(f"unknown or directionless patterns: {unknown}")
    return StudyConfig(patterns=tuple(patterns), **_study(spec, CANDLE_RANGES))


def _study(spec: dict[str, Any], ranges: dict[str, tuple[int, int]]) -> dict[str, int]:
    study = spec.get("study")
    if not isinstance(study, dict) or set(study) != set(ranges):
        raise SpecError(f"study needs exactly {sorted(ranges)}")
    for k, v in study.items():
        lo, hi = ranges[k]
        if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
            raise SpecError(f"study.{k}={v!r} outside allowed integer range [{lo}, {hi}]")
    return study


CHART_RANGES = {"time_limit": (1, 10), "min_activity_pct": (0, 50), "activity_bars": (5, 50),
                "placebo_runs": (200, 5000), "seed": (0, 2**31)}
# The finder and the trading rules are part of the specification.
CHART_CODE = ("research/chart_patterns.py", "research/pattern_study.py", "research/intraday.py",
              "research/candles.py", "research/candle_study.py", "research/metrics.py")


def chart_patterns_config(spec: dict[str, Any]) -> PatternConfig:
    chapters, timeframes = spec.get("chapters"), spec.get("timeframes")
    if (not isinstance(chapters, list) or not chapters or len(set(chapters)) != len(chapters)
            or not set(chapters) <= set(range(1, 16))):
        raise SpecError("chapters must be different numbers from 1 to 15")
    if (not isinstance(timeframes, list) or not timeframes or len(set(timeframes)) != len(timeframes)
            or not set(timeframes) <= set(TIMEFRAMES)):
        raise SpecError(f"timeframes must be different ones of {sorted(TIMEFRAMES)}")
    study = dict(_study(spec, CHART_RANGES))
    return PatternConfig(chapters=tuple(chapters), timeframes=tuple(timeframes),
                         min_activity=study.pop("min_activity_pct") / 100, **study)


# ---------------------------------------------------------------------------
# Git provenance
# ---------------------------------------------------------------------------

def _git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], capture_output=True, text=True)


def provenance(path: Path) -> dict[str, Any]:
    """Is the document committed, unmodified, and when was it committed?"""
    tracked = _git("ls-files", "--error-unmatch", str(path)).returncode == 0
    clean = tracked and _git("diff", "--quiet", "HEAD", "--", str(path)).returncode == 0
    log = _git("log", "-1", "--format=%H|%cI", "--", str(path)).stdout.strip() if tracked else ""
    commit, committed_at = (log.split("|") + [None, None])[:2] if log else (None, None)
    return {"tracked": tracked, "clean": clean, "commit": commit, "committed_at": committed_at}


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------

def universe_of(spec: dict[str, Any]) -> list[str]:
    u = spec.get("universe", "all")
    return list(TRADED_ROOTS) if u == "all" else list(u)


def uses_full_span(spec: dict[str, Any]) -> bool:
    return spec.get("data_span", "main") == "full"


def eval_end(spec: dict[str, Any]) -> str:
    return HOLDOUT_END if uses_full_span(spec) else MAIN_END


def dataset_of(spec: dict[str, Any]) -> str:
    return spec.get("dataset", ledger.MAIN_DATASET)


def portfolio_config(spec: dict[str, Any], **overrides) -> PortfolioConfig:
    cfg = PortfolioConfig(trade_start=spec.get("period", {}).get("trade_start", "2011-07-01"))
    cfg = replace(cfg, **(spec.get("portfolio") or {}))
    return replace(cfg, **overrides)


def build_forecast(spec: dict[str, Any], panels: dict[str, pd.DataFrame]) -> tuple[pd.DataFrame, pd.Series]:
    scaled, weights = [], []
    for r in spec["rules"]:
        scaled.append(scale_forecasts(raw_forecast(panels, r["rule"], **r.get("params", {}))))
        weights.append(float(r["weight"]))
    return combine_forecasts(scaled, weights)


def _event_veto(spec: dict[str, Any], panels: dict[str, pd.DataFrame]) -> pd.DataFrame | None:
    veto = spec.get("event_veto")
    if not veto:
        return None
    from risk.event_calendar import veto_frame  # local: keeps the harness importable without it
    index = pd.DatetimeIndex(sorted(set().union(*(p.index for p in panels.values()))))
    return veto_frame(index, list(panels), veto["policy"])


def run_portfolio(spec: dict[str, Any], include_holdout: bool | None = None, **cfg_overrides) -> SimulationResult:
    if include_holdout is None:
        include_holdout = uses_full_span(spec)
    panels = load_panels(universe_of(spec), include_holdout=include_holdout)
    forecast, fdm = build_forecast(spec, panels)
    end = HOLDOUT_END if include_holdout else MAIN_END
    cfg = portfolio_config(spec, trade_end=end, **cfg_overrides)
    result = simulate(panels, forecast, cfg, event_veto=_event_veto(spec, panels))
    result.notes["fdm_last"] = float(fdm.dropna().iloc[-1]) if fdm.notna().any() else None
    return result


def run_legacy(spec: dict[str, Any], include_holdout: bool | None = None, **cfg_overrides) -> SimulationResult:
    if include_holdout is None:
        include_holdout = uses_full_span(spec)
    panels = load_panels(universe_of(spec), include_holdout=include_holdout)
    params = dict(spec.get("legacy") or {})
    params.update(cfg_overrides)
    cfg = LegacyDonchianConfig(
        trade_start=spec.get("period", {}).get("trade_start", "2011-07-01"),
        trade_end=HOLDOUT_END if include_holdout else MAIN_END,
        **params,
    )
    return simulate_legacy_donchian(panels, cfg)


def run_any(spec: dict[str, Any], include_holdout: bool | None = None, **cfg_overrides) -> SimulationResult:
    if spec["kind"] == "portfolio":
        return run_portfolio(spec, include_holdout, **cfg_overrides)
    if spec["kind"] == "legacy_donchian":
        legacy_keys = {"cost_multiplier": "cost_multiplier", "capital": "capital"}
        return run_legacy(spec, include_holdout, **{legacy_keys[k]: v for k, v in cfg_overrides.items()})
    raise SpecError(f"run_any can't run kind {spec['kind']!r}")


def _trade_window(result: SimulationResult, start: str, end: str) -> tuple[pd.Series, pd.Series, pd.DataFrame]:
    s, e = pd.Timestamp(start), pd.Timestamp(end)
    eq = result.daily["equity"]
    ret = result.returns
    keep = (eq.index >= s) & (eq.index <= e)
    return eq[keep], ret[keep], result.pnl_by_market[keep]


def evaluate_strategy(spec: dict[str, Any], result: SimulationResult, start: str, end: str) -> dict[str, Any]:
    eq, ret, pnl = _trade_window(result, start, end)
    before = result.daily["equity"][result.daily.index < eq.index[0]]
    summary = summarize(eq, ret, pnl, base=float(before.iloc[-1]) if len(before) else result.config.capital)
    # Windows on the full equity curve: window 1 starts before trading,
    # its P&L is simply what was made once trading began.
    windows = window_pnl(result.daily["equity"][result.daily.index <= pd.Timestamp(end)], WALK_FORWARD_WINDOWS)
    extra = {}
    deps = spec.get("deployable_requires") or []
    if deps:
        dep_sharpes = [ledger.latest().get(d, {}).get("sharpe") for d in deps]
        known = [s for s in dep_sharpes if isinstance(s, (int, float))]
        # Missing dependency results -> NaN -> the criterion fails closed.
        extra["sharpe_minus_max_dependency"] = (
            summary["sharpe"] - max(known) if len(known) == len(deps) else float("nan")
        )
    passed, rows = evaluate(_criteria(spec["criteria"]), summary, windows, extra)
    # Full-span specs: the 2025-26 stretch is reported as a sixth window
    # but does not count toward windows_positive (same bar as trend_v2).
    extra_windows = window_pnl(result.daily["equity"], [(MAIN_END, HOLDOUT_END)]) if uses_full_span(spec) else []
    return {"summary": summary, "windows": windows, "extra_windows": extra_windows, "criteria": rows, "passed": passed,
            "yearly": {int(k): float(v) for k, v in yearly_returns(ret).items()}}


def sensitivity(spec: dict[str, Any], start: str, end: str) -> list[dict[str, Any]]:
    out = []
    sens = spec.get("sensitivity") or {}
    for cm in sens.get("cost_multipliers", []):
        res = run_any(spec, cost_multiplier=float(cm))
        eq, ret, _ = _trade_window(res, start, end)
        out.append({"variant": f"costs x{cm}", "sharpe": sharpe(ret), "max_drawdown": max_drawdown(eq),
                    "cagr": summarize(eq, ret)["cagr"]})
    for cap in sens.get("capitals", []):
        res = run_any(spec, capital=float(cap))
        eq, ret, _ = _trade_window(res, start, end)
        out.append({"variant": f"capital ${cap:,.0f}", "sharpe": sharpe(ret), "max_drawdown": max_drawdown(eq),
                    "cagr": summarize(eq, ret)["cagr"]})
    return out


def benchmark_returns(weights: dict[str, float], include_holdout: bool = False) -> pd.Series:
    """Constant-weight, unlevered blend of held-contract returns (excess
    returns: futures P&L carries no cash yield) — the passive 60/40 proxy."""
    panels = load_panels(list(weights), include_holdout=include_holdout)
    rets = pd.DataFrame({r: p["ret"] for r, p in panels.items()}).fillna(0.0)
    return sum(rets[r] * w for r, w in weights.items())


def save_daily(test_id: str, result: SimulationResult) -> Path:
    RUN_ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    path = RUN_ARTIFACT_DIR / f"{test_id}_daily.parquet"
    out = result.daily.copy()
    out["return"] = result.returns
    out.to_parquet(path)
    return path


def load_daily(test_id: str) -> pd.DataFrame:
    return pd.read_parquet(RUN_ARTIFACT_DIR / f"{test_id}_daily.parquet")


def deflation(returns: pd.Series, dataset: str = ledger.MAIN_DATASET) -> dict[str, Any]:
    """Trial count and Sharpe dispersion from the ledger for ``dataset``."""
    n, std = ledger.trial_stats(dataset)
    n += 1  # this run
    return {"n_trials": n, "trial_sharpe_std": std,
            "deflated_sharpe": deflated_sharpe(returns.dropna(), n_trials=n, trial_sharpe_std_annual=std)}


def corr_with(returns: pd.Series, other: pd.Series) -> float:
    return correlation(returns, other)


def fmt(x: Any, pct: bool = False, digits: int = 2) -> str:
    if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))):
        return "n/a"
    if pct:
        return f"{x * 100:.1f}%"
    if isinstance(x, float):
        return f"{x:,.{digits}f}"
    return str(x)


def np_float(x: Any) -> Any:
    if isinstance(x, (np.floating, np.integer)):
        return x.item()
    return x
