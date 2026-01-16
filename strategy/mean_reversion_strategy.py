"""
Mean Reversion Strategy using RSI and Bollinger Bands.
Buys when oversold, sells when overbought.
"""

from typing import Optional, Dict, Any
from datetime import datetime

from strategy.base_strategy import BaseStrategy
from strategy.signal import Signal
from strategy.indicators import calculate_rsi, calculate_bollinger_bands, calculate_atr


class MeanReversionStrategy(BaseStrategy):
    """
    Mean reversion strategy.
    
    Entry conditions:
    - LONG: RSI < 30 (oversold) AND price touches lower Bollinger Band
    - SHORT: RSI > 70 (overbought) AND price touches upper Bollinger Band
    
    Exit conditions:
    - Stop loss: 2x ATR from entry
    - Take profit: 2:1 risk-reward ratio
    """
    
    def __init__(
        self,
        symbols: list[str],
        rsi_period: int = 14,
        rsi_oversold: float = 30.0,
        rsi_overbought: float = 70.0,
        bb_period: int = 20,
        bb_std: float = 2.0,
        atr_period: int = 14,
        risk_reward_ratio: float = 2.0,
        risk_pct: float = 1.0,
        max_position_size_pct: float = 10.0
    ):
        """
        Initialize mean reversion strategy.
        
        Args:
            symbols: List of symbols to trade
            rsi_period: RSI calculation period
            rsi_oversold: RSI oversold threshold
            rsi_overbought: RSI overbought threshold
            bb_period: Bollinger Bands period
            bb_std: Bollinger Bands standard deviation multiplier
            atr_period: ATR period for stop loss
            risk_reward_ratio: Risk-reward ratio for take profit
            risk_pct: Risk percentage per trade
            max_position_size_pct: Maximum position size as % of equity
        """
        super().__init__("mean_reversion", symbols)
        self.rsi_period = rsi_period
        self.rsi_oversold = rsi_oversold
        self.rsi_overbought = rsi_overbought
        self.bb_period = bb_period
        self.bb_std = bb_std
        self.atr_period = atr_period
        self.risk_reward_ratio = risk_reward_ratio
        self.risk_pct = risk_pct
        self.max_position_size_pct = max_position_size_pct
    
    def generate_signal(
        self,
        symbol: str,
        market_data: Dict[str, Any],
        account_state: Dict[str, Any],
        historical_data: Optional[list] = None
    ) -> Optional[Signal]:
        """
        Generate mean reversion signal.
        
        Args:
            symbol: Trading symbol
            market_data: Current market data
            account_state: Account state
            historical_data: Historical price bars
            
        Returns:
            Signal if conditions met, None otherwise
        """
        if historical_data is None or len(historical_data) < max(self.rsi_period, self.bb_period, self.atr_period):
            return None
        
        # Extract price data
        closes = [bar.get("close", 0) for bar in historical_data]
        highs = [bar.get("high", 0) for bar in historical_data]
        lows = [bar.get("low", 0) for bar in historical_data]
        
        if len(closes) < self.bb_period:
            return None
        
        current_price = closes[-1]
        
        # Calculate indicators
        rsi = calculate_rsi(closes, self.rsi_period)
        bb = calculate_bollinger_bands(closes, self.bb_period, self.bb_std)
        atr = calculate_atr(highs, lows, closes, self.atr_period)
        
        if rsi is None or bb is None or atr is None:
            from loguru import logger
            logger.debug(f"{symbol}: Indicators calculation failed - RSI={rsi}, BB={bb}, ATR={atr}")
            return None
        
        upper_band, middle_band, lower_band = bb
        
        # Debug logging for strategy conditions (log periodically, not every iteration)
        from loguru import logger
        import time
        if not hasattr(self, '_last_strategy_log') or time.time() - self._last_strategy_log > 30:
            logger.info(
                f"{symbol} strategy check: price=${current_price:.2f}, "
                f"RSI={rsi:.1f} (oversold<{self.rsi_oversold}, overbought>{self.rsi_overbought}), "
                f"BB: upper=${upper_band:.2f}, lower=${lower_band:.2f}, "
                f"price vs bands: {(current_price - lower_band) / lower_band * 100:.1f}% above lower, "
                f"{(current_price - upper_band) / upper_band * 100:.1f}% below upper"
            )
            self._last_strategy_log = time.time()
        
        # Check if we already have a position
        positions = account_state.get("positions", {})
        current_position_size = positions.get(symbol, {}).get("size", 0) if symbol in positions else 0
        
        # LONG signal: oversold + price at lower band
        from loguru import logger
        # Don't generate LONG signal if we already have any position (LONG or SHORT)
        # Wait for existing position to close before opening new one
        if current_position_size != 0:
            if current_position_size > 0:
                logger.info(f"{symbol}: Already have LONG position (size={current_position_size}), skipping signal generation")
            else:
                logger.info(f"{symbol}: Already have SHORT position (size={current_position_size}), skipping signal generation")
            return None
        
        if rsi < self.rsi_oversold and current_price <= lower_band * 1.01:  # 1% tolerance
            logger.info(f"{symbol}: LONG signal conditions met! RSI={rsi:.1f} < {self.rsi_oversold}, price=${current_price:.2f} <= lower_band=${lower_band * 1.01:.2f}")
            entry_price = current_price
            stop_loss = entry_price - (atr * 2)
            take_profit = entry_price + ((entry_price - stop_loss) * self.risk_reward_ratio)
            
            # Calculate position size
            account_equity = account_state.get("equity", 0)
            size = self.get_position_size(
                symbol=symbol,
                entry_price=entry_price,
                stop_loss=stop_loss,
                account_equity=account_equity,
                risk_pct=self.risk_pct,
                max_position_size_pct=self.max_position_size_pct
            )
            
            if size <= 0:
                return None
            
            # Calculate confidence based on how oversold
            confidence = min(0.9, 0.5 + (self.rsi_oversold - rsi) / 50.0)
            
            signal = Signal(
                symbol=symbol,
                direction="LONG",
                entry_price=entry_price,
                stop_loss=stop_loss,
                take_profit=take_profit,
                size=size,
                confidence=confidence,
                reason=f"Mean reversion LONG: RSI={rsi:.1f} (oversold), price at lower BB",
                timestamp=datetime.utcnow(),
                strategy_name=self.name,
                risk_reward_ratio=0,  # Will be calculated in __post_init__
                max_loss_dollars=0,  # Will be calculated in __post_init__
                entry_conditions={
                    "rsi": rsi,
                    "rsi_oversold": self.rsi_oversold,
                    "bb_upper": upper_band,
                    "bb_middle": middle_band,
                    "bb_lower": lower_band,
                    "atr": atr,
                    "price_vs_lower_band": (current_price - lower_band) / lower_band * 100
                },
                urgency="MEDIUM"
            )
            
            if signal.validate():
                return signal
        
        # SHORT signal: overbought + price at upper band
        # Position check already done above, so we can generate SHORT signal if conditions are met
        if rsi > self.rsi_overbought and current_price >= upper_band * 0.99:  # 1% tolerance
            logger.info(f"{symbol}: SHORT signal conditions met! RSI={rsi:.1f} > {self.rsi_overbought}, price=${current_price:.2f} >= upper_band=${upper_band * 0.99:.2f}")
            entry_price = current_price
            stop_loss = entry_price + (atr * 2)
            take_profit = entry_price - ((stop_loss - entry_price) * self.risk_reward_ratio)
            
            # Calculate position size
            account_equity = account_state.get("equity", 0)
            size = self.get_position_size(
                symbol=symbol,
                entry_price=entry_price,
                stop_loss=stop_loss,
                account_equity=account_equity,
                risk_pct=self.risk_pct,
                max_position_size_pct=self.max_position_size_pct
            )
            
            if size <= 0:
                return None
            
            # Calculate confidence based on how overbought
            confidence = min(0.9, 0.5 + (rsi - self.rsi_overbought) / 50.0)
            
            signal = Signal(
                symbol=symbol,
                direction="SHORT",
                entry_price=entry_price,
                stop_loss=stop_loss,
                take_profit=take_profit,
                size=size,
                confidence=confidence,
                reason=f"Mean reversion SHORT: RSI={rsi:.1f} (overbought), price at upper BB",
                timestamp=datetime.utcnow(),
                strategy_name=self.name,
                risk_reward_ratio=0,  # Will be calculated in __post_init__
                max_loss_dollars=0,  # Will be calculated in __post_init__
                entry_conditions={
                    "rsi": rsi,
                    "rsi_overbought": self.rsi_overbought,
                    "bb_upper": upper_band,
                    "bb_middle": middle_band,
                    "bb_lower": lower_band,
                    "atr": atr,
                    "price_vs_upper_band": (current_price - upper_band) / upper_band * 100
                },
                urgency="MEDIUM"
            )
            
            if signal.validate():
                return signal
        
        # No signal generated - log why (periodically)
        from loguru import logger
        import time
        if not hasattr(self, '_last_no_signal_log') or time.time() - self._last_no_signal_log > 30:
            if rsi >= self.rsi_oversold and rsi <= self.rsi_overbought:
                logger.info(f"{symbol}: No signal - RSI={rsi:.1f} is in neutral zone (between {self.rsi_oversold} and {self.rsi_overbought})")
            elif rsi < self.rsi_oversold:
                logger.info(f"{symbol}: RSI oversold ({rsi:.1f}) but price (${current_price:.2f}) not at lower band (${lower_band:.2f}, tolerance: ${lower_band * 1.01:.2f})")
            elif rsi > self.rsi_overbought:
                logger.info(f"{symbol}: RSI overbought ({rsi:.1f}) but price (${current_price:.2f}) not at upper band (${upper_band:.2f}, tolerance: ${upper_band * 0.99:.2f})")
            self._last_no_signal_log = time.time()
        
        return None
    
    def get_required_historical_bars(self) -> int:
        """Get number of historical bars required."""
        return max(self.rsi_period, self.bb_period, self.atr_period) + 10

