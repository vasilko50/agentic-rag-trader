"""
Real-time trading dashboard using Streamlit.
"""

import streamlit as st
import pandas as pd
import plotly.graph_objects as go
from datetime import datetime, timedelta
from pathlib import Path
import sys

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from database.db_manager import DatabaseManager
from database.schema import Trade, AgentDecision, AccountSnapshot
from orchestrator.config import Config
from agentic_rag.self_monitor import AgentSelfMonitor


def _ensure_timezone_aware(timestamp):
    """Helper function to ensure timestamp is timezone-aware (UTC)."""
    from datetime import timezone
    if timestamp is None:
        return None
    if timestamp.tzinfo is None:
        return timestamp.replace(tzinfo=timezone.utc)
    elif str(timestamp.tzinfo) != 'UTC':
        return timestamp.astimezone(timezone.utc)
    return timestamp


def _normalize_timestamp_column(df: pd.DataFrame, column: str = "timestamp") -> pd.DataFrame:
    """Normalize timestamp column to UTC timezone-aware."""
    if df.empty or column not in df.columns:
        return df
    
    from datetime import timezone
    
    # Convert to datetime if needed
    if df[column].dtype == 'object':
        df[column] = pd.to_datetime(df[column], utc=True)
    elif df[column].dtype.tz is None:
        df[column] = pd.to_datetime(df[column]).dt.tz_localize(timezone.utc)
    elif str(df[column].dtype.tz) != 'UTC':
        df[column] = df[column].dt.tz_convert(timezone.utc)
    
    return df


@st.cache_data(ttl=3, show_spinner=False, hash_funcs={DatabaseManager: id})
def load_trades(_db_manager: DatabaseManager, days: int = 1) -> pd.DataFrame:
    """Load recent trades from database."""
    try:
        from datetime import datetime, timedelta, timezone
        
        with _db_manager.get_session() as session:
            start_date = datetime.now(timezone.utc) - timedelta(days=days)
            trades = session.query(Trade).filter(
                Trade.timestamp >= start_date
            ).order_by(Trade.timestamp.desc()).all()
            
            if not trades:
                return pd.DataFrame()
            
            data = []
            for trade in trades:
                timestamp = _ensure_timezone_aware(trade.timestamp)
                
                data.append({
                    "timestamp": timestamp,
                    "symbol": trade.symbol,
                    "direction": trade.direction,
                    "entry_price": trade.entry_price,
                    "exit_price": trade.exit_price,
                    "size": trade.size,
                    "pnl": trade.pnl or 0,
                    "strategy": trade.strategy_name,
                    "agent_status": trade.agent_status,
                    "agent_confidence": trade.agent_confidence or 0,
                    "risk_reward_ratio": trade.risk_reward_ratio or 0
                })
            
            df = pd.DataFrame(data)
            df = _normalize_timestamp_column(df)
            
            return df
    except Exception as e:
        st.error(f"Error loading trades: {e}")
        return pd.DataFrame()


@st.cache_data(ttl=3, show_spinner=False, hash_funcs={DatabaseManager: id})
def load_account_snapshots(_db_manager: DatabaseManager, hours: int = 24) -> pd.DataFrame:
    """Load account snapshots."""
    try:
        from datetime import datetime, timedelta, timezone
        
        with _db_manager.get_session() as session:
            start_time = datetime.now(timezone.utc) - timedelta(hours=hours)
            snapshots = session.query(AccountSnapshot).filter(
                AccountSnapshot.timestamp >= start_time
            ).order_by(AccountSnapshot.timestamp).all()
            
            if not snapshots:
                return pd.DataFrame()
            
            data = []
            for snapshot in snapshots:
                timestamp = _ensure_timezone_aware(snapshot.timestamp)
                
                data.append({
                    "timestamp": timestamp,
                    "equity": snapshot.equity,
                    "cash": snapshot.cash,
                    "margin_used": snapshot.margin_used,
                    "daily_pnl": snapshot.daily_pnl,
                    "open_positions": snapshot.open_positions
                })
            
            df = pd.DataFrame(data)
            df = _normalize_timestamp_column(df)
            
            return df
    except Exception as e:
        st.error(f"Error loading snapshots: {e}")
        return pd.DataFrame()


