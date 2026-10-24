"""Ask the LLM research assistant for hypothesis drafts.

    python runners/propose_hypotheses.py --n 3 --focus "diversifiers for 2023-style rate shocks"
    python runners/propose_hypotheses.py --print-prompt      # show what the model would see; no API call

Writes reviewed-by-nobody drafts to docs/research/hypotheses/drafts/ and
a ``proposed`` ledger line per accepted draft. It never runs a backtest:
see agentic/research_assistant.py for the review -> commit -> run path.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from agentic.llm_client import LLMError, client_from_config
from agentic.research_assistant import SYSTEM_PROMPT, build_user_prompt, propose


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="LLM research assistant: propose hypothesis drafts")
    parser.add_argument("--n", type=int, default=3)
    parser.add_argument("--focus", default=None)
    parser.add_argument("--print-prompt", action="store_true")
    args = parser.parse_args()

    if args.print_prompt:
        print("=== SYSTEM ===\n" + SYSTEM_PROMPT + "\n\n=== USER ===\n" + build_user_prompt(args.n, args.focus))
        return 0

    try:
        llm = client_from_config()
    except LLMError as e:
        print(f"LLM not configured: {e}")
        return 1

    batch = propose(llm, n=args.n, focus=args.focus)
    for p in batch.accepted:
        print(f"ACCEPTED  {p.spec['id']}: {p.spec['title']} -> {p.draft_path}")
    for hid, reason in batch.rejected:
        print(f"REJECTED  {hid}: {reason}")
    print(f"\nLLM calls: {llm.stats.calls}, tokens: {llm.stats.tokens}")
    return 0 if batch.accepted else 1


if __name__ == "__main__":
    sys.exit(main())
