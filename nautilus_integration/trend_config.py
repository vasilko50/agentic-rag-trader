"""Configuration for ``DonchianTrendStrategy`` — deliberately minimal
(no agent review, no regime filter) per
``docs/trend_following_mcl_preregistration.md``: this is a smallest-step
go/no-go test of the raw signal against the existing hard risk engine,
not a production strategy config."""

from __future__ import annotations

from nautilus_trader.model.data import BarType
from nautilus_trader.model.identifiers import InstrumentId
from nautilus_trader.trading.config import StrategyConfig


class DonchianStrategyConfig(StrategyConfig, frozen=True):
    """Configuration for ``DonchianTrendStrategy``."""

    instrument_id: InstrumentId
    bar_type: BarType

    # Venue the ACCOUNT lives under, when it differs from the
    # instrument's venue. Backtest/sandbox: one (simulated) account per
    # real instrument venue, so the default (None = use
    # instrument_id.venue) is correct. Live/paper IB (Phase 5): the real
    # InteractiveBrokersExecutionClient registers the single IB account
    # under IB_VENUE ("INTERACTIVE_BROKERS") while instruments keep
    # their real venues (NYMEX/COMEX/CBOT/CME) — without this override
    # portfolio.account(instrument.venue) is always None and the
    # strategy would silently skip every bar.
    account_venue: str | None = None

    # Venue whose quote ticks provide FX rates (cache.get_xrate) when
    # the account is denominated in a different currency than the
    # instrument's quote currency (live IB paper account in EUR, CME
    # futures quoted in USD). Backtest/sandbox accounts are USD so this
    # never fires there. The rate only exists if something subscribes
    # to the FX pair's quotes — run_paper.py's FxRateSubscriber does.
    fx_venue: str = "IDEALPRO"

    # --- Donchian breakout signal params (mirrors signals.trend_following.DonchianParams) ---
    strategy_label: str = "donchian_breakout"
    timeframe: str = "1day"
    entry_period: int = 20
    exit_period: int = 10
    atr_period: int = 14
    atr_stop_multiplier: float = 2.0
    backstop_reward_multiple: float = 6.0
    risk_pct: float = 1.0
    # 10% was too tight for a multi-market futures portfolio: on a $1M
    # account, a single GC or 6E contract already has ~$160-180k
    # notional, so a 10% ($100k) cap rounded position size to 0 and
    # silently killed every signal on those markets (found via
    # runners/diagnose_trend_signals.py — no trades ever recorded for
    # GC/6E despite ~180 gated entry opportunities each). Backtest-only
    # setting for adequate sample size, not a live risk recommendation —
    # 8 markets simultaneously at 30% would be 240% notional if all sized
    # up at once, which isn't realistic and isn't the point here.
    max_position_size_pct: float = 30.0
    contract_multiplier: float = 100.0  # MCL: 100 barrels/contract

    # --- Portfolio-level notional/leverage caps (risk/notional_limits.py) ---
    # Ex-ante, checked against ALL open positions across the whole
    # portfolio (self.cache.positions_open(), no filter) before this
    # strategy submits a new entry — not a per-instrument limit. See
    # risk/notional_limits.py's module docstring for why (the
    # 2023-10-06 diagnostic finding: 20/26 markets concurrently open,
    # ~6.4x gross leverage, one correlated macro episode collapsing a
    # nominally-diversified basket into one bet).
    gross_leverage_cap: float = 4.0
    cluster_leverage_cap: float = 2.0

    # --- Real margin-utilization gate ---
    # The notional cap above is a structural, ex-ante bound decided
    # independent of any margin-rate estimate (see risk/notional_limits.py)
    # — deliberately NOT re-tuned against the margin-constraint
    # diagnostic's stressed-rate results (12%/15% proxy rates still
    # showed 68-85% implied utilization at the worst historical point,
    # runners/diagnose_margin_constraint.py), because those rates are
    # themselves a static approximation of CME SPAN, which is dynamic,
    # volatility-based, and portfolio-netted — not something worth
    # chasing with a tighter cap tuned to one historical path (that's
    # leverage-parameter overfitting, the same failure mode already
    # avoided on the signal side). This gate closes that gap a
    # different way: instead of estimating the rate, it reads the
    # REAL, broker-reported margin utilization
    # (account.balance_locked / account.balance_total). Verified
    # against the installed IB adapter's execution.py
    # (_on_account_summary): for a REAL InteractiveBrokersExecutionClient,
    # locked = NetLiquidation - FullAvailableFunds, IB's real dynamic
    # SPAN figure, not a proxy. Important scope correction: this is
    # inert not just in backtests but through the ENTIRE sandbox phase
    # too, not only there. Every Nautilus IB-adapter-constructed
    # instrument hardcodes margin_init=margin_maint=Decimal(0)
    # (verified in the installed adapter's parsing/instruments.py —
    # true for real IB-resolved contracts exactly as much as for our
    # own catalog ones), and the sandbox's SandboxExecutionClient
    # computes margin from those instrument-level fields via the same
    # SimulatedExchange machinery as a backtest — it does NOT read
    # IB's real account summary (only the real
    # InteractiveBrokersExecutionClient, which this project's sandbox
    # deliberately doesn't use, does that). So this gate can only
    # become genuinely live/functional in Phase 5 (real paper/live
    # trading with the real IB execution client), not sandbox — a
    # sandbox run proves everything else in the entry pipeline but
    # cannot exercise this specific gate.
    margin_utilization_cap: float = 0.5

    # --- Phase 5 stage 2: fallback rule engine ---
    # When True, every entry intent that already passed the PRE risk
    # check also runs through agentic.fallback.FallbackRuleEngine (the
    # same deterministic playbook rules AgenticStrategy falls back to
    # when the LLM is unavailable). Its verdict is ENFORCED: REJECT
    # drops the trade, DOWNGRADE halves the size. No LLM, no RAG — that
    # is stages 3-5. Default False so backtests/sandbox (stage 1
    # semantics) are unchanged.
    fallback_engine_enabled: bool = False

    # --- Event-risk gate (risk/event_calendar.py) ---
    # "off": not consulted (default — backtests unchanged). "shadow":
    # flags (FOMC day, contract roll window, abnormal open gap, custom
    # events) are written to the audit log as EVENT_RISK_SHADOW but block
    # nothing — the gate's effect on a trend system is unproven, so it
    # goes live observed-only first. "enforce": any HIGH flag blocks the
    # new entry (REJECTED_EVENT_RISK). Exits are never blocked.
    event_gate_mode: str = "off"
    event_gap_threshold_atr: float = 3.0

    # --- Hard risk limits (mirrors risk.limits.RiskLimits) ---
    max_daily_loss_pct: float = 2.0
    max_weekly_loss_pct: float = 5.0
    max_open_positions: int = 5
    max_leverage: float = 2.0
    min_account_equity: float = 10000.0
    max_risk_per_trade_pct: float = 1.0
    min_risk_reward_ratio: float = 2.0
    # Futures trade nearly around the clock (CME Globex) and this is a
    # daily-bar system — no intraday trading-hours restriction makes sense.
    trading_hours_start: str = "00:00"
    trading_hours_end: str = "23:59"
    trading_hours_timezone: str = "America/New_York"
    # The weekend rule compared a daily bar's 00:00 UTC stamp with New York
    # time and rejected every signal of Monday's bar (22% of all signals).
    enforce_trading_hours: bool = False

    # --- Circuit breaker ---
    # CircuitBreaker.should_halt() latches permanently once tripped —
    # correct for live trading (halt and wait for human review), but
    # fatal for a backtest: nobody calls .reset(), so the first losing
    # streak silently ends the strategy for the rest of the run. Found
    # via runners/diagnose_trend_signals.py: every market that traded at
    # all had is_halted=true in its final state file. Set
    # circuit_breaker_enabled=False for research backtests where full-
    # sample statistics matter more than the live safety behavior;
    # leave True (default) for anything meant to reflect live/paper
    # trading.
    circuit_breaker_enabled: bool = True
    circuit_breaker_state_path: str = "./data/circuit_breaker_state.json"
    max_consecutive_losses: int = 3
    max_losses_in_10: int = 5

    # --- Audit ---
    audit_db_path: str = "./data/audit.db"
