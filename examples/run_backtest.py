"""
Example script to run a backtest.
"""

import sys
from pathlib import Path
from datetime import datetime, timedelta

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from strategy.mean_reversion_strategy import MeanReversionStrategy
from backtesting.backtester import Backtester


def generate_sample_data(symbol: str, days: int = 100) -> list:
    """
    Generate sample historical data for backtesting.
    In production, this would come from IB API or data provider.
    """
    import random
    data = []
    base_price = 100.0
    current_price = base_price
    
    start_date = datetime.utcnow() - timedelta(days=days)
    
    for i in range(days):
        # Random walk with mean reversion tendency
        change = random.gauss(0, 1.0)  # Normal distribution
        current_price += change
        
        # Mean reversion: pull back towards base price
        mean_reversion = (base_price - current_price) * 0.1
        current_price += mean_reversion
        
        # Ensure price stays positive
        current_price = max(50, current_price)
        
        data.append({
            "timestamp": start_date + timedelta(days=i),
            "open": current_price,
            "high": current_price + abs(random.gauss(0, 0.5)),
            "low": current_price - abs(random.gauss(0, 0.5)),
            "close": current_price,
            "volume": int(random.gauss(1000000, 200000))
        })
    
    return data


def main():
    """Run backtest example."""
    print("="*60)
    print("MEAN REVERSION STRATEGY BACKTEST")
    print("="*60)
    
    # Create strategy
    strategy = MeanReversionStrategy(
        symbols=["SPY"],
        rsi_period=14,
        rsi_oversold=30.0,
        rsi_overbought=70.0,
        bb_period=20,
        bb_std=2.0,
        atr_period=14,
        risk_reward_ratio=2.0,
        risk_pct=1.0
    )
    
    # Generate sample data
    print("\nGenerating sample historical data...")
    historical_data = {
        "SPY": generate_sample_data("SPY", days=100)
    }
    
    # Create backtester
    backtester = Backtester(
        strategy=strategy,
        initial_capital=100000,
        commission_per_trade=1.0,
        slippage_bps=5.0,
        max_position_size_pct=10.0
    )
    
    # Run backtest
    print("Running backtest...")
    results = backtester.run_backtest(historical_data)
    
    # Print results
    print("\n" + "="*60)
    print("BACKTEST RESULTS")
    print("="*60)
    print(f"Total Trades: {results.total_trades}")
    print(f"Winning Trades: {results.winning_trades}")
    print(f"Losing Trades: {results.losing_trades}")
    print(f"Win Rate: {results.win_rate*100:.2f}%")
    print(f"\nTotal P&L: ${results.total_pnl:,.2f}")
    print(f"Total Commission: ${results.total_commission:,.2f}")
    print(f"Total Slippage: ${results.total_slippage:,.2f}")
    print(f"\nMax Drawdown: ${results.max_drawdown:,.2f} ({results.max_drawdown_pct:.2f}%)")
    print(f"Sharpe Ratio: {results.sharpe_ratio:.2f}")
    print(f"Profit Factor: {results.profit_factor:.2f}")
    print(f"\nAverage Win: ${results.avg_win:,.2f}")
    print(f"Average Loss: ${results.avg_loss:,.2f}")
    print(f"Largest Win: ${results.largest_win:,.2f}")
    print(f"Largest Loss: ${results.largest_loss:,.2f}")
    
    if results.total_trades > 0:
        print(f"\nFinal Equity: ${results.equity_curve[-1]['equity']:,.2f}")
        print(f"Return: {(results.equity_curve[-1]['equity'] / 100000 - 1) * 100:.2f}%")
    
    print("\n" + "="*60)


if __name__ == "__main__":
    main()

