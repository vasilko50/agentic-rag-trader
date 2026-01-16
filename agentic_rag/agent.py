"""
LLM-based trading agent for intelligent decision support.
"""

import asyncio
import json
import os
import time
from typing import Dict, Any, Optional, List
from datetime import datetime, timedelta
from dataclasses import asdict
from loguru import logger

try:
    from openai import OpenAI, AsyncOpenAI
    OPENAI_AVAILABLE = True
except ImportError:
    OPENAI_AVAILABLE = False
    logger.warning("OpenAI not available - agent will use fallback")

from agentic_rag.agent_decision import AgentDecision
from agentic_rag.context_builder import ContextBuilder
from agentic_rag.fallback_rule_engine import FallbackRuleEngine
from strategy.signal import Signal


class TradingAgent:
    """
    LLM-based trading agent.
    Analyzes trading signals and makes approve/reject/downgrade decisions.
    """
    
    def __init__(
        self,
        context_builder: ContextBuilder,
        llm_provider: str = "openai",
        model: str = "gpt-4-turbo-preview",
        temperature: float = 0.1,
        max_tokens: int = 1000,
        timeout_seconds: int = 10,
        api_key: Optional[str] = None,
        api_base_url: Optional[str] = None,
        cache_ttl_seconds: int = 300,
        max_calls_per_minute: int = 20
    ):
        """
        Initialize trading agent.
        
        Args:
            context_builder: ContextBuilder instance
            llm_provider: LLM provider ("openai" or "anthropic")
            model: Model name
            temperature: LLM temperature
            max_tokens: Max tokens for response
            timeout_seconds: Request timeout
            api_key: API key (or use env var OPENAI_API_KEY)
            api_base_url: Custom API base URL for OpenAI-compatible APIs (e.g., RouteLLM)
                         Can also use OPENAI_API_BASE_URL env var
            cache_ttl_seconds: Cache TTL for similar signals
            max_calls_per_minute: Rate limit
        """
        self.context_builder = context_builder
        self.llm_provider = llm_provider
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout_seconds = timeout_seconds
        self.cache_ttl_seconds = cache_ttl_seconds
        self.max_calls_per_minute = max_calls_per_minute
        
        # Initialize LLM client
        # Try to get API key from parameter, env var, or None
        self.api_key = api_key or os.getenv("OPENAI_API_KEY")
        # Get API base URL from parameter or env var (for OpenAI-compatible APIs like RouteLLM)
        self.api_base_url = api_base_url or os.getenv("OPENAI_API_BASE_URL")
        
        if llm_provider == "openai":
            if OPENAI_AVAILABLE and self.api_key:
                try:
                    # If base_url is provided, use it (for OpenAI-compatible APIs)
                    client_kwargs = {"api_key": self.api_key}
                    if self.api_base_url:
                        client_kwargs["base_url"] = self.api_base_url
                        logger.info(f"Using custom API endpoint: {self.api_base_url}")
                    self.client = AsyncOpenAI(**client_kwargs)
                    logger.info("OpenAI-compatible client initialized successfully")
                except Exception as e:
                    logger.warning(f"Failed to initialize OpenAI client: {e} - will use fallback")
                    self.client = None
            else:
                self.client = None
                if not OPENAI_AVAILABLE:
                    logger.warning("OpenAI library not available - will use fallback")
                elif not self.api_key:
                    logger.warning("OpenAI API key not provided (set OPENAI_API_KEY env var) - will use fallback")
        else:
            self.client = None
            logger.warning(f"LLM provider {llm_provider} not yet implemented")
        
        # Fallback engine
        self.fallback_engine = FallbackRuleEngine()
        
        # Response cache
        self.response_cache: Dict[str, Dict[str, Any]] = {}
        
        # Rate limiting
        self.call_times: List[datetime] = []
        
        # Cost tracking
        self.total_tokens_used = 0
        self.total_calls = 0
    
    def _get_cache_key(self, signal: Signal) -> str:
        """
        Generate cache key for signal.
        
        Args:
            signal: Trading signal
            
        Returns:
            Cache key string
        """
        # Cache based on symbol, direction, and similar price action
        price_bucket = int(signal.entry_price / 5) * 5  # Round to nearest 5
        return f"{signal.symbol}_{signal.direction}_{price_bucket}"
    
    def _check_cache(self, signal: Signal) -> Optional[AgentDecision]:
        """
        Check if we have a cached response for similar signal.
        
        Args:
            signal: Trading signal
            
        Returns:
            Cached decision or None
        """
        cache_key = self._get_cache_key(signal)
        
        if cache_key in self.response_cache:
            cached = self.response_cache[cache_key]
            cached_time = datetime.fromisoformat(cached["timestamp"])
            
            if (datetime.utcnow() - cached_time).total_seconds() < self.cache_ttl_seconds:
                logger.debug(f"Using cached response for {cache_key}")
                return AgentDecision.from_dict(cached["decision"])
            else:
                # Expired
                del self.response_cache[cache_key]
        
        return None
    
    def _save_to_cache(self, signal: Signal, decision: AgentDecision):
        """
        Save decision to cache.
        
        Args:
            signal: Trading signal
            decision: Agent decision
        """
        cache_key = self._get_cache_key(signal)
        self.response_cache[cache_key] = {
            "decision": decision.to_dict(),
            "timestamp": datetime.utcnow().isoformat()
        }
    
    def _check_rate_limit(self) -> bool:
        """
        Check if we're within rate limit.
        
        Returns:
            True if within limit, False otherwise
        """
        now = datetime.utcnow()
        
        # Remove old call times (older than 1 minute)
        self.call_times = [
            t for t in self.call_times
            if (now - t).total_seconds() < 60
        ]
        
        if len(self.call_times) >= self.max_calls_per_minute:
            logger.warning(f"Rate limit reached: {len(self.call_times)} calls in last minute")
            return False
        
        return True
    
    def _record_call(self):
        """Record an LLM call for rate limiting."""
        self.call_times.append(datetime.utcnow())
        self.total_calls += 1
    
    async def decide(
        self,
        signal: Signal,
        context: Optional[Dict[str, Any]] = None,
        market_state: Optional[Dict[str, Any]] = None
    ) -> AgentDecision:
        """
        Make decision on trading signal.
        
        Args:
            signal: Trading signal
            context: Optional pre-built context (will build if not provided)
            market_state: Optional market state
            
        Returns:
            AgentDecision
        """
        start_time = time.time()
        
        # Check cache first
        cached_decision = self._check_cache(signal)
        if cached_decision:
            return cached_decision
        
        # Build context if not provided
        if context is None:
            if market_state is None:
                market_state = {}
            context = self.context_builder.build_context(signal, market_state, {})
        
        # Check rate limit
        if not self._check_rate_limit():
            logger.warning("Rate limit exceeded, using fallback")
            return self.fallback_engine.decide(signal, context, market_state)
        
        # Try LLM decision
        if self.client and OPENAI_AVAILABLE:
            try:
                decision = await asyncio.wait_for(
                    self._llm_decide(signal, context),
                    timeout=self.timeout_seconds
                )
                
                # Record call
                self._record_call()
                
                # Save to cache
                self._save_to_cache(signal, decision)
                
                # Record latency
                latency_ms = int((time.time() - start_time) * 1000)
                decision.latency_ms = latency_ms
                
                return decision
                
            except asyncio.TimeoutError:
                logger.warning(f"LLM timeout after {self.timeout_seconds}s, using fallback")
                return self.fallback_engine.decide(signal, context, market_state)
            
            except Exception as e:
                logger.error(f"LLM error: {e}, using fallback")
                return self.fallback_engine.decide(signal, context, market_state)
        else:
            # No LLM available, use fallback
            logger.info("LLM not available, using fallback rule engine")
            return self.fallback_engine.decide(signal, context, market_state)
    
    async def _llm_decide(
        self,
        signal: Signal,
        context: Dict[str, Any]
    ) -> AgentDecision:
        """
        Get decision from LLM.
        
        Args:
            signal: Trading signal
            context: Context dictionary
            
        Returns:
            AgentDecision
        """
        if not self.client:
            raise RuntimeError("LLM client not available")
        
        # Build system prompt
        system_prompt = self._get_system_prompt()
        
        # Build user message
        user_message = self._build_user_message(signal, context)
        
        # Call LLM
        response = await self.client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_message}
            ],
            temperature=self.temperature,
            max_tokens=self.max_tokens,
            response_format={"type": "json_object"}  # Force JSON output
        )
        
        # Parse response
        content = response.choices[0].message.content
        tokens_used = response.usage.total_tokens if response.usage else None
        
        # Track tokens
        if tokens_used:
            self.total_tokens_used += tokens_used
        
        # Parse JSON
        try:
            decision_data = json.loads(content)
            decision = self._parse_llm_response(decision_data, tokens_used)
            return decision
        except json.JSONDecodeError as e:
            logger.error(f"Failed to parse LLM JSON response: {e}")
            logger.error(f"Response: {content}")
            # Fallback to REJECT on parse error
            return AgentDecision(
                status="REJECT",
                size_multiplier=0.0,
                reasoning=f"Failed to parse LLM response: {e}",
                confidence=0.5,
                warnings=["LLM response parsing failed"],
                llm_model=self.model,
                tokens_used=tokens_used
            )
    
    def _get_system_prompt(self) -> str:
        """Get system prompt for LLM."""
        return """You are a risk-aware trading advisor for an automated trading system.

Your role is to analyze proposed trades and make approve/reject/downgrade decisions based on:
1. Trading playbook rules
2. Current market conditions
3. Account state and risk limits
4. Recent trading performance
5. Similar past trades

You must be conservative - when in doubt, REJECT or DOWNGRADE.

Output your decision as JSON with this exact structure:
{
    "status": "APPROVE" | "REJECT" | "DOWNGRADE",
    "size_multiplier": 0.0-1.0 (only for DOWNGRADE, 1.0 for APPROVE, 0.0 for REJECT),
    "reasoning": "Detailed explanation of your decision",
    "confidence": 0.0-1.0,
    "warnings": ["warning1", "warning2"]
}

Key principles:
- Never approve trades that violate playbook rules
- Reject if risk-reward ratio < 2:1
- Reject if daily loss limit approaching
- Downgrade (reduce size) if market conditions are uncertain
- Consider correlation with existing positions
- Be extra cautious in high volatility (VIX > 30)"""
    
    def _build_user_message(self, signal: Signal, context: Dict[str, Any]) -> str:
        """Build user message for LLM."""
        message_parts = [
            "# Proposed Trade",
            f"Symbol: {signal.symbol}",
            f"Direction: {signal.direction}",
            f"Entry Price: ${signal.entry_price:.2f}",
            f"Stop Loss: ${signal.stop_loss:.2f}",
            f"Take Profit: ${signal.take_profit:.2f}",
            f"Size: {signal.size} shares",
            f"Risk-Reward Ratio: {signal.risk_reward_ratio:.2f}",
            f"Max Loss: ${signal.max_loss_dollars:.2f}",
            f"Strategy: {signal.strategy_name}",
            f"Confidence: {signal.confidence:.2f}",
            f"Reason: {signal.reason}",
            "",
            "# Account State",
            f"Equity: ${context.get('account_equity', 0):,.2f}",
            f"Daily P&L: ${context.get('daily_pnl', 0):,.2f}",
            f"Open Positions: {len(context.get('current_positions', {}))}",
            "",
            "# Market Regime",
            f"Regime: {context.get('market_regime', 'unknown')}",
        ]
        
        # Add playbook rules
        playbook_rules = context.get("playbook_rules", [])
        if playbook_rules:
            message_parts.append("")
            message_parts.append("# Relevant Playbook Rules")
            for i, rule in enumerate(playbook_rules[:3], 1):  # Top 3
                message_parts.append(f"{i}. {rule['text'][:200]}...")
        
        # Add recent trades
        recent_trades = context.get("recent_trades", [])
        if recent_trades:
            message_parts.append("")
            message_parts.append("# Recent Trades")
            for trade in recent_trades[:3]:  # Top 3
                pnl = trade.get("pnl", 0)
                pnl_str = f"${pnl:+,.2f}" if pnl else "$0.00"
                message_parts.append(
                    f"- {trade.get('symbol')} {trade.get('direction')} "
                    f"@ ${trade.get('entry_price', 0):.2f}: {pnl_str}"
                )
        
        return "\n".join(message_parts)
    
    def _parse_llm_response(self, data: Dict[str, Any], tokens_used: Optional[int]) -> AgentDecision:
        """
        Parse LLM JSON response into AgentDecision.
        
        Args:
            data: Parsed JSON response
            tokens_used: Number of tokens used
            
        Returns:
            AgentDecision
        """
        status = data.get("status", "REJECT").upper()
        if status not in ["APPROVE", "REJECT", "DOWNGRADE"]:
            logger.warning(f"Invalid status '{status}', defaulting to REJECT")
            status = "REJECT"
        
        size_multiplier = float(data.get("size_multiplier", 0.0))
        reasoning = data.get("reasoning", "No reasoning provided")
        confidence = float(data.get("confidence", 0.5))
        warnings = data.get("warnings", [])
        
        if not isinstance(warnings, list):
            warnings = []
        
        return AgentDecision(
            status=status,
            size_multiplier=size_multiplier,
            reasoning=reasoning,
            confidence=confidence,
            warnings=warnings,
            llm_model=self.model,
            tokens_used=tokens_used
        )
    
    def get_cost_stats(self) -> Dict[str, Any]:
        """
        Get cost statistics.
        
        Returns:
            Dictionary with cost stats
        """
        return {
            "total_calls": self.total_calls,
            "total_tokens": self.total_tokens_used,
            "cached_calls": len(self.response_cache),
            "avg_tokens_per_call": (
                self.total_tokens_used / self.total_calls
                if self.total_calls > 0 else 0
            )
        }
    
    def clear_cache(self):
        """Clear response cache."""
        self.response_cache.clear()
        logger.info("Agent response cache cleared")

