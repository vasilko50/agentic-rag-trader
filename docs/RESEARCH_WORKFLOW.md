# Research workflow: hypothesis → pre-registration → one deterministic run

How strategy research is done in this repo, and where the LLM is (and
isn't) allowed to take part.

## The rule

Nothing is tested on market data unless its full specification —
rules, parameters, sizing, costs, success criteria — was committed to
git **before** the run. The machinery enforces this rather than
trusting it:

| Piece | What it does |
|---|---|
| `docs/research/prereg/<id>.md` | Prose (hypothesis, causal story, what would falsify it) + exactly one ` ```json prereg ` block: the complete, executable spec. Never edited after its result exists. |
| `research/prereg.py` | Parses and validates specs: closed rule vocabulary (`research/rules.RULES`) with integer parameter ranges, weights summing to 1, known metrics only. Costs, leverage caps, execution timing and the trading window are **not** overridable. |
| `runners/run_preregistered.py <doc>` | Refuses unless the doc is tracked by git with no local changes; records the commit; refuses to re-run an id that has a result (`--allow-rerun` exists and is recorded as an extra trial). Writes `docs/research/results/<id>.md/.json` and a ledger line. |
| `docs/research/ledger.jsonl` | Append-only record of every trial on the data (including the 8 Donchian configurations run before this workflow existed). Feeds the deflated Sharpe ratio every result reports. |
| `research/` | The pandas-only harness: daily panels from raw prices of the contract actually held (exact roll-day returns), forecast rules with expanding-window scaling, a vol-targeted portfolio simulator (next-open execution, real-tick costs, the live 4x/2x notional caps), metrics. Runs without NautilusTrader. |

The 2025-01-02 → 2026-09-30 data is a **holdout**: `research/data.load_panels`
doesn't read those files unless a test explicitly asks
(`include_holdout=True`), which only `holdout_2025_2026.md` does — once.

## Running a pre-registered test

```bash
python runners/run_preregistered.py docs/research/prereg/trend_v2.md --validate-only   # parse only
git add docs/research/prereg/trend_v2.md && git commit -m "Pre-register ..."
python runners/run_preregistered.py docs/research/prereg/trend_v2.md
git add docs/research && git commit -m "Results: trend_v2"
```

Data: `python runners/backfill_research_data.py` (Databento; second
contract by volume, ES benchmark, holdout, symbology — ~$1.40 for the
full set at `ohlcv-1d`).

## Where the LLM helps

### 1. Research assistant — proposes, never decides

```bash
python runners/propose_hypotheses.py --print-prompt          # what the model sees, no API call
python runners/propose_hypotheses.py --n 3 --focus "..."
```

The model sees the rule vocabulary and the ledger (with headline
outcomes) and must answer with hypotheses that have a causal story, a
falsification condition and an argument for why it isn't a re-tune of
a failed trial. `agentic/research_assistant.py` rebuilds each one into
a spec field by field and validates it with the same validator plus
house floors (criteria never looser than Sharpe > 0.30, drawdown better
than -30%, 3 of 5 walk-forward windows positive), rejecting duplicates
of existing rule sets. Survivors become **drafts** in
`docs/research/hypotheses/drafts/` and a `proposed` ledger line.

A draft runs only after a human reviews it, moves it to
`docs/research/prereg/` and commits it. Each run is one more trial in
the deflated Sharpe of everything after it — proposing is cheap,
testing is not.

### 2. Event risk — the calendar is deterministic, the LLM only reads it

`risk/event_calendar.py` is the only source of event information:
scheduled FOMC decision days (federalreserve.gov, 2010-2027), the
traded contract's roll window, abnormal opening gaps (in ATRs), and
`risk/custom_events.yaml` (hand-curated from primary sources; empty by
default). An LLM asked for event dates will invent plausible ones, so
it is never asked.

- `DonchianTrendStrategy` — `event_gate_mode`: `off` (default, so
  backtests are unchanged), `shadow` (audit-log `EVENT_RISK_SHADOW`, block
  nothing — what `run_paper.py` uses by default), `enforce` (HIGH flags
  block new entries; exits are never blocked).
- `AgenticReviewer` — the flags appear in a fenced EVENT RISK block; the
  system prompt says it is the only event data and not to invent
  others. Flags are part of the verdict cache key.
- Research harness — `event_veto: {"policy": "fomc_day_no_increase"}`
  in a spec, so whether the gate helps can be pre-registered and tested
  like anything else, before anyone switches it to `enforce`.

Refresh the FOMC list yearly (`FOMC_COVERED_THROUGH`; past that date the
gate emits a `CALENDAR_STALE` flag instead of going quiet).

### 3. Daily summary — facts first, narrative second

```bash
python monitoring/daily_summary.py                 # last 24h, LLM narrative (Hungarian)
python monitoring/daily_summary.py --date 2026-08-25 --no-llm --print
```

`collect_facts` is deterministic: heartbeat, equity history, circuit
breaker, the audit DB (read-only), the node's log files (entries,
exits, rejections with reasons, connectivity events, error templates)
and upcoming calendar events, plus rule-based anomalies
(`NODE_DIED_AFTER_DISCONNECT`, `BAR_STALE`, `RISK_CAP_NEAR`,
`REPEATED_REJECTION`, ...). The LLM gets these as a fenced data block
and returns a strict JSON narrative: why positions changed, what each
anomaly means, what a human should check. Items naming a market that
isn't in the facts are dropped; any failure falls back to a
deterministic report. The facts section is always in the output, so
every sentence can be checked. Reports go to `data/reports/` (not
committed — they contain account data) and show up in the dashboard.

## LLM transport note

All OpenAI SDK clients are built with an explicit `httpx` client
(`agentic/llm_client.http_client`). This venv's `pip_system_certs`
replaces `ssl.SSLContext` at startup, and the SDK's default transport
then fails every call with an opaque "Connection error".
