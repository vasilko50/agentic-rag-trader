"""Fallback rule engine — used when the LLM reviewer is unavailable, times
out, or returns a response that fails strict validation.

Built entirely from ``AgentVerdict(...)`` construction (never from
untrusted JSON), so it can't produce an invalid verdict.
"""

from __future__ import annotations

from typing import Any, Mapping, Optional

from core.enums import AgentStatus
from core.types import AgentVerdict, TradeIntent


class FallbackRuleEngine:
    """
    Simple rule-based decision engine, hard-coded from playbook principles.
    """

    def __init__(self, vix_threshold: float = 30.0):
        self.vix_threshold = vix_threshold

    def decide(
        self,
        intent: TradeIntent,
        context: Mapping[str, Any],
        market_state: Optional[Mapping[str, Any]] = None,
    ) -> AgentVerdict:
        warnings: list[str] = []
        reject_reasons: list[str] = []

        vix = (market_state or {}).get("vix", 20)
        if vix is None:
            vix = 20
        if vix > self.vix_threshold:
            reject_reasons.append(f"VIX too high: {vix:.1f} > {self.vix_threshold}")

        if intent.risk_reward_ratio < 2.0:
            reject_reasons.append(
                f"Risk-reward ratio too low: {intent.risk_reward_ratio:.2f} < 2.0"
            )

        daily_pnl = context.get("daily_pnl", 0) or 0
        account_equity = context.get("account_equity", 100000) or 100000

        daily_loss_pct = (
            abs(daily_pnl) / account_equity * 100
            if daily_pnl < 0 and account_equity > 0
            else 0
        )

        if daily_loss_pct > 1.5:  # 75% of the 2% hard limit
            warnings.append(f"Daily loss approaching limit: {daily_loss_pct:.2f}%")
            if daily_loss_pct >= 2.0:
                reject_reasons.append(f"Daily loss limit reached: {daily_loss_pct:.2f}%")

        positions = context.get("current_positions", {})
        position_count = len([p for p in positions.values() if p.get("qty", 0) != 0])
        if position_count >= 5:
            reject_reasons.append(f"Too many open positions: {position_count} >= 5")

        existing = positions.get(intent.instrument_id)
        if existing and existing.get("qty", 0) != 0:
            reject_reasons.append(f"Already have position in {intent.instrument_id}")

        market_regime = context.get("market_regime", "unknown")
        if market_regime == "range_bound_high_vol":
            warnings.append("High volatility market - consider reducing size")

        if reject_reasons:
            return AgentVerdict(
                status=AgentStatus.REJECT,
                size_multiplier=0.0,
                reasoning="Fallback rule engine rejection: " + "; ".join(reject_reasons),
                confidence=0.8,
                warnings=warnings,
                model_name="fallback_rule_engine",
            )

        if warnings:
            return AgentVerdict(
                status=AgentStatus.DOWNGRADE,
                size_multiplier=0.5,
                reasoning="Fallback rule engine approval with warnings: " + "; ".join(warnings),
                confidence=0.7,
                warnings=warnings,
                model_name="fallback_rule_engine",
            )

        return AgentVerdict(
            status=AgentStatus.APPROVE,
            size_multiplier=1.0,
            reasoning="Fallback rule engine approval: All checks passed",
            confidence=0.75,
            warnings=warnings,
            model_name="fallback_rule_engine",
        )
