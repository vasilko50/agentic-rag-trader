"""
Context Builder - Gathers context for LLM decision making.
"""

from typing import Dict, Any, Optional, List
from datetime import datetime, timedelta
from loguru import logger

from strategy.signal import Signal
from agentic_rag.rag_store import RAGStore
from database.db_manager import DatabaseManager
from database.schema import Trade


class ContextBuilder:
    """
    Builds context for LLM decision making.
    Gathers relevant information from RAG store, database, and market data.
    """
    
    def __init__(
        self,
        rag_store: RAGStore,
        db_manager: Optional[DatabaseManager] = None,
        max_context_tokens: int = 2000
    ):
        """
        Initialize context builder.
        
        Args:
            rag_store: RAGStore instance
            db_manager: DatabaseManager instance (optional)
            max_context_tokens: Maximum tokens for context (for compression)
        """
        self.rag_store = rag_store
        self.db_manager = db_manager
        self.max_context_tokens = max_context_tokens
    
    def build_context(
        self,
        signal: Signal,
        market_state: Dict[str, Any],
        account_state: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Build complete context for LLM decision.
        
        Args:
            signal: Trading signal
            market_state: Current market state
            account_state: Current account state
            
        Returns:
            Context dictionary
        """
        context = {
            "signal": signal.to_dict(),
            "current_positions": account_state.get("positions", {}),
            "daily_pnl": account_state.get("daily_pnl", 0),
            "weekly_pnl": account_state.get("weekly_pnl", 0),
            "account_equity": account_state.get("equity", 0),
            "market_state": market_state,
            "timestamp": datetime.utcnow().isoformat()
        }
        
        # Get recent trades
        context["recent_trades"] = self._get_recent_trades(limit=10)
        
        # Get playbook rules
        context["playbook_rules"] = self._get_playbook_rules(
            symbol=signal.symbol,
            strategy_type=signal.strategy_name
        )
        
        # Get similar past trades
        context["similar_past_trades"] = self._get_similar_trades(signal)
        
        # Get market regime (placeholder - will be implemented in regime_detector)
        context["market_regime"] = self._detect_market_regime(market_state)
        
        # Compress context if needed
        context = self._compress_context(context)
        
        return context
    
    def _get_recent_trades(self, limit: int = 10) -> List[Dict[str, Any]]:
        """
        Get recent trades from database.
        
        Args:
            limit: Number of trades to retrieve
            
        Returns:
            List of recent trades
        """
        if not self.db_manager:
            return []
        
        try:
            from sqlalchemy import text, desc
            
            with self.db_manager.get_session() as session:
                trades = session.query(Trade).order_by(
                    desc(Trade.timestamp)
                ).limit(limit).all()
                
                return [
                    {
                        "symbol": t.symbol,
                        "direction": t.direction,
                        "entry_price": t.entry_price,
                        "exit_price": t.exit_price,
                        "pnl": t.pnl,
                        "strategy_name": t.strategy_name,
                        "timestamp": t.timestamp.isoformat() if t.timestamp else None,
                        "exit_reason": t.exit_reason
                    }
                    for t in trades
                ]
        except Exception as e:
            logger.error(f"Failed to get recent trades: {e}")
            return []
    
    def _get_playbook_rules(
        self,
        symbol: Optional[str] = None,
        strategy_type: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """
        Get relevant playbook rules from RAG store.
        
        Args:
            symbol: Trading symbol
            strategy_type: Strategy type
            
        Returns:
            List of playbook rules
        """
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
        
        # Format for context
        return [
            {
                "text": r["text"],
                "relevance": r["relevance"],
                "source": r["metadata"].get("source_file", "unknown")
            }
            for r in results
        ]
    
    def _get_similar_trades(self, signal: Signal) -> List[Dict[str, Any]]:
        """
        Get similar past trades from RAG store.
        
        Args:
            signal: Trading signal
            
        Returns:
            List of similar trades
        """
        signal_dict = signal.to_dict()
        results = self.rag_store.retrieve_similar_trades(signal_dict)
        
        return [
            {
                "text": r["text"],
                "relevance": r["relevance"],
                "metadata": r["metadata"]
            }
            for r in results
        ]
    
    def _detect_market_regime(self, market_state: Dict[str, Any]) -> str:
        """
        Detect market regime (simplified version).
        Full implementation will be in regime_detector.py.
        
        Args:
            market_state: Market state data
            
        Returns:
            Market regime string
        """
        # Placeholder - simple detection
        # In production, this would use LLM + technical indicators
        vix = market_state.get("vix", 20)
        price_change = market_state.get("price_change_pct", 0)
        
        # Handle None values
        if vix is None:
            vix = 20
        if price_change is None:
            price_change = 0
        
        if vix > 30:
            return "high_volatility"
        elif vix < 15:
            return "low_volatility"
        elif abs(price_change) > 2:
            return "trending"
        else:
            return "range_bound"
    
    def _compress_context(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """
        Compress context to fit token limits.
        Summarizes long lists (e.g., recent trades).
        
        Args:
            context: Full context dictionary
            
        Returns:
            Compressed context
        """
        # Compress recent trades (keep only top 3 most relevant)
        if "recent_trades" in context and len(context["recent_trades"]) > 3:
            # Sort by P&L or recency
            context["recent_trades"] = sorted(
                context["recent_trades"],
                key=lambda x: abs(x.get("pnl", 0) or 0),
                reverse=True
            )[:3]
        
        # Compress playbook rules (keep only most relevant)
        if "playbook_rules" in context and len(context["playbook_rules"]) > 5:
            context["playbook_rules"] = sorted(
                context["playbook_rules"],
                key=lambda x: x.get("relevance", 0),
                reverse=True
            )[:5]
        
        # Compress similar trades
        if "similar_past_trades" in context and len(context["similar_past_trades"]) > 3:
            context["similar_past_trades"] = sorted(
                context["similar_past_trades"],
                key=lambda x: x.get("relevance", 0),
                reverse=True
            )[:3]
        
        return context
    
    def summarize_context(self, context: Dict[str, Any]) -> str:
        """
        Create a human-readable summary of context.
        
        Args:
            context: Context dictionary
            
        Returns:
            Summary string
        """
        signal = context.get("signal", {})
        account = context.get("account_state", {})
        
        summary_parts = [
            f"Signal: {signal.get('symbol')} {signal.get('direction')} @ {signal.get('entry_price')}",
            f"Account Equity: ${account.get('equity', 0):,.2f}",
            f"Daily P&L: ${context.get('daily_pnl', 0):,.2f}",
            f"Open Positions: {len(context.get('current_positions', {}))}",
            f"Recent Trades: {len(context.get('recent_trades', []))}",
            f"Playbook Rules: {len(context.get('playbook_rules', []))}",
            f"Market Regime: {context.get('market_regime', 'unknown')}"
        ]
        
        return "\n".join(summary_parts)

