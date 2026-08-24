"""Mean reversion signal logic — pure function, no Nautilus dependency.

Entry conditions (unchanged from the original ``MeanReversionStrategy``):
- LONG: RSI < oversold AND price at/below the lower Bollinger Band
- SHORT: RSI > overbought AND price at/above the upper Bollinger Band

Exit is not decided here: stop-loss / take-profit live on the bracket
order at the venue (``order_factory.bracket()`` in
``nautilus_integration/strategy.py``), which is itself an improvement
over the old design where the loop had to watch prices itself.

``nautilus_integration/strategy.py`` is the only caller: it builds
``features`` each bar from its registered Nautilus indicators and the
current ``Portfolio`` state, then calls ``evaluate()``.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Mapping

from core.enums import Side
from core.types import TradeIntent

# Old IB-paper-trading margin quirk, preserved as-is: volatile names like
# TSLA required more margin than the naive risk-based size implied, so
# only half the computed size is actually requested.
_MARGIN_SAFETY_MULTIPLIER = Decimal("0.5")


@dataclass(frozen=True)
class MeanReversionParams:
    strategy_id: str = "mean_reversion"
    rsi_oversold: float = 30.0
    rsi_overbought: float = 70.0
    atr_stop_multiplier: Decimal = Decimal("2.0")
    risk_reward_ratio: Decimal = Decimal("2.0")
    risk_pct: Decimal = Decimal("1.0")  # % of equity risked per trade
    max_position_size_pct: Decimal = Decimal("10.0")  # % of equity, hard cap
    # How far past the Bollinger Band price may sit and still count as
    # "at the band" (e.g. 1.5 lets a LONG fire at up to 1.5% above the
    # lower band, not just exactly on or below it). Was a hardcoded 1%.
    bb_touch_tolerance_pct: Decimal = Decimal("1.0")


def _position_size(
    entry_price: Decimal,
    stop_loss: Decimal,
    account_equity: Decimal,
    risk_pct: Decimal,
    max_position_size_pct: Decimal,
) -> Decimal:
    """Risk-based position size, capped by a max-notional-% guard.

    This is a sizing *hint* only — the authoritative check is
    ``risk.engine.RiskEngine.check()``, which can still reject the
    resulting TradeIntent outright.
    """
    if entry_price <= 0 or stop_loss <= 0 or account_equity <= 0:
        return Decimal(0)

    risk_per_share = abs(entry_price - stop_loss)
    if risk_per_share == 0:
        return Decimal(0)

    risk_amount = account_equity * (risk_pct / 100)
    size_by_risk = int(risk_amount / risk_per_share)

    max_position_value = account_equity * (max_position_size_pct / 100)
    size_by_max = int(max_position_value / entry_price)

    size = min(size_by_risk, size_by_max)
    size = int(size * _MARGIN_SAFETY_MULTIPLIER)

    return Decimal(max(1, size))


def evaluate(
    features: Mapping[str, Any], params: MeanReversionParams
) -> TradeIntent | None:
    """
    Evaluate mean-reversion entry conditions from a precomputed feature
    snapshot and return a TradeIntent, or None if no signal fires.

    Expected ``features`` keys (built by
    ``nautilus_integration/strategy.py`` from its registered indicators
    and the current bar/portfolio state):

        instrument_id: str
        timeframe: str
        price: Decimal
        rsi: float
        bb_upper: Decimal
        bb_middle: Decimal
        bb_lower: Decimal
        atr: Decimal
        current_position_qty: Decimal   # 0 if flat
        account_equity: Decimal
        generated_at: datetime
    """
    current_position_qty = features["current_position_qty"]
    if current_position_qty != 0:
        # Wait for the existing position to close before opening a new one.
        return None

    price = features["price"]
    rsi = features["rsi"]
    bb_upper = features["bb_upper"]
    bb_lower = features["bb_lower"]
    atr = features["atr"]

    if rsi is None or bb_upper is None or bb_lower is None or atr is None:
        return None

    common = dict(
        instrument_id=features["instrument_id"],
        timeframe=features["timeframe"],
        strategy_id=params.strategy_id,
        generated_at=features["generated_at"],
        features=dict(features),
    )

    tolerance = params.bb_touch_tolerance_pct / Decimal("100")

    if rsi < params.rsi_oversold and price <= bb_lower * (Decimal("1") + tolerance):
        entry_price = price
        stop_loss = entry_price - (atr * params.atr_stop_multiplier)
        take_profit = entry_price + (
            (entry_price - stop_loss) * params.risk_reward_ratio
        )
        qty = _position_size(
            entry_price,
            stop_loss,
            features["account_equity"],
            params.risk_pct,
            params.max_position_size_pct,
        )
        if qty <= 0:
            return None

        confidence = min(0.9, 0.5 + (params.rsi_oversold - rsi) / 50.0)

        return TradeIntent(
            side=Side.LONG,
            entry_price=entry_price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            requested_qty=qty,
            confidence=confidence,
            reason=f"Mean reversion LONG: RSI={rsi:.1f} (oversold), price at lower BB",
            **common,
        )

    if rsi > params.rsi_overbought and price >= bb_upper * (Decimal("1") - tolerance):
        entry_price = price
        stop_loss = entry_price + (atr * params.atr_stop_multiplier)
        take_profit = entry_price - (
            (stop_loss - entry_price) * params.risk_reward_ratio
        )
        qty = _position_size(
            entry_price,
            stop_loss,
            features["account_equity"],
            params.risk_pct,
            params.max_position_size_pct,
        )
        if qty <= 0:
            return None

        confidence = min(0.9, 0.5 + (rsi - params.rsi_overbought) / 50.0)

        return TradeIntent(
            side=Side.SHORT,
            entry_price=entry_price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            requested_qty=qty,
            confidence=confidence,
            reason=f"Mean reversion SHORT: RSI={rsi:.1f} (overbought), price at upper BB",
            **common,
        )

    return None
