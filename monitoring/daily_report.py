"""
Daily report generation for trading system.
"""

from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, Any, Optional
import sys

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from database.db_manager import DatabaseManager
from database.schema import Trade, AgentDecision, AccountSnapshot
from agentic_rag.self_monitor import AgentSelfMonitor
from orchestrator.config import Config
from loguru import logger


class DailyReportGenerator:
    """Generate daily trading reports."""
    
    def __init__(self, db_manager: DatabaseManager, config: Optional[Config] = None):
        """
        Initialize report generator.
        
        Args:
            db_manager: DatabaseManager instance
            config: Configuration object
        """
        self.db_manager = db_manager
        self.config = config
        self.self_monitor = AgentSelfMonitor(db_manager)
    
    def generate_report(self, date: Optional[datetime] = None) -> str:
        """
        Generate daily report for a specific date.
        
        Args:
            date: Date to generate report for (defaults to today)
            
        Returns:
            Markdown report string
        """
        if date is None:
            date = datetime.utcnow()
        
        start_date = date.replace(hour=0, minute=0, second=0, microsecond=0)
        end_date = start_date + timedelta(days=1)
        
        # Load data
        trades = self._load_trades(start_date, end_date)
        snapshots = self._load_snapshots(start_date, end_date)
        decisions = self._load_decisions(start_date, end_date)
        
        # Calculate metrics
        metrics = self._calculate_metrics(trades, snapshots, decisions)
        
        # Generate report
        report = self._format_report(date, metrics, trades, decisions)
        
        return report
    
    def _load_trades(self, start_date: datetime, end_date: datetime) -> list:
        """Load trades for date range."""
        try:
            from sqlalchemy import and_
            
            with self.db_manager.get_session() as session:
                trades = session.query(Trade).filter(
                    and_(
                        Trade.timestamp >= start_date,
                        Trade.timestamp < end_date
                    )
                ).order_by(Trade.timestamp).all()
                
                return trades
        except Exception as e:
            logger.error(f"Error loading trades: {e}")
            return []
    
    def _load_snapshots(self, start_date: datetime, end_date: datetime) -> list:
        """Load account snapshots for date range."""
        try:
            from sqlalchemy import and_
            
            with self.db_manager.get_session() as session:
                snapshots = session.query(AccountSnapshot).filter(
                    and_(
                        AccountSnapshot.timestamp >= start_date,
                        AccountSnapshot.timestamp < end_date
                    )
                ).order_by(AccountSnapshot.timestamp).all()
                
                return snapshots
        except Exception as e:
            logger.error(f"Error loading snapshots: {e}")
            return []
    
    def _load_decisions(self, start_date: datetime, end_date: datetime) -> list:
        """Load agent decisions for date range."""
        try:
            from sqlalchemy import and_
            
            with self.db_manager.get_session() as session:
                decisions = session.query(AgentDecision).filter(
                    and_(
                        AgentDecision.timestamp >= start_date,
                        AgentDecision.timestamp < end_date
                    )
                ).order_by(AgentDecision.timestamp).all()
                
                return decisions
        except Exception as e:
            logger.error(f"Error loading decisions: {e}")
            return []
    
    def _calculate_metrics(
        self,
        trades: list,
        snapshots: list,
        decisions: list
    ) -> Dict[str, Any]:
        """Calculate performance metrics."""
        metrics = {
            "total_trades": len(trades),
            "winning_trades": 0,
            "losing_trades": 0,
            "total_pnl": 0.0,
            "avg_pnl": 0.0,
            "max_win": 0.0,
            "max_loss": 0.0,
            "win_rate": 0.0,
            "total_decisions": len(decisions),
            "approved": 0,
            "rejected": 0,
            "downgraded": 0,
            "approval_rate": 0.0,
            "start_equity": 0.0,
            "end_equity": 0.0,
            "equity_change": 0.0,
            "equity_change_pct": 0.0
        }
        
        # Trade metrics
        if trades:
            pnl_values = [t.pnl or 0 for t in trades]
            metrics["total_pnl"] = sum(pnl_values)
            metrics["avg_pnl"] = metrics["total_pnl"] / len(trades)
            metrics["max_win"] = max(pnl_values) if pnl_values else 0
            metrics["max_loss"] = min(pnl_values) if pnl_values else 0
            metrics["winning_trades"] = len([p for p in pnl_values if p > 0])
            metrics["losing_trades"] = len([p for p in pnl_values if p < 0])
            metrics["win_rate"] = (metrics["winning_trades"] / len(trades) * 100) if trades else 0
        
        # Agent decision metrics
        if decisions:
            metrics["approved"] = len([d for d in decisions if d.status == "APPROVE"])
            metrics["rejected"] = len([d for d in decisions if d.status == "REJECT"])
            metrics["downgraded"] = len([d for d in decisions if d.status == "DOWNGRADE"])
            metrics["approval_rate"] = (metrics["approved"] / len(decisions) * 100) if decisions else 0
        
        # Equity metrics
        if snapshots:
            metrics["start_equity"] = snapshots[0].equity if snapshots else 0
            metrics["end_equity"] = snapshots[-1].equity if snapshots else 0
            if metrics["start_equity"] > 0:
                metrics["equity_change"] = metrics["end_equity"] - metrics["start_equity"]
                metrics["equity_change_pct"] = (metrics["equity_change"] / metrics["start_equity"]) * 100
        
        return metrics
    
    def _format_report(
        self,
        date: datetime,
        metrics: Dict[str, Any],
        trades: list,
        decisions: list
    ) -> str:
        """Format report as markdown."""
        report_lines = [
            f"# Daily Trading Report - {date.strftime('%Y-%m-%d')}",
            "",
            f"**Generated**: {datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S UTC')}",
            "",
            "---",
            "",
            "## 📊 Performance Summary",
            "",
            f"- **Total Trades**: {metrics['total_trades']}",
            f"- **Winning Trades**: {metrics['winning_trades']}",
            f"- **Losing Trades**: {metrics['losing_trades']}",
            f"- **Win Rate**: {metrics['win_rate']:.1f}%",
            f"- **Total P&L**: ${metrics['total_pnl']:+,.2f}",
            f"- **Average P&L**: ${metrics['avg_pnl']:+,.2f}",
            f"- **Max Win**: ${metrics['max_win']:+,.2f}",
            f"- **Max Loss**: ${metrics['max_loss']:+,.2f}",
            "",
            "### Account Equity",
            "",
            f"- **Start Equity**: ${metrics['start_equity']:,.2f}",
            f"- **End Equity**: ${metrics['end_equity']:,.2f}",
            f"- **Change**: ${metrics['equity_change']:+,.2f} ({metrics['equity_change_pct']:+.2f}%)",
            "",
            "---",
            "",
            "## 🤖 Agent Performance",
            "",
            f"- **Total Decisions**: {metrics['total_decisions']}",
            f"- **Approved**: {metrics['approved']}",
            f"- **Rejected**: {metrics['rejected']}",
            f"- **Downgraded**: {metrics['downgraded']}",
            f"- **Approval Rate**: {metrics['approval_rate']:.1f}%",
            "",
        ]
        
        # Agent value-add analysis
        if metrics['total_trades'] > 0:
            agent_metrics = self.self_monitor.calculate_metrics(
                start_date=date.replace(hour=0, minute=0, second=0),
                end_date=date.replace(hour=23, minute=59, second=59)
            )
            
            report_lines.extend([
                "### Agent Value-Add",
                "",
                f"- **Approved Trades P&L**: ${agent_metrics.approved_pnl:+,.2f}",
                f"- **Average Approved P&L**: ${agent_metrics.avg_approved_pnl:+,.2f}",
                f"- **Agent Value-Add**: ${agent_metrics.agent_value_add:+,.2f}",
                "",
            ])
        
        # Trade details
        if trades:
            report_lines.extend([
                "---",
                "",
                "## 📋 Trade Details",
                "",
            ])
            
            for trade in trades:
                pnl_str = f"${trade.pnl:+,.2f}" if trade.pnl else "N/A"
                report_lines.extend([
                    f"### {trade.symbol} {trade.direction} - {trade.timestamp.strftime('%H:%M:%S')}",
                    "",
                    f"- **Entry**: ${trade.entry_price:.2f}",
                    f"- **Exit**: ${trade.exit_price:.2f if trade.exit_price else 'N/A'}",
                    f"- **Size**: {trade.size}",
                    f"- **P&L**: {pnl_str}",
                    f"- **Strategy**: {trade.strategy_name}",
                    f"- **Agent Status**: {trade.agent_status}",
                    f"- **Agent Confidence**: {trade.agent_confidence:.2f if trade.agent_confidence else 'N/A'}",
                    ""
                ])
        
        # Risk metrics
        if self.config:
            report_lines.extend([
                "---",
                "",
                "## ⚠️ Risk Metrics",
                "",
                f"- **Daily Loss Limit**: {self.config.risk.max_daily_loss_pct}%",
            ])
            
            if metrics['start_equity'] > 0:
                daily_loss_pct = abs(metrics['equity_change_pct']) if metrics['equity_change'] < 0 else 0
                report_lines.append(f"- **Daily Loss**: {daily_loss_pct:.2f}%")
                
                if daily_loss_pct >= self.config.risk.max_daily_loss_pct:
                    report_lines.append("")
                    report_lines.append("⚠️ **WARNING**: Daily loss limit reached!")
        
        # Suggestions
        report_lines.extend([
            "",
            "---",
            "",
            "## 💡 Suggestions",
            "",
        ])
        
        if metrics['win_rate'] < 50 and metrics['total_trades'] > 5:
            report_lines.append("- ⚠️ Win rate below 50% - consider reviewing strategy")
        
        if metrics['approval_rate'] < 10:
            report_lines.append("- ⚠️ Very low approval rate - agent may be too conservative")
        
        if metrics['approval_rate'] > 90:
            report_lines.append("- ⚠️ Very high approval rate - agent may be too permissive")
        
        if metrics['total_trades'] == 0:
            report_lines.append("- ℹ️ No trades executed today")
        
        if not report_lines[-1].startswith("-"):
            report_lines.append("- ✅ No major issues detected")
        
        return "\n".join(report_lines)
    
    def save_report(self, report: str, output_dir: Path = Path("./reports")) -> Path:
        """
        Save report to file.
        
        Args:
            report: Report content
            output_dir: Output directory
            
        Returns:
            Path to saved file
        """
        output_dir.mkdir(parents=True, exist_ok=True)
        
        filename = f"daily_report_{datetime.utcnow().strftime('%Y%m%d')}.md"
        filepath = output_dir / filename
        
        filepath.write_text(report, encoding="utf-8")
        logger.info(f"Daily report saved to {filepath}")
        
        return filepath


