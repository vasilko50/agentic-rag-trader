"""
Technical indicators for strategy analysis.
"""

import numpy as np
import pandas as pd
from typing import Optional


def calculate_rsi(prices: list[float], period: int = 14) -> Optional[float]:
    """
    Calculate Relative Strength Index (RSI).
    
    Args:
        prices: List of closing prices
        period: RSI period (default 14)
        
    Returns:
        RSI value (0-100) or None if insufficient data
    """
    if len(prices) < period + 1:
        return None
    
    prices_array = np.array(prices[-period-1:])
    deltas = np.diff(prices_array)
    
    gains = np.where(deltas > 0, deltas, 0)
    losses = np.where(deltas < 0, -deltas, 0)
    
    avg_gain = np.mean(gains)
    avg_loss = np.mean(losses)
    
    if avg_loss == 0:
        return 100.0
    
    rs = avg_gain / avg_loss
    rsi = 100 - (100 / (1 + rs))
    
    return float(rsi)


def calculate_bollinger_bands(
    prices: list[float],
    period: int = 20,
    num_std: float = 2.0
) -> Optional[tuple[float, float, float]]:
    """
    Calculate Bollinger Bands.
    
    Args:
        prices: List of closing prices
        period: Moving average period (default 20)
        num_std: Number of standard deviations (default 2.0)
        
    Returns:
        Tuple of (upper_band, middle_band, lower_band) or None if insufficient data
    """
    if len(prices) < period:
        return None
    
    prices_array = np.array(prices[-period:])
    
    middle_band = np.mean(prices_array)
    std = np.std(prices_array)
    
    upper_band = middle_band + (num_std * std)
    lower_band = middle_band - (num_std * std)
    
    return (float(upper_band), float(middle_band), float(lower_band))


def calculate_moving_average(
    prices: list[float],
    period: int = 20,
    ma_type: str = "SMA"
) -> Optional[float]:
    """
    Calculate moving average.
    
    Args:
        prices: List of closing prices
        period: Moving average period
        ma_type: Type of MA ("SMA" for simple, "EMA" for exponential)
        
    Returns:
        Moving average value or None if insufficient data
    """
    if len(prices) < period:
        return None
    
    prices_array = np.array(prices[-period:])
    
    if ma_type == "SMA":
        return float(np.mean(prices_array))
    elif ma_type == "EMA":
        # Simple EMA calculation
        weights = np.exp(np.linspace(-1., 0., period))
        weights /= weights.sum()
        return float(np.dot(prices_array, weights))
    else:
        raise ValueError(f"Unknown MA type: {ma_type}")


def calculate_atr(
    highs: list[float],
    lows: list[float],
    closes: list[float],
    period: int = 14
) -> Optional[float]:
    """
    Calculate Average True Range (ATR).
    
    Args:
        highs: List of high prices
        lows: List of low prices
        closes: List of closing prices
        period: ATR period (default 14)
        
    Returns:
        ATR value or None if insufficient data
    """
    if len(highs) < period + 1 or len(lows) < period + 1 or len(closes) < period + 1:
        return None
    
    true_ranges = []
    
    for i in range(1, len(highs)):
        tr1 = highs[i] - lows[i]
        tr2 = abs(highs[i] - closes[i-1])
        tr3 = abs(lows[i] - closes[i-1])
        true_ranges.append(max(tr1, tr2, tr3))
    
    if len(true_ranges) < period:
        return None
    
    atr = np.mean(true_ranges[-period:])
    return float(atr)


def calculate_macd(
    prices: list[float],
    fast_period: int = 12,
    slow_period: int = 26,
    signal_period: int = 9
) -> Optional[tuple[float, float, float]]:
    """
    Calculate MACD (Moving Average Convergence Divergence).
    
    Args:
        prices: List of closing prices
        fast_period: Fast EMA period (default 12)
        slow_period: Slow EMA period (default 26)
        signal_period: Signal line period (default 9)
        
    Returns:
        Tuple of (macd_line, signal_line, histogram) or None if insufficient data
    """
    if len(prices) < slow_period + signal_period:
        return None
    
    # Calculate EMAs
    fast_ema = calculate_ema(prices, fast_period)
    slow_ema = calculate_ema(prices, slow_period)
    
    if fast_ema is None or slow_ema is None:
        return None
    
    macd_line = fast_ema - slow_ema
    
    # Calculate signal line (EMA of MACD)
    # For simplicity, we'll use a simplified approach
    # In production, you'd maintain MACD history
    signal_line = macd_line * 0.9  # Approximation
    
    histogram = macd_line - signal_line
    
    return (float(macd_line), float(signal_line), float(histogram))


def calculate_ema(prices: list[float], period: int) -> Optional[float]:
    """
    Calculate Exponential Moving Average.
    
    Args:
        prices: List of closing prices
        period: EMA period
        
    Returns:
        EMA value or None if insufficient data
    """
    if len(prices) < period:
        return None
    
    prices_array = np.array(prices)
    multiplier = 2.0 / (period + 1)
    
    # Start with SMA
    ema = np.mean(prices_array[:period])
    
    # Calculate EMA for remaining values
    for price in prices_array[period:]:
        ema = (price * multiplier) + (ema * (1 - multiplier))
    
    return float(ema)


def calculate_volume_sma(volumes: list[int], period: int = 20) -> Optional[float]:
    """
    Calculate Simple Moving Average of volume.
    
    Args:
        volumes: List of volumes
        period: Period for SMA
        
    Returns:
        Volume SMA or None if insufficient data
    """
    if len(volumes) < period:
        return None
    
    return float(np.mean(volumes[-period:]))

