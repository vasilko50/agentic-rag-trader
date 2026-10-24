"""Context Builder - gathers context for the agentic reviewer.

Deliberately has no database or Nautilus dependency: ``recent_trades``
and ``market_regime`` are passed in by the caller
(``nautilus_integration/strategy.py``), which is the layer that actually
knows how to pull recent fills out of Nautilus's ``Cache`` and how to run
``agentic/regime.py``. This keeps the whole ``agentic/`` package testable
with plain dicts and a RAGStore.
"""

from typing import Dict, Any, Optional, List
from datetime import datetime
from loguru import logger

from core.types import AccountSnapshot, TradeIntent
from agentic.rag_store import RAGStore


class ContextBuilder:
    """
    Builds context for the agentic reviewer.
    """

    def __init__(
        self,
        rag_store: RAGStore,
        max_context_tokens: int = 2000
    ):
        """
        Args:
            rag_store: RAGStore instance
            max_context_tokens: Maximum tokens for context (for compression)
        """
        self.rag_store = rag_store
        self.max_context_tokens = max_context_tokens

    def build_context(
        self,
        intent: TradeIntent,
        market_state: Dict[str, Any],
        account: AccountSnapshot,
        recent_trades: Optional[List[Dict[str, Any]]] = None,
        market_regime: Optional[str] = None,
        event_flags: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """
        Build complete context for the agentic reviewer.

        Args:
            intent: Proposed trade
            market_state: Current market state (price, vix, volume, ...)
            account: Current account snapshot
            recent_trades: Recently closed trades, newest first (fetched
                by the caller from Nautilus's Cache/execution reports)
            market_regime: Regime string from ``agentic/regime.py``,
                already detected by the caller
            event_flags: ``EventFlag.as_text()`` strings from
                ``risk/event_calendar.py`` — the deterministic calendar is
                the only source of event information the reviewer sees
        """
        context: Dict[str, Any] = {
            "signal": intent.model_dump(mode="json"),
            "current_positions": {
                iid: {"qty": float(p.qty), "avg_price": float(p.avg_price)}
                for iid, p in account.positions.items()
            },
            "daily_pnl": float(account.daily_pnl),
            "weekly_pnl": float(account.weekly_pnl),
            "account_equity": float(account.equity),
            "market_state": market_state,
            "timestamp": datetime.utcnow().isoformat(),
        }

        context["recent_trades"] = list(recent_trades or [])
        context["event_flags"] = list(event_flags or [])

        context["playbook_rules"] = self._get_playbook_rules(
            symbol=intent.instrument_id,
            strategy_type=intent.strategy_id,
        )

        context["similar_past_trades"] = self._get_similar_trades(intent)

        context["market_regime"] = market_regime or self._detect_market_regime(market_state)

        context = self._compress_context(context)

        return context

    def _get_playbook_rules(
        self,
        symbol: Optional[str] = None,
        strategy_type: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        query_parts = []

        if strategy_type:
            query_parts.append(strategy_type)

        if symbol:
            query_parts.append(symbol)

        query = " ".join(query_parts) if query_parts else "trading rules"

        results = self.rag_store.retrieve_playbook_rules(
            symbol=symbol,
            strategy_type=strategy_type,
            query=query
        )

        return [
            {
                "text": r["text"],
                "relevance": r["relevance"],
                "source": r["metadata"].get("source_file", "unknown"),
                "playbook_version": r["metadata"].get("playbook_version"),
            }
            for r in results
        ]

    def _get_similar_trades(self, intent: TradeIntent) -> List[Dict[str, Any]]:
        results = self.rag_store.retrieve_similar_trades(intent.model_dump(mode="json"))

        return [
            {
                "text": r["text"],
                "relevance": r["relevance"],
                "metadata": r["metadata"],
            }
            for r in results
        ]

    def _detect_market_regime(self, market_state: Dict[str, Any]) -> str:
        """Cheap fallback regime guess when the caller hasn't already run
        ``agentic/regime.py`` (e.g. in isolated unit tests)."""
        vix = market_state.get("vix", 20)
        price_change = market_state.get("price_change_pct", 0)

        if vix is None:
            vix = 20
        if price_change is None:
            price_change = 0

        if vix > 30:
            return "range_bound_high_vol"
        elif vix < 15:
            return "range_bound_low_vol"
        elif abs(price_change) > 2:
            return "trending"
        else:
            return "range_bound_low_vol"

    def _compress_context(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """Compress context to fit token limits by keeping only the most
        relevant items (migration plan requirement: context compression)."""
        if "recent_trades" in context and len(context["recent_trades"]) > 3:
            context["recent_trades"] = sorted(
                context["recent_trades"],
                key=lambda x: abs(x.get("pnl", 0) or 0),
                reverse=True
            )[:3]

        if "playbook_rules" in context and len(context["playbook_rules"]) > 5:
            context["playbook_rules"] = sorted(
                context["playbook_rules"],
                key=lambda x: x.get("relevance", 0),
                reverse=True
            )[:5]

        if "similar_past_trades" in context and len(context["similar_past_trades"]) > 3:
            context["similar_past_trades"] = sorted(
                context["similar_past_trades"],
                key=lambda x: x.get("relevance", 0),
                reverse=True
            )[:3]

        return context

    def summarize_context(self, context: Dict[str, Any]) -> str:
        signal = context.get("signal", {})

        summary_parts = [
            f"Signal: {signal.get('instrument_id')} {signal.get('side')} @ {signal.get('entry_price')}",
            f"Account Equity: ${context.get('account_equity', 0):,.2f}",
            f"Daily P&L: ${context.get('daily_pnl', 0):,.2f}",
            f"Open Positions: {len(context.get('current_positions', {}))}",
            f"Recent Trades: {len(context.get('recent_trades', []))}",
            f"Playbook Rules: {len(context.get('playbook_rules', []))}",
            f"Market Regime: {context.get('market_regime', 'unknown')}"
        ]

        return "\n".join(summary_parts)
