"""Tests for the pre-registration machinery (research/prereg.py,
research/ledger.py). The end-to-end checks run every committed spec's
code path on SYNTHETIC panels — they exist so pipeline bugs surface
before any spec touches real data, without anyone seeing a real result.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from research import ledger
from research import prereg as P
from tests.unit.test_research_harness import make_panel, noisy_closes

PREREG_DOCS = sorted(Path("docs/research/prereg").glob("*.md"))


def _spec(**overrides):
    spec = {
        "id": "toy_spec",
        "title": "toy",
        "kind": "portfolio",
        "universe": "all",
        "rules": [{"rule": "donchian_position", "params": {"lookback": 55}, "weight": 1.0}],
        "criteria": [{"metric": "sharpe", "op": ">", "value": 0.4}],
    }
    spec.update(overrides)
    return spec


@pytest.mark.parametrize("doc", PREREG_DOCS, ids=lambda p: p.name)
def test_committed_prereg_docs_parse(doc):
    spec = P.load_spec(doc)
    assert spec["id"] == doc.stem


@pytest.mark.parametrize("bad, message", [
    ({"rules": [{"rule": "magic", "params": {}, "weight": 1.0}]}, "unknown rule"),
    ({"rules": [{"rule": "donchian_position", "params": {"lookback": 5}, "weight": 1.0}]}, "outside allowed"),
    ({"rules": [{"rule": "donchian_position", "params": {"lookback": 55.5}, "weight": 1.0}]}, "outside allowed"),
    ({"rules": [{"rule": "donchian_position", "params": {"lookback": 55}, "weight": 0.5}]}, "sum to 1"),
    ({"rules": [{"rule": "ewmac", "params": {"fast": 64, "slow": 32}, "weight": 1.0}]}, "fast < slow"),
    ({"portfolio": {"commission_per_contract": 0.0}}, "not overridable"),
    ({"portfolio": {"vol_target": 0.5}}, "outside"),
    ({"criteria": [{"metric": "luck", "op": ">", "value": 1}]}, "unknown metric"),
    ({"criteria": []}, "non-empty"),
    ({"universe": ["CL", "BTC"]}, "universe"),
    ({"id": "Bad Id"}, "id must match"),
    ({"event_veto": {"policy": "vibes"}}, "event_veto.policy"),
    ({"data_span": "full"}, "only allowed on the new-markets dataset"),
    ({"data_span": "forever"}, "data_span"),
    ({"dataset": "some_other_data"}, "dataset must be"),
])
def test_validator_rejects(bad, message):
    with pytest.raises(P.SpecError, match=message):
        P.validate_spec(_spec(**bad))


def test_new_markets_universe_and_full_span_are_accepted_together():
    P.validate_spec(_spec(universe=["NQ", "KC"], data_span="full", dataset=P.NEW_MARKETS_DATASET))
    assert P.eval_end(_spec(data_span="full")) == P.HOLDOUT_END
    assert P.eval_end(_spec()) == P.MAIN_END


def test_extract_spec_requires_exactly_one_block():
    with pytest.raises(P.SpecError, match="exactly one"):
        P.extract_spec("no block here")
    block = "```json prereg\n" + json.dumps(_spec()) + "\n```"
    with pytest.raises(P.SpecError, match="exactly one"):
        P.extract_spec(block + "\n" + block)
    assert P.extract_spec("prose\n" + block)["id"] == "toy_spec"


def test_provenance_of_untracked_file(tmp_path):
    f = tmp_path / "draft.md"
    f.write_text("x")
    prov = P.provenance(f)
    assert prov["tracked"] is False and prov["clean"] is False


def test_ledger_fold_and_trial_stats(tmp_path):
    path = tmp_path / "ledger.jsonl"
    ledger.append({"id": "a", "status": "proposed", "dataset": ledger.MAIN_DATASET}, path)
    ledger.append({"id": "a", "status": "failed", "dataset": ledger.MAIN_DATASET, "sharpe": 0.1}, path)
    ledger.append({"id": "b", "status": "passed", "dataset": ledger.MAIN_DATASET, "sharpe": 0.5}, path)
    assert ledger.status_of("a", path) == "failed"
    n, std = ledger.trial_stats(ledger.MAIN_DATASET, path)
    assert n == 2  # the "proposed" line isn't an evaluated trial
    assert std == ledger.DEFAULT_TRIAL_SHARPE_STD  # fewer than 3 Sharpes -> conservative default


# ---------------------------------------------------------------------------
# End-to-end on synthetic panels
# ---------------------------------------------------------------------------

def _synthetic_panels(roots, n=1700, include_holdout=False):
    panels = {}
    for k, root in enumerate(roots):
        closes = noisy_closes(n, seed=100 + k, drift=0.0002 * ((-1) ** k), vol=0.012, start=50 + k)
        p = make_panel(closes, start="2010-06-07", root=root)
        p["month_idx"] = 2010 * 12 + 6.0
        p["next_month_idx"] = 2010 * 12 + 7.0
        p["next_close"] = p["close"] * (1 + 0.002 * ((-1) ** k))
        panels[root] = p
    return panels


@pytest.fixture
def synthetic(monkeypatch):
    def fake_load(roots, raw_dir=None, include_holdout=False):
        return _synthetic_panels(list(roots), include_holdout=include_holdout)
    monkeypatch.setattr(P, "load_panels", fake_load)
    return fake_load


@pytest.mark.parametrize("doc_id", ["trend_v2", "carry", "trend_v2_carry", "donchian_55_20_baseline",
                                    "trend_v2_new_markets"])
def test_strategy_specs_run_end_to_end_on_synthetic_data(synthetic, doc_id):
    spec = P.load_spec(Path(f"docs/research/prereg/{doc_id}.md"))
    result = P.run_any(spec)
    assert len(result.positions.columns) == len(P.universe_of(spec))
    assert (result.positions.loc[: "2011-06-30"] == 0).all().all()  # nothing before trade_start
    ev = P.evaluate_strategy(spec, result, "2011-07-01", P.MAIN_END)
    assert len(ev["windows"]) == 5
    assert {r["criterion"] for r in ev["criteria"]}
    sens = P.sensitivity(spec, "2011-07-01", P.MAIN_END)
    assert [s["variant"] for s in sens] == ["costs x2.0", "capital $400,000"]
    if spec["kind"] == "portfolio":
        assert result.daily["gross_leverage"].max() <= 4.0 + 1e-6 + 0.5  # caps bind at decision time