def main():
    """Generate and save daily report."""
    import argparse
    
    parser = argparse.ArgumentParser(description="Generate daily trading report")
    parser.add_argument("--date", type=str, help="Date (YYYY-MM-DD), defaults to today")
    parser.add_argument("--output", type=str, default="./reports", help="Output directory")
    parser.add_argument("--print", action="store_true", help="Print report to stdout")
    
    args = parser.parse_args()
    
    # Load config
    try:
        config = Config.load_from_file()
    except Exception as e:
        logger.warning(f"Config load failed: {e}, continuing without config")
        config = None
    
    # Initialize database
    if config:
        db_manager = DatabaseManager(
            db_path=config.database.path,
            db_type=config.database.type
        )
    else:
        db_manager = DatabaseManager()
    
    if not db_manager.health_check():
        logger.error("Database health check failed")
        return
    
    # Parse date
    if args.date:
        date = datetime.strptime(args.date, "%Y-%m-%d")
    else:
        date = datetime.utcnow()
    
    # Generate report
    generator = DailyReportGenerator(db_manager, config)
    report = generator.generate_report(date)
    
    # Save report
    output_path = Path(args.output)
    filepath = generator.save_report(report, output_path)
    
    if args.print:
        print(report)
    
    print(f"Report saved to: {filepath}")


if __name__ == "__main__":
    main()

