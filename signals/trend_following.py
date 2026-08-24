"""Donchian channel breakout — the repo's first trend-following signal,
added per the migration-plan follow-up: mean-reversion (RSI+Bollinger)
never had a one-sentence causal story for why it should have edge on
liquid single-name equities, and the IS/OOS run found none. Trend
following on futures does have one: hedgers pay a risk-transfer premium
to speculators, and participants adjust to new information gradually
rather than instantly, producing documented return autocorrelation.
This is a testable hypothesis, not a proof — see
``docs/trend_following_mcl_preregistration.md`` for the pre-registered
success bar this is being tested against.

Classic/default parameters only (20-bar entry breakout, 10-bar exit
breakout — Turtle System 1): the point of this first test is whether the
raw idea has anything to it at all, not a tuned variant.

Entry and exit are separate functions, unlike mean_reversion's single
``evaluate()``, because a trend position's exit is a stateful, ongoing
decision (the opposite-side channel breach can happen on any later bar),
not a bracket fixed at entry time. ``nautilus_integration/trend_strategy.py``
still attaches a wide backstop take-profit at entry (this repo's
``TradeIntent``/``RiskEngine`` require one), but the position is meant to
be closed by ``evaluate_exit()`` well before that backstop would ever bind.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Mapping

from core.enums import Side
from core.types import TradeIntent


@dataclass(frozen=True)
class DonchianParams:
    strategy_id: str = "donchian_breakout"
    entry_period: int = 20
    exit_period: int = 10
    atr_stop_multiplier: Decimal = Decimal("2.0")
    # Wide safety-net take-profit, not the intended exit mechanism (that's
    # evaluate_exit's channel breach) — sized so risk_reward_ratio clears
    # RiskLimits.MIN_RISK_REWARD_RATIO (2.0) with room to spare.
    backstop_reward_multiple: Decimal = Decimal("6.0")
    risk_pct: Decimal = Decimal("1.0")
    max_position_size_pct: Decimal = Decimal("10.0")


def _position_size(
    entry_price: Decimal,
    stop_loss: Decimal,
    account_equity: Decimal,
    risk_pct: Decimal,
    max_position_size_pct: Decimal,
    contract_multiplier: Decimal,
) -> Decimal:
    """Risk-based contract count. Differs from
    ``signals.mean_reversion._position_size`` only in accounting for the
    futures contract multiplier: a $1 price move is worth
    ``contract_multiplier`` dollars per contract, not $1 like an equity
    share."""
    if entry_price <= 0 or stop_loss <= 0 or account_equity <= 0:
        return Decimal(0)

    risk_per_price_unit = abs(entry_price - stop_loss)
    if risk_per_price_unit == 0:
        return Decimal(0)

    risk_per_contract = risk_per_price_unit * contract_multiplier
    risk_amount = account_equity * (risk_pct / 100)
    size_by_risk = int(risk_amount / risk_per_contract)

    notional_per_contract = entry_price * contract_multiplier
    max_position_value = account_equity * (max_position_size_pct / 100)
    size_by_max = int(max_position_value / notional_per_contract)

    size = min(size_by_risk, size_by_max)
    return Decimal(max(0, size))


def evaluate_entry(
    features: Mapping[str, Any], params: DonchianParams
) -> tuple[TradeIntent | None, str | None]:
    """Breakout entry: LONG if this bar's high cleared the entry-period
    Donchian upper band *as it stood before this bar*, SHORT if this
    bar's low broke the prior lower band.

    Returns ``(intent, rejection_reason)``: ``rejection_reason`` is
    ``None`` whenever ``intent`` is returned, or when there simply was no
    breakout this bar. It's set to a specific string when a breakout DID
    fire but was rejected before becoming a TradeIntent (currently
    ``REJECTED_ZERO_SIZE`` or ``REJECTED_INVALID_STOP_GEOMETRY``) — the
    caller should audit-log these explicitly rather than silently
    treating them the same as "no signal" (see
    ``nautilus_integration/trend_strategy.py``: an unlogged zero-size
    rejection is indistinguishable from "the strategy is just quiet",
    which is exactly the wrong thing to be silent about in live trading).

    Expected ``features`` keys (built by
    ``nautilus_integration/trend_strategy.py`` — the "prev" channel
    values are captured before the current bar updates the indicator,
    to avoid the tautology of a channel "breaking out" of a range that
    already includes its own extreme):

        instrument_id, timeframe, price, high, low,
        entry_upper_prev, entry_lower_prev, atr, tick_size,
        current_position_qty, account_equity, contract_multiplier,
        generated_at

    ``entry_price`` on the returned intent is the breakout *trigger*
    level (``entry_upper_prev``/``entry_lower_prev``), not the bar's
    close — the caller submits this as a MARKET_IF_TOUCHED trigger, not
    a limit. Adjusted one tick *against* the position (worse, not
    better) to avoid assuming a perfect fill exactly at the level: a
    breakout entry is momentum-chasing, and a walk-forward test caught
    every LIMIT-at-close fill landing better than its signal price,
    which is backwards for this entry style.
    """
    if features["current_position_qty"] != 0:
        return None, None

    entry_upper_prev = features["entry_upper_prev"]
    entry_lower_prev = features["entry_lower_prev"]
    atr = features["atr"]
    if entry_upper_prev is None or entry_lower_prev is None or atr is None:
        return None, None

    high = features["high"]
    low = features["low"]
    tick_size = features["tick_size"]
    contract_multiplier = features["contract_multiplier"]

    common = dict(
        instrument_id=features["instrument_id"],
        timeframe=features["timeframe"],
        strategy_id=params.strategy_id,
        generated_at=features["generated_at"],
        features=dict(features),
    )

    if high > entry_upper_prev:
        # Worse than the trigger, not better: chasing a breakout means
        # accepting a fill at-or-above the level, never below it.
        entry_price = entry_upper_prev + tick_size
        stop_loss = entry_price - (atr * params.atr_stop_multiplier)
        take_profit = entry_price + (atr * params.atr_stop_multiplier * params.backstop_reward_multiple)
        if stop_loss <= 0 or take_profit <= 0:
            # ATR-based distance exceeded the entry price itself — seen in
            # practice during the 2020-03 CL crash (extreme ATR on a
            # low, falling price). Not a tradeable stop geometry; skip
            # rather than let TradeIntent's positivity check crash the run.
            return None, "REJECTED_INVALID_STOP_GEOMETRY"
        qty = _position_size(
            entry_price, stop_loss, features["account_equity"],
            params.risk_pct, params.max_position_size_pct, contract_multiplier,
        )
        if qty <= 0:
            # A real breakout fired but sizing rounded to zero contracts
            # (e.g. one contract's notional alone exceeds
            # max_position_size_pct of equity) — this must not be a silent
            # no-op: in live/paper trading this is indistinguishable from
            # "no signal" unless it's logged explicitly. See
            # nautilus_integration/trend_strategy.py's audit call.
            return None, "REJECTED_ZERO_SIZE"
        return TradeIntent(
            side=Side.LONG,
            entry_price=entry_price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            requested_qty=qty,
            confidence=0.6,
            reason=f"Donchian breakout LONG: high {high} broke {params.entry_period}-bar upper {entry_upper_prev}",
            **common,
        ), None

    if low < entry_lower_prev:
        # Worse than the trigger, not better: chasing a breakdown means
        # accepting a fill at-or-below the level, never above it.
        entry_price = entry_lower_prev - tick_size
        stop_loss = entry_price + (atr * params.atr_stop_multiplier)
        take_profit = entry_price - (atr * params.atr_stop_multiplier * params.backstop_reward_multiple)
        if stop_loss <= 0 or take_profit <= 0:
            return None, "REJECTED_INVALID_STOP_GEOMETRY"
        qty = _position_size(
            entry_price, stop_loss, features["account_equity"],
            params.risk_pct, params.max_position_size_pct, contract_multiplier,
        )
        if qty <= 0:
            return None, "REJECTED_ZERO_SIZE"
        return TradeIntent(
            side=Side.SHORT,
            entry_price=entry_price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            requested_qty=qty,
            confidence=0.6,
            reason=f"Donchian breakout SHORT: low {low} broke {params.exit_period}-bar lower {entry_lower_prev}",
            **common,
        ), None

    return None, None

    return None


def evaluate_exit(features: Mapping[str, Any], position_side: Side) -> bool:
    """True if the exit-period channel was breached against the held
    position (opposite-direction breakout — the Turtle-style trailing
    exit). Expects ``exit_upper_prev``/``exit_lower_prev`` in ``features``,
    captured the same before/after-update way as the entry channel."""
    exit_upper_prev = features["exit_upper_prev"]
    exit_lower_prev = features["exit_lower_prev"]
    if exit_upper_prev is None or exit_lower_prev is None:
        return False

    if position_side is Side.LONG:
        return features["low"] < exit_lower_prev
    return features["high"] > exit_upper_prev
