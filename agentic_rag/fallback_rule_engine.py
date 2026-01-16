"""
Fallback Rule Engine - Simple rule-based filter when LLM is unavailable.
"""

from typing import Dict, Any, Optional
from datetime import datetime
from loguru import logger

from agentic_rag.agent_decision import AgentDecision
from strategy.signal import Signal


class FallbackRuleEngine:
    """
    Simple rule-based decision engine as fallback when LLM fails.
    Uses hard-coded rules based on playbook principles.
    """
    
    def __init__(self, vix_threshold: float = 30.0):
        """
        Initialize fallback rule engine.
        
        Args:
            vix_threshold: VIX threshold for rejection (default 30)
        """
        self.vix_threshold = vix_threshold
    
    def decide(
        self,
        signal: Signal,
        context: Dict[str, Any],
        market_state: Optional[Dict[str, Any]] = None
    ) -> AgentDecision:
        """
        Make decision based on simple rules.
        
        Args:
            signal: Trading signal
            context: Context dictionary
            market_state: Market state (optional)
            
        Returns:
            AgentDecision
        """
        warnings = []
        reject_reasons = []
        
        # Check VIX
        vix = market_state.get("vix", 20) if market_state else 20
        if vix > self.vix_threshold:
            reject_reasons.append(f"VIX too high: {vix:.1f} > {self.vix_threshold}")
        
        # Check risk-reward ratio
        if signal.risk_reward_ratio < 2.0:
            reject_reasons.append(f"Risk-reward ratio too low: {signal.risk_reward_ratio:.2f} < 2.0")
        
        # Check daily P&L
        daily_pnl = context.get("daily_pnl", 0)
        account_equity = context.get("account_equity", 100000)
        
        # Handle None values
        if daily_pnl is None:
            daily_pnl = 0
        if account_equity is None or account_equity <= 0:
            account_equity = 100000
        
        daily_loss_pct = abs(daily_pnl) / account_equity * 100 if daily_pnl < 0 and account_equity > 0 else 0
        
        if daily_loss_pct > 1.5:  # 75% of 2% limit
            warnings.append(f"Daily loss approaching limit: {daily_loss_pct:.2f}%")
            if daily_loss_pct >= 2.0:
                reject_reasons.append(f"Daily loss limit reached: {daily_loss_pct:.2f}%")
        
        # Check position count
        positions = context.get("current_positions", {})
        position_count = len([p for p in positions.values() if p.get("size", 0) != 0])
        if position_count >= 5:
            reject_reasons.append(f"Too many open positions: {position_count} >= 5")
        
        # Check if already have position in this symbol
        if signal.symbol in positions and positions[signal.symbol].get("size", 0) != 0:
            reject_reasons.append(f"Already have position in {signal.symbol}")
        
        # Check market regime
        market_regime = context.get("market_regime", "unknown")
        if market_regime == "high_volatility":
            warnings.append("High volatility market - consider reducing size")
        
        # Make decision
        if reject_reasons:
            reasoning = "Fallback rule engine rejection: " + "; ".join(reject_reasons)
            return AgentDecision(
                status="REJECT",
                size_multiplier=0.0,
                reasoning=reasoning,
                confidence=0.8,  # High confidence in rejection
                warnings=warnings,
                llm_model="fallback_rule_engine"
            )
        
        # Approve with potential downgrade
        if warnings:
            reasoning = "Fallback rule engine approval with warnings: " + "; ".join(warnings)
            return AgentDecision(
                status="DOWNGRADE",
                size_multiplier=0.5,  # Reduce size by 50%
                reasoning=reasoning,
                confidence=0.7,
                warnings=warnings,
                llm_model="fallback_rule_engine"
            )
        
        reasoning = "Fallback rule engine approval: All checks passed"
        return AgentDecision(
            status="APPROVE",
            size_multiplier=1.0,
            reasoning=reasoning,
            confidence=0.75,  # Moderate confidence
            warnings=warnings,
            llm_model="fallback_rule_engine"
        )