@st.cache_data(ttl=3, show_spinner=False, hash_funcs={DatabaseManager: id})
def load_agent_decisions(_db_manager: DatabaseManager, days: int = 1) -> pd.DataFrame:
    """Load recent agent decisions."""
    try:
        from datetime import datetime, timedelta, timezone
        
        with _db_manager.get_session() as session:
            start_date = datetime.now(timezone.utc) - timedelta(days=days)
            decisions = session.query(AgentDecision).filter(
                AgentDecision.timestamp >= start_date
            ).order_by(AgentDecision.timestamp.desc()).all()
            
            if not decisions:
                return pd.DataFrame()
            
            data = []
            for decision in decisions:
                timestamp = _ensure_timezone_aware(decision.timestamp)
                
                data.append({
                    "timestamp": timestamp,
                    "status": decision.status,
                    "reasoning": decision.reasoning[:200] if decision.reasoning else "",  # Increased from 100 to 200
                    "llm_model": decision.llm_model,
                    "tokens_used": decision.tokens_used or 0,
                    "latency_ms": decision.latency_ms or 0
                })
            
            df = pd.DataFrame(data)
            df = _normalize_timestamp_column(df)
            
            return df
    except Exception as e:
        st.error(f"Error loading agent decisions: {e}")
        return pd.DataFrame()


def plot_equity_chart(df: pd.DataFrame):
    """Plot equity over time."""
    if df.empty:
        st.warning("No account data available")
        return
    
    fig = go.Figure()
    
    # Equity line
    fig.add_trace(go.Scatter(
        x=df["timestamp"],
        y=df["equity"],
        mode="lines",
        name="Equity",
        line=dict(color="blue", width=2),
        hovertemplate="<b>Equity</b><br>%{x}<br>$%{y:,.2f}<extra></extra>"
    ))
    
    # Daily P&L line with dynamic color
    daily_pnl_colors = ["green" if pnl >= 0 else "red" for pnl in df["daily_pnl"]]
    fig.add_trace(go.Scatter(
        x=df["timestamp"],
        y=df["daily_pnl"],
        mode="lines+markers",
        name="Daily P&L",
        line=dict(color="green", width=1),
        marker=dict(size=4),
        yaxis="y2",
        hovertemplate="<b>Daily P&L</b><br>%{x}<br>$%{y:+,.2f}<extra></extra>"
    ))
    
    # Add zero line for P&L
    fig.add_hline(
        y=0,
        line_dash="dash",
        line_color="gray",
        opacity=0.5,
        yref="y2"
    )
    
    fig.update_layout(
        title="Account Equity & Daily P&L",
        xaxis_title="Time",
        yaxis_title="Equity ($)",
        yaxis2=dict(title="Daily P&L ($)", overlaying="y", side="right"),
        height=400,
        hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1)
    )
    
    st.plotly_chart(fig, use_container_width=True)


def plot_pnl_distribution(df: pd.DataFrame):
    """Plot P&L distribution."""
    if df.empty:
        st.warning("No trades available")
        return
    
    pnl = df["pnl"].dropna()
    if pnl.empty:
        st.warning("No P&L data available")
        return
    
    fig = go.Figure()
    
    fig.add_trace(go.Histogram(
        x=pnl,
        nbinsx=20,
        name="P&L Distribution",
        marker_color="lightblue"
    ))
    
    fig.add_vline(
        x=0,
        line_dash="dash",
        line_color="red",
        annotation_text="Break Even"
    )
    
    fig.update_layout(
        title="P&L Distribution",
        xaxis_title="P&L ($)",
        yaxis_title="Frequency",
        height=300
    )
    
    st.plotly_chart(fig, use_container_width=True)


