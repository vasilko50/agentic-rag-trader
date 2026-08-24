"""
Example script to test the agentic reviewer's decision making.
"""

import sys
import asyncio
from pathlib import Path
from datetime import datetime, timezone
from decimal import Decimal

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from core.enums import Side
from core.types import AccountSnapshot, TradeIntent
from agentic.rag_store import RAGStore
from agentic.context import ContextBuilder
from agentic.reviewer import AgenticReviewer


async def main():
    """Test the agentic reviewer's decision making."""
    print("="*60)
    print("TESTING AGENTIC REVIEWER")
    print("="*60)

    print("\n1. Initializing RAG store...")
    rag_store = RAGStore(
        collection_name="trading_knowledge",
        persist_directory="./data/rag_store"
    )

    playbook_dir = Path("playbooks")
    if playbook_dir.exists():
        for file in playbook_dir.glob("*.md"):
            rag_store.add_documents_from_file(file, doc_type="playbook")

    print("2. Creating context builder...")
    context_builder = ContextBuilder(rag_store=rag_store)

    print("3. Creating agentic reviewer...")
    reviewer = AgenticReviewer(
        context_builder=context_builder,
        llm_provider="openai",
        model="gpt-4-turbo-preview",
        timeout_seconds=10
    )

    print("4. Creating test trade intent...")
    intent = TradeIntent(
        instrument_id="SPY",
        side=Side.LONG,
        entry_price=Decimal("100.0"),
        stop_loss=Decimal("95.0"),
        take_profit=Decimal("110.0"),
        requested_qty=Decimal("100"),
        confidence=0.8,
        strategy_id="mean_reversion",
        timeframe="5min",
        generated_at=datetime.now(timezone.utc),
        reason="Mean reversion: RSI oversold, price at lower Bollinger Band",
        features={"rsi": 28.5, "bb_lower": Decimal("99.5")},
    )

    print("5. Building context...")
    market_state = {
        "price": 100.0,
        "volume": 1000000,
        "vix": 18.5
    }

    account = AccountSnapshot(
        equity=Decimal("100000"),
        cash=Decimal("100000"),
        margin_used=Decimal("0"),
        daily_pnl=Decimal("0"),
        weekly_pnl=Decimal("0"),
        positions={},
        timestamp=datetime.now(timezone.utc),
    )

    context = context_builder.build_context(intent, market_state, account)

    print("6. Getting reviewer decision...")
    print("   (Using fallback rule engine if OPENAI_API_KEY is not set)")

    verdict = await reviewer.review(intent, context, market_state)

    print("\n" + "="*60)
    print("REVIEWER VERDICT")
    print("="*60)
    print(f"Status: {verdict.status.value}")
    print(f"Size Multiplier: {verdict.size_multiplier}")
    print(f"Confidence: {verdict.confidence:.2f}")
    print(f"Model: {verdict.model_name}")
    print(f"\nReasoning:\n{verdict.reasoning}")

    if verdict.warnings:
        print(f"\nWarnings:")
        for warning in verdict.warnings:
            print(f"  - {warning}")

    print("\n" + "="*60)
    print("COST STATISTICS")
    print("="*60)
    stats = reviewer.get_cost_stats()
    print(f"Total Calls: {stats['total_calls']}")
    print(f"Total Tokens: {stats['total_tokens']}")
    print(f"Avg Tokens/Call: {stats['avg_tokens_per_call']:.0f}")
    print(f"Cached Responses: {stats['cached_calls']}")

    print("\n" + "="*60)
    print("TEST COMPLETE")
    print("="*60)


if __name__ == "__main__":
    asyncio.run(main())
