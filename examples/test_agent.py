"""
Example script to test agent decision making.
"""

import sys
import asyncio
from pathlib import Path
from datetime import datetime

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from agentic_rag.rag_store import RAGStore
from agentic_rag.context_builder import ContextBuilder
from agentic_rag.agent import TradingAgent
from strategy.signal import Signal


async def main():
    """Test agent decision making."""
    print("="*60)
    print("TESTING TRADING AGENT")
    print("="*60)
    
    # Initialize RAG store
    print("\n1. Initializing RAG store...")
    rag_store = RAGStore(
        collection_name="trading_knowledge",
        persist_directory="./data/rag_store"
    )
    
    # Load playbooks if not already loaded
    playbook_dir = Path("playbooks")
    if playbook_dir.exists():
        for file in playbook_dir.glob("*.md"):
            rag_store.add_documents_from_file(file, doc_type="playbook")
    
    # Create context builder
    print("2. Creating context builder...")
    context_builder = ContextBuilder(rag_store=rag_store)
    
    # Create agent (will use fallback if no API key)
    print("3. Creating trading agent...")
    agent = TradingAgent(
        context_builder=context_builder,
        llm_provider="openai",
        model="gpt-4-turbo-preview",
        timeout_seconds=10
    )
    
    # Create test signal
    print("4. Creating test signal...")
    signal = Signal(
        symbol="SPY",
        direction="LONG",
        entry_price=100.0,
        stop_loss=95.0,
        take_profit=110.0,
        size=100,
        confidence=0.8,
        reason="Mean reversion: RSI oversold, price at lower Bollinger Band",
        timestamp=datetime.utcnow(),
        strategy_name="mean_reversion",
        risk_reward_ratio=0,
        max_loss_dollars=0,
        entry_conditions={
            "rsi": 28.5,
            "bb_lower": 99.5
        }
    )
    
    # Build context
    print("5. Building context...")
    market_state = {
        "price": 100.0,
        "volume": 1000000,
        "vix": 18.5
    }
    
    account_state = {
        "equity": 100000,
        "daily_pnl": 0,
        "weekly_pnl": 0,
        "cash": 100000,
        "margin_used": 0,
        "positions": {}
    }
    
    context = context_builder.build_context(signal, market_state, account_state)
    
    # Get agent decision
    print("6. Getting agent decision...")
    print("   (Using fallback rule engine if OpenAI API key not set)")
    
    decision = await agent.decide(signal, context, market_state)
    
    # Display results
    print("\n" + "="*60)
    print("AGENT DECISION")
    print("="*60)
    print(f"Status: {decision.status}")
    print(f"Size Multiplier: {decision.size_multiplier}")
    print(f"Confidence: {decision.confidence:.2f}")
    print(f"Model: {decision.llm_model}")
    print(f"\nReasoning:\n{decision.reasoning}")
    
    if decision.warnings:
        print(f"\nWarnings:")
        for warning in decision.warnings:
            print(f"  - {warning}")
    
    # Cost stats
    print("\n" + "="*60)
    print("COST STATISTICS")
    print("="*60)
    stats = agent.get_cost_stats()
    print(f"Total Calls: {stats['total_calls']}")
    print(f"Total Tokens: {stats['total_tokens']}")
    print(f"Avg Tokens/Call: {stats['avg_tokens_per_call']:.0f}")
    print(f"Cached Responses: {stats['cached_calls']}")
    
    print("\n" + "="*60)
    print("TEST COMPLETE")
    print("="*60)


if __name__ == "__main__":
    asyncio.run(main())

