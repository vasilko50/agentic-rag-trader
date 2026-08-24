"""Unit tests for the RAG store and context builder."""

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from core.enums import Side
from core.types import AccountSnapshot, TradeIntent
from agentic.rag_store import RAGStore
from agentic.context import ContextBuilder


class TestRAGStore:
    @pytest.fixture
    def rag_store(self, tmp_path):
        return RAGStore(
            collection_name="test_collection",
            persist_directory=str(tmp_path / "rag_store")
        )

    def test_add_document(self, rag_store):
        rag_store.add_document(
            text="Test document about risk management",
            metadata={"type": "playbook", "topic": "risk"},
            doc_id="test_doc_1"
        )

        results = rag_store.search("risk management", top_k=1)
        assert len(results) > 0
        assert "risk management" in results[0]["text"].lower()

    def test_add_documents_from_file(self, rag_store, tmp_path):
        test_file = tmp_path / "test_playbook.md"
        test_file.write_text("""
# Test Playbook

## Rule 1
- Never risk more than 1% per trade

## Rule 2
- Always use stop losses
""")

        rag_store.add_documents_from_file(
            file_path=test_file,
            doc_type="playbook",
            playbook_version="v1",
        )

        results = rag_store.search("stop losses", top_k=1)
        assert len(results) > 0
        assert results[0]["metadata"].get("playbook_version") == "v1"

    def test_metadata_filtering(self, rag_store):
        rag_store.add_document(
            text="SPY trading rules",
            metadata={"type": "playbook", "symbol": "SPY"},
            doc_id="spy_doc"
        )

        rag_store.add_document(
            text="QQQ trading rules",
            metadata={"type": "playbook", "symbol": "QQQ"},
            doc_id="qqq_doc"
        )

        results = rag_store.search(
            "trading rules",
            top_k=5,
            filter_metadata={"symbol": "SPY"}
        )

        for result in results:
            assert result["metadata"].get("symbol") == "SPY"

    def test_relevance_threshold(self, rag_store):
        rag_store.add_document(
            text="Completely unrelated text about cooking recipes",
            metadata={"type": "other"},
            doc_id="unrelated"
        )

        rag_store.add_document(
            text="Trading risk management rules and position sizing",
            metadata={"type": "playbook"},
            doc_id="relevant"
        )

        results = rag_store.search(
            "risk management",
            top_k=5,
            min_relevance=0.7
        )

        for result in results:
            assert result["relevance"] >= 0.7

    def test_retrieve_playbook_rules(self, rag_store):
        rag_store.add_document(
            text="Risk management: Never risk more than 1% per trade",
            metadata={"type": "playbook"},
            doc_id="rule1"
        )

        results = rag_store.retrieve_playbook_rules(query="risk management")
        assert len(results) > 0
        assert all(r["metadata"].get("type") == "playbook" for r in results)


class TestContextBuilder:
    @pytest.fixture
    def rag_store(self, tmp_path):
        store = RAGStore(
            collection_name="test_collection",
            persist_directory=str(tmp_path / "rag_store")
        )
        store.add_document(
            text="SPY trading rules: Most liquid, can trade larger size",
            metadata={"type": "playbook", "symbol": "SPY"}
        )
        return store

    @pytest.fixture
    def context_builder(self, rag_store):
        return ContextBuilder(rag_store=rag_store)

    @pytest.fixture
    def intent(self):
        return TradeIntent(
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
        )

    @pytest.fixture
    def account(self):
        return AccountSnapshot(
            equity=Decimal("100000"),
            cash=Decimal("100000"),
            margin_used=Decimal("0"),
            daily_pnl=Decimal("0"),
            weekly_pnl=Decimal("0"),
            positions={},
            timestamp=datetime.now(timezone.utc),
        )

    def test_build_context(self, context_builder, intent, account):
        market_state = {"price": 100.0, "volume": 1000000}

        context = context_builder.build_context(intent, market_state, account)

        assert "signal" in context
        assert "playbook_rules" in context
        assert "market_regime" in context
        assert context["signal"]["instrument_id"] == "SPY"

    def test_build_context_uses_supplied_recent_trades_and_regime(
        self, context_builder, intent, account
    ):
        recent_trades = [{"symbol": "SPY", "pnl": 42.0}]
        context = context_builder.build_context(
            intent,
            {"price": 100.0},
            account,
            recent_trades=recent_trades,
            market_regime="trending_bullish",
        )
        assert context["recent_trades"] == recent_trades
        assert context["market_regime"] == "trending_bullish"

    def test_compress_context(self, context_builder):
        context = {
            "recent_trades": [{"pnl": i} for i in range(10)],
            "playbook_rules": [{"relevance": i / 10} for i in range(10)]
        }

        compressed = context_builder._compress_context(context)

        assert len(compressed["recent_trades"]) <= 3
        assert len(compressed["playbook_rules"]) <= 5