def main():
    """Main dashboard function."""
    # Force cache refresh by adding version
    CACHE_VERSION = "2.0"  # Increment to force cache refresh
    
    st.set_page_config(
        page_title="Trading System Dashboard",
        page_icon="📈",
        layout="wide"
    )
    
    st.title("📈 Agentic RAG Trading System Dashboard")
    st.markdown("---")
    
    # Load configuration
    try:
        config = Config.load_from_file()
        mode = "PAPER" if config.is_paper_trading() else "LIVE"
        st.sidebar.markdown(f"**Mode**: {mode}")
    except Exception as e:
        st.sidebar.error(f"Config error: {e}")
        config = None
        mode = "UNKNOWN"
    
    # Initialize database
    try:
        if config:
            db_manager = DatabaseManager(
                db_path=config.database.path,
                db_type=config.database.type
            )
        else:
            db_manager = DatabaseManager()
        
        if not db_manager.health_check():
            st.error("Database connection failed")
            return
    except Exception as e:
        st.error(f"Database initialization error: {e}")
        return
    
    # Sidebar filters
    st.sidebar.header("Filters")
    days = st.sidebar.slider("Days to show", 1, 30, 1)
    hours = st.sidebar.slider("Hours for account history", 1, 168, 24)
    
    # Auto-refresh
    auto_refresh = st.sidebar.checkbox("Auto-refresh (5s)", value=False)
    st.session_state.auto_refresh = auto_refresh
    
    # Manual refresh button
    if st.sidebar.button("🔄 Refresh Now"):
        st.cache_data.clear()
        st.rerun()
    
    # Load data (timezone conversion is handled in load functions)
    trades_df = load_trades(_db_manager=db_manager, days=days)
    snapshots_df = load_account_snapshots(_db_manager=db_manager, hours=hours)
    decisions_df = load_agent_decisions(_db_manager=db_manager, days=days)
    
    # Key Metrics
    st.header("📊 Key Metrics")
    
    col1, col2, col3, col4 = st.columns(4)
    
    with col1:
        # Calculate current equity: use latest snapshot, or calculate from trades
        if not snapshots_df.empty:
            # Use latest snapshot equity (most accurate)
            current_equity = snapshots_df["equity"].iloc[-1]
        elif not trades_df.empty:
            # Calculate from trades if no snapshots available
            # Assume initial capital and add all P&L
            initial_capital = 100000.0  # Default initial capital
            total_pnl = trades_df["pnl"].sum()
            current_equity = initial_capital + total_pnl
        else:
            # No data available
            current_equity = 100000.0  # Default starting equity
        st.metric("Current Equity", f"${current_equity:,.2f}")
    
    with col2:
        # Calculate daily P&L: prefer snapshot (most accurate), fallback to trades
        if not snapshots_df.empty:
            # Use latest snapshot daily_pnl (most accurate, includes unrealized P&L)
            daily_pnl = snapshots_df["daily_pnl"].iloc[-1]
        elif not trades_df.empty:
            # Fallback: calculate from today's trades
            from datetime import timezone
            today = datetime.now(timezone.utc).date()
            today_trades = trades_df[trades_df["timestamp"].dt.date == today]
            daily_pnl = today_trades["pnl"].sum() if not today_trades.empty else 0.0
        else:
            daily_pnl = 0.0
        
        # Format delta color
        delta_color = "normal" if daily_pnl >= 0 else "inverse"
        st.metric("Daily P&L", f"${daily_pnl:,.2f}", delta=f"{daily_pnl:+,.2f}", delta_color=delta_color)
    
    with col3:
        if not trades_df.empty:
            total_trades = len(trades_df)
            winning_trades = len(trades_df[trades_df["pnl"] > 0])
            win_rate = (winning_trades / total_trades * 100) if total_trades > 0 else 0
            st.metric("Win Rate", f"{win_rate:.1f}%", f"{winning_trades}/{total_trades}")
        else:
            st.metric("Win Rate", "N/A")
    
    with col4:
        if not snapshots_df.empty:
            open_positions = snapshots_df["open_positions"].iloc[-1]
            st.metric("Open Positions", f"{int(open_positions)}")
        else:
            st.metric("Open Positions", "0")
    
    # Charts
    col1, col2 = st.columns(2)
    
    with col1:
        st.subheader("Account Equity")
        plot_equity_chart(snapshots_df)
    
    with col2:
        st.subheader("P&L Distribution")
        plot_pnl_distribution(trades_df)
    
    # Recent Trades
    st.header("📋 Recent Trades")
    
    # Check for test data
    if not trades_df.empty:
        test_trades = trades_df[trades_df["strategy"] == "test_strategy"]
        if not test_trades.empty:
            st.warning("⚠️ **Test data detected**: Some trades are from test runs (test_strategy). These are not real trading data.")
    
    if not trades_df.empty:
        # Format for display
        display_df = trades_df.copy()
        display_df["timestamp"] = display_df["timestamp"].dt.strftime("%Y-%m-%d %H:%M:%S")
        display_df["entry_price"] = display_df["entry_price"].apply(lambda x: f"${x:.2f}")
        # Handle exit_price: format if not null, otherwise "N/A"
        # Use fillna to handle NaN values, then format
        display_df["exit_price"] = display_df["exit_price"].fillna("N/A")
        display_df["exit_price"] = display_df["exit_price"].apply(
            lambda x: f"${x:.2f}" if isinstance(x, (int, float)) else "N/A"
        )
        display_df["pnl"] = display_df["pnl"].apply(lambda x: f"${x:+,.2f}")
        
        st.dataframe(
            display_df[[
                "timestamp", "symbol", "direction", "size",
                "entry_price", "exit_price", "pnl",
                "strategy", "agent_status", "agent_confidence"
            ]],
            width='stretch',
            hide_index=True
        )
    else:
        st.info("No trades found")
    
    # Agent Statistics
    st.header("🤖 Agent Statistics")
    
    if not decisions_df.empty:
        col1, col2, col3 = st.columns(3)
        
        with col1:
            total_decisions = len(decisions_df)
            approved = len(decisions_df[decisions_df["status"] == "APPROVE"])
            approval_rate = (approved / total_decisions * 100) if total_decisions > 0 else 0
            st.metric("Approval Rate", f"{approval_rate:.1f}%", f"{approved}/{total_decisions}")
        
        with col2:
            rejected = len(decisions_df[decisions_df["status"] == "REJECT"])
            rejection_rate = (rejected / total_decisions * 100) if total_decisions > 0 else 0
            st.metric("Rejection Rate", f"{rejection_rate:.1f}%", f"{rejected}/{total_decisions}")
        
        with col3:
            downgraded = len(decisions_df[decisions_df["status"] == "DOWNGRADE"])
            downgrade_rate = (downgraded / total_decisions * 100) if total_decisions > 0 else 0
            st.metric("Downgrade Rate", f"{downgrade_rate:.1f}%", f"{downgraded}/{total_decisions}")
        
        # Additional metrics row
        col4, col5 = st.columns(2)
        with col4:
            avg_latency = decisions_df["latency_ms"].mean()
            st.metric("Avg Latency", f"{avg_latency:.0f} ms")
        
        with col5:
            total_tokens = decisions_df["tokens_used"].sum()
            st.metric("Total Tokens", f"{total_tokens:,}")
        
        # Agent decisions table
        st.subheader("Recent Agent Decisions")
        display_decisions = decisions_df.copy()
        display_decisions["timestamp"] = display_decisions["timestamp"].dt.strftime("%Y-%m-%d %H:%M:%S")
        
        # Show full reasoning in expandable format
        st.dataframe(
            display_decisions[["timestamp", "status", "reasoning", "llm_model", "latency_ms", "tokens_used"]],
            width='stretch',
            hide_index=True,
            column_config={
                "reasoning": st.column_config.TextColumn(
                    "Reasoning",
                    width="large",
                    help="Agent decision reasoning (truncated to 200 chars)"
                )
            }
        )
    else:
        st.info("No agent decisions found")
    
    # System Health
    st.header("💚 System Health")
    
    col1, col2, col3 = st.columns(3)
    
    with col1:
        db_status = "✅ Connected" if db_manager.health_check() else "❌ Disconnected"
        st.metric("Database", db_status)
    
    with col2:
        # Check if trading loop is running by checking for recent activity
        # Trading loop is considered running if there's activity in last 5 minutes
        trading_loop_running = False
        trading_loop_status = "🔴 Stopped"
        
        try:
            # Check for recent snapshots (trading loop records snapshots regularly)
            if not snapshots_df.empty:
                from datetime import timezone
                cutoff_time = datetime.now(timezone.utc) - timedelta(minutes=5)
                recent_snapshots = snapshots_df[snapshots_df["timestamp"] >= cutoff_time]
                if not recent_snapshots.empty:
                    trading_loop_running = True
                    trading_loop_status = "🟢 Running"
            
            # Also check for recent trades as additional indicator
            if not trading_loop_running and not trades_df.empty:
                from datetime import timezone
                cutoff_time = datetime.now(timezone.utc) - timedelta(minutes=5)
                recent_trades = trades_df[trades_df["timestamp"] >= cutoff_time]
                if not recent_trades.empty:
                    trading_loop_running = True
                    trading_loop_status = "🟢 Running"
            
            # Also check for recent agent decisions
            if not trading_loop_running and not decisions_df.empty:
                from datetime import timezone
                cutoff_time = datetime.now(timezone.utc) - timedelta(minutes=5)
                recent_decisions = decisions_df[decisions_df["timestamp"] >= cutoff_time]
                if not recent_decisions.empty:
                    trading_loop_running = True
                    trading_loop_status = "🟢 Running"
        except Exception as e:
            # If check fails, show unknown status
            trading_loop_status = "🟡 Unknown"
        
        st.metric("Trading Loop", trading_loop_status)
    
    with col3:
        # Agent activity: count decisions in last hour
        if not decisions_df.empty:
            try:
                from datetime import timezone
                cutoff_time = datetime.now(timezone.utc) - timedelta(hours=1)
                recent_decisions = decisions_df[decisions_df["timestamp"] >= cutoff_time]
                if len(recent_decisions) > 0:
                    st.metric("Agent Activity", f"{len(recent_decisions)} decisions/hour")
                else:
                    st.metric("Agent Activity", "Inactive")
            except Exception as e:
                st.error(f"Error calculating agent activity: {e}")
                st.metric("Agent Activity", "Error")
        else:
            st.metric("Agent Activity", "No data")


if __name__ == "__main__":
    main()
    
    # Handle auto-refresh after main execution (non-blocking)
    if 'auto_refresh' in st.session_state and st.session_state.auto_refresh:
        # Use Streamlit's automatic rerun with delay
        # This is non-blocking and allows the page to render
        import time
        time.sleep(5)
        st.rerun()

