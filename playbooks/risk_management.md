# Risk Management Playbook

## Position Sizing Rules
- **Fixed Risk Method**: Risk 1% of account equity per trade
- **ATR Method**: Use 2x ATR for stop loss distance
- **Kelly Criterion**: Only use if win rate > 60% and risk-reward > 2:1
- **Maximum Position Size**: Never exceed 10% of account equity per symbol

## Stop Loss Rules
- Always set stop loss before entering trade
- Stop loss must be at least 1.5x ATR from entry
- Never move stop loss against position (only in favor)
- Trail stop to breakeven after 1R profit
- Use ATR-based stops, not arbitrary price levels

## Take Profit Rules
- Minimum risk-reward ratio: 2:1
- Scale out 50% at first target
- Let remaining 50% run to second target
- If held > 2 hours and at 50% profit, consider closing

## Daily Loss Limits
- Hard stop at 2% daily loss
- Soft stop at 1.5% daily loss (reduce position sizes)
- If 3 consecutive losses, stop trading for the day
- Weekly loss limit: 5% of account equity

## Leverage Rules
- Maximum leverage: 2.0x
- Calculate leverage as: Total Position Value / Account Equity
- Reduce leverage in high volatility environments
- Never use margin for more than 50% of position

## Correlation Management
- Maximum 3 correlated positions (e.g., SPY + QQQ + IWM)
- Calculate portfolio correlation before adding position
- If portfolio correlation > 0.7, reduce new position size by 50%
- Diversify across sectors when possible

## Market Condition Adjustments
- **High VIX (>30)**: Reduce all position sizes by 50%
- **Low VIX (<15)**: Can increase sizes by 25% (max)
- **Flash Crash**: Close all positions immediately
- **Gap Up/Down >2%**: Wait 30 minutes before trading

## Time-Based Rules
- No new positions after 3:30 PM ET
- Close all positions by 3:55 PM ET
- Avoid trading first 5 minutes (9:30-9:35 ET)
- Reduce activity during lunch hour (12:00-1:00 PM ET)

