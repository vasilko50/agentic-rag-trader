"""Custom indicators with no direct NautilusTrader equivalent.

Everything Nautilus already ships natively — SimpleMovingAverage,
ExponentialMovingAverage, RelativeStrengthIndex, AverageTrueRange,
BollingerBands, MovingAverageConvergenceDivergence — was deleted from
here; register those on the strategy instead (see migration plan §4.6
and ``nautilus_integration/strategy.py``).
"""

from typing import Optional

import numpy as np


def calculate_volume_sma(volumes: list[int], period: int = 20) -> Optional[float]:
    """
    Calculate Simple Moving Average of volume.

    Nautilus's ``SimpleMovingAverage`` operates on price by convention in
    most examples, but nothing stops feeding it volume directly — this
    plain-Python version is kept only for use outside a running
    strategy (e.g. offline feature exploration, notebooks).

    Args:
        volumes: List of volumes
        period: Period for SMA

    Returns:
        Volume SMA or None if insufficient data
    """
    if len(volumes) < period:
        return None

    return float(np.mean(volumes[-period:]))
