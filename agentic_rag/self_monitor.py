"""
Self Monitor - Agent monitors its own performance.
"""

from typing import Dict, Any, List, Optional
from datetime import datetime, timedelta
from dataclasses import dataclass, field
from loguru import logger

from agentic_rag.agent_decision import AgentDecision
from strategy.signal import Signal
from database.db_manager import DatabaseManager
from database.schema import Trade, AgentDecision as AgentDecisionDB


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
    
    def __init__(self, db_manager: Optional[DatabaseManager] = None):
        """
        Initialize self monitor.
        
        Args:
            db_manager: DatabaseManager instance
        """
        self.db_manager = db_manager
        self.decisions: List[Dict[str, Any]] = []  # In-memory cache
    
    def record_decision(
        self,
        signal: Signal,
        decision: AgentDecision,
        trade_id: Optional[int] = None
    ):
        """
        Record an agent decision.
        
        Args:
            signal: Trading signal
            decision: Agent decision
            trade_id: Trade ID if executed
        """
        record = {
            "timestamp": datetime.utcnow(),
            "signal": signal.to_dict(),
            "decision": decision.to_dict(),
            "trade_id": trade_id
        }
        
        self.decisions.append(record)
        
        # Also save to database if available
        if self.db_manager:
            try:
                from agentic_rag.data_recorder import DataRecorder
                # This would be called from data_recorder, but we can log it here
                pass
            except Exception as e:
                logger.error(f"Failed to save decision to DB: {e}")
    
    def update_trade_outcome(
        self,
        trade_id: int,
        pnl: float
    ):
        """
        Update trade outcome for performance tracking.
        
        Args:
            trade_id: Trade ID
            pnl: Trade P&L
        """
        # Find decision for this trade
        for decision_record in self.decisions:
            if decision_record.get("trade_id") == trade_id:
                decision_record["outcome_pnl"] = pnl
                decision_record["outcome_recorded"] = True
                break
    
    def calculate_metrics(
        self,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None
    ) -> AgentPerformanceMetrics:
        """
        Calculate performance metrics for a period.
        
        Args:
            start_date: Start date (defaults to last 24 hours)
            end_date: End date (defaults to now)
            
        Returns:
            AgentPerformanceMetrics
        """
        if end_date is None:
            end_date = datetime.utcnow()
        
        if start_date is None:
            start_date = end_date - timedelta(days=1)
        
        # Filter decisions in period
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
        
        # Count decisions by status
        for decision_record in period_decisions:
            decision = decision_record["decision"]
            status = decision.get("status", "REJECT")
            
            if status == "APPROVE":
                metrics.approved_trades += 1
            elif status == "REJECT":
                metrics.rejected_trades += 1
            elif status == "DOWNGRADE":
                metrics.downgraded_trades += 1
        
        # Calculate rates
        if metrics.total_decisions > 0:
            metrics.approval_rate = metrics.approved_trades / metrics.total_decisions
            metrics.rejection_rate = metrics.rejected_trades / metrics.total_decisions
            metrics.downgrade_rate = metrics.downgraded_trades / metrics.total_decisions
        
        # Calculate P&L from database if available
        if self.db_manager:
            metrics = self._calculate_pnl_from_db(metrics, start_date, end_date)
        
        # Calculate agent value-add
        metrics.agent_value_add = metrics.approved_pnl - metrics.rejected_hypothetical_pnl
        
        return metrics
    
    def _calculate_pnl_from_db(
        self,
        metrics: AgentPerformanceMetrics,
        start_date: datetime,
        end_date: datetime
    ) -> AgentPerformanceMetrics:
        """
        Calculate P&L metrics from database.
        
        Args:
            metrics: Metrics object to update
            start_date: Start date
            end_date: End date
            
        Returns:
            Updated metrics
        """
        if not self.db_manager:
            return metrics
        
        try:
            from sqlalchemy import and_
            
            with self.db_manager.get_session() as session:
                # Get approved trades
                approved_trades = session.query(Trade).join(
                    AgentDecisionDB, Trade.id == AgentDecisionDB.signal_id
                ).filter(
                    and_(
                        AgentDecisionDB.status == "APPROVE",
                        Trade.timestamp >= start_date,
                        Trade.timestamp <= end_date
                    )
                ).all()
                
                if approved_trades:
                    metrics.approved_pnl = sum(t.pnl or 0 for t in approved_trades)
                    metrics.avg_approved_pnl = metrics.approved_pnl / len(approved_trades)
                
                # Get rejected signals (would need hypothetical P&L calculation)
                # This is simplified - in production, would calculate what rejected trades would have made
                
        except Exception as e:
            logger.error(f"Failed to calculate P&L from DB: {e}")
        
        return metrics
    
    def generate_daily_report(self) -> str:
        """
        Generate daily performance report.
        
        Returns:
            Markdown report string
        """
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
            report_lines.append("- ✅ Agent is adding value (approved trades performing better)")
        else:
            report_lines.append("- ⚠️ Agent may be rejecting profitable trades")
        
        return "\n".join(report_lines)
    
    def should_flag_for_review(self) -> bool:
        """
        Check if agent performance warrants human review.
        
        Returns:
            True if should flag for review
        """
        metrics = self.calculate_metrics()
        
        # Flag if:
        # 1. Very low approval rate (<10%) - might be too conservative
        # 2. Very high approval rate (>90%) - might be too permissive
        # 3. Negative value-add (rejected trades would have been better)
        # 4. Less than 10 decisions (not enough data)
        
        if metrics.total_decisions < 10:
            return False  # Not enough data
        
        if metrics.approval_rate < 0.1 or metrics.approval_rate > 0.9:
            return True
        
        if metrics.agent_value_add < -1000:  # Rejected trades would have made $1000+ more
            return True
        
        return False

