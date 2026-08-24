"""Self Monitor - the agent monitors its own performance.

Rewritten against the original ``self_monitor.py``, which computed
approved-trade P&L via a SQL join (``Trade.id == AgentDecision.signal_id``)
that could never match — ``signal_id`` was a string like
``"SYMBOL_2024-01-01T00:00:00"``, not a trade's primary key, so
``approved_pnl`` was always zero. That table pairing no longer exists
anyway now that order/position data lives in Nautilus's own Cache
(migration plan §4.4), so this version computes everything from the
in-memory decision records it already tracks, once
``update_trade_outcome()`` attaches a realized P&L to a decision.
"""

from typing import Dict, Any, List, Optional
from datetime import datetime, timedelta
from dataclasses import dataclass, field

from core.types import AgentVerdict, TradeIntent


@dataclass
class AgentPerformanceMetrics:
    """Agent performance metrics."""
    total_decisions: int = 0
    approved_trades: int = 0
    rejected_trades: int = 0
    downgraded_trades: int = 0

    approved_pnl: float = 0.0
    rejected_hypothetical_pnl: float = 0.0  # What rejected trades would have made

    approval_rate: float = 0.0
    rejection_rate: float = 0.0
    downgrade_rate: float = 0.0

    avg_approved_pnl: float = 0.0
    avg_rejected_hypothetical_pnl: float = 0.0

    agent_value_add: float = 0.0  # Difference between approved and rejected P&L

    period_start: datetime = field(default_factory=datetime.utcnow)
    period_end: Optional[datetime] = None


class AgentSelfMonitor:
    """
    Monitors agent performance.
    Tracks approval/rejection rates and compares outcomes.
    """

    def __init__(self):
        self.decisions: List[Dict[str, Any]] = []

    def record_decision(
        self,
        intent: TradeIntent,
        verdict: AgentVerdict,
        trade_id: Optional[str] = None,
    ) -> None:
        """Record an agent decision. ``trade_id`` is any caller-defined
        key (e.g. a Nautilus ``PositionId`` string) used later to attach
        an outcome via ``update_trade_outcome()``."""
        self.decisions.append({
            "timestamp": datetime.utcnow(),
            "intent": intent.model_dump(mode="json"),
            "verdict": verdict.model_dump(mode="json"),
            "trade_id": trade_id,
            "outcome_pnl": None,
            "outcome_recorded": False,
        })

    def update_trade_outcome(self, trade_id: str, pnl: float) -> None:
        """Attach a realized P&L to a previously recorded decision."""
        for record in self.decisions:
            if record.get("trade_id") == trade_id:
                record["outcome_pnl"] = pnl
                record["outcome_recorded"] = True
                break

    def calculate_metrics(
        self,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None
    ) -> AgentPerformanceMetrics:
        if end_date is None:
            end_date = datetime.utcnow()

        if start_date is None:
            start_date = end_date - timedelta(days=1)

        period_decisions = [
            d for d in self.decisions
            if start_date <= d["timestamp"] <= end_date
        ]

        metrics = AgentPerformanceMetrics(
            total_decisions=len(period_decisions),
            period_start=start_date,
            period_end=end_date
        )

        if len(period_decisions) == 0:
            return metrics

        approved_pnls: List[float] = []
        rejected_hypothetical_pnls: List[float] = []

        for record in period_decisions:
            status = record["verdict"].get("status", "REJECT")

            if status == "APPROVE":
                metrics.approved_trades += 1
                if record["outcome_recorded"] and record["outcome_pnl"] is not None:
                    approved_pnls.append(record["outcome_pnl"])
            elif status == "REJECT":
                metrics.rejected_trades += 1
                if record["outcome_recorded"] and record["outcome_pnl"] is not None:
                    rejected_hypothetical_pnls.append(record["outcome_pnl"])
            elif status == "DOWNGRADE":
                metrics.downgraded_trades += 1
                if record["outcome_recorded"] and record["outcome_pnl"] is not None:
                    approved_pnls.append(record["outcome_pnl"])

        if metrics.total_decisions > 0:
            metrics.approval_rate = metrics.approved_trades / metrics.total_decisions
            metrics.rejection_rate = metrics.rejected_trades / metrics.total_decisions
            metrics.downgrade_rate = metrics.downgraded_trades / metrics.total_decisions

        if approved_pnls:
            metrics.approved_pnl = sum(approved_pnls)
            metrics.avg_approved_pnl = metrics.approved_pnl / len(approved_pnls)

        if rejected_hypothetical_pnls:
            metrics.rejected_hypothetical_pnl = sum(rejected_hypothetical_pnls)
            metrics.avg_rejected_hypothetical_pnl = (
                metrics.rejected_hypothetical_pnl / len(rejected_hypothetical_pnls)
            )

        metrics.agent_value_add = metrics.approved_pnl - metrics.rejected_hypothetical_pnl

        return metrics

    def generate_daily_report(self) -> str:
        today_start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
        metrics = self.calculate_metrics(start_date=today_start)

        report_lines = [
            "# Agent Performance Report",
            f"**Date**: {datetime.utcnow().strftime('%Y-%m-%d')}",
            "",
            "## Decision Statistics",
            f"- Total Decisions: {metrics.total_decisions}",
            f"- Approved: {metrics.approved_trades} ({metrics.approval_rate*100:.1f}%)",
            f"- Rejected: {metrics.rejected_trades} ({metrics.rejection_rate*100:.1f}%)",
            f"- Downgraded: {metrics.downgraded_trades} ({metrics.downgrade_rate*100:.1f}%)",
            "",
            "## Performance",
            f"- Approved Trades P&L: ${metrics.approved_pnl:,.2f}",
            f"- Average Approved P&L: ${metrics.avg_approved_pnl:,.2f}",
            f"- Rejected Hypothetical P&L: ${metrics.rejected_hypothetical_pnl:,.2f}",
            "",
            "## Agent Value-Add",
            f"- **Value-Add**: ${metrics.agent_value_add:,.2f}",
        ]

        if metrics.agent_value_add > 0:
            report_lines.append("- Agent is adding value (approved trades performing better)")
        else:
            report_lines.append("- Warning: agent may be rejecting profitable trades")

        return "\n".join(report_lines)

    def should_flag_for_review(self) -> bool:
        metrics = self.calculate_metrics()

        if metrics.total_decisions < 10:
            return False

        if metrics.approval_rate < 0.1 or metrics.approval_rate > 0.9:
            return True

        if metrics.agent_value_add < -1000:
            return True

        return False
