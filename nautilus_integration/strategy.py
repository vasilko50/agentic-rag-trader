"""AgenticStrategy — the single place NautilusTrader and the
Nautilus-independent domain layer (``core/``, ``risk/``, ``signals/``,
``agentic/``) meet (migration plan §2, §4.7, §4.8).

The on_bar decision pipeline is fixed and does not branch on
``agent_mode`` for the risk checks: the pre- and post-risk checks always
run, in that order, regardless of whether the agent is on. Only what
happens *between* them — whether an agent even runs, and whether its
verdict can shrink the size or block the trade outright — changes with
``agent_mode``, per the staged rollout in ``nautilus_integration/config.py``.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from decimal import ROUND_DOWN, Decimal
from pathlib import Path
from typing import Any, Optional

from nautilus_trader.indicators.momentum import RelativeStrengthIndex
from nautilus_trader.indicators.volatility import AverageTrueRange, BollingerBands
from nautilus_trader.model.data import Bar
from nautilus_trader.model.enums import OrderSide
from nautilus_trader.model.instruments import Instrument
from nautilus_trader.model.position import Position
from nautilus_trader.trading.strategy import Strategy

from agentic.context import ContextBuilder
from agentic.fallback import FallbackRuleEngine
from agentic.rag_store import RAGStore
from agentic.reviewer import AgenticReviewer
from core.async_bridge import SyncBridge
from core.enums import AgentStatus
from core.types import AccountSnapshot, TradeIntent
from database.db_manager import DatabaseManager
from nautilus_integration.adapters import (
    bar_to_market_state,
    build_bracket_order,
    build_features,
    position_to_snapshot,
)
from nautilus_integration.config import AgentMode, AgenticStrategyConfig
from observability.audit_log import AuditLog
from risk.circuit_breaker import CircuitBreaker
from risk.engine import RiskEngine
from risk.limits import RiskLimits
from signals.mean_reversion import MeanReversionParams, evaluate


class AgenticStrategy(Strategy):
    """Mean-reversion strategy with a hard-risk-governed, optionally
    agent-reviewed decision pipeline. See ``AgenticStrategyConfig`` for
    every tunable, and migration plan §4.8 for the pipeline this
    implements."""

    def __init__(self, config: AgenticStrategyConfig) -> None:
        super().__init__(config)
        # NOTE: `self.config` is already set by `Actor.__init__` (a
        # read-only Cython property) — don't reassign it here.

        self.instrument: Optional[Instrument] = None
        self.rsi: Optional[RelativeStrengthIndex] = None
        self.bb: Optional[BollingerBands] = None
        self.atr: Optional[AverageTrueRange] = None

        self.mean_reversion_params: Optional[MeanReversionParams] = None
        self.risk_engine: Optional[RiskEngine] = None
        self.circuit_breaker: Optional[CircuitBreaker] = None
        self.audit_log: Optional[AuditLog] = None
        self.fallback_engine: Optional[FallbackRuleEngine] = None

        self.context_builder: Optional[ContextBuilder] = None
        self.reviewer: Optional[AgenticReviewer] = None
        self.sync_bridge: Optional[SyncBridge] = None

        self._day_start_equity: Optional[Decimal] = None
        self._current_trading_day: Optional[date] = None
        self._week_start_equity: Optional[Decimal] = None
        self._current_trading_week: Optional[tuple[int, int]] = None

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def on_start(self) -> None:
        self.instrument = self.cache.instrument(self.config.instrument_id)
        if self.instrument is None:
            self.log.error(f"Could not find instrument {self.config.instrument_id}")
            self.stop()
            return

        self.rsi = RelativeStrengthIndex(period=self.config.rsi_period)
        self.bb = BollingerBands(period=self.config.bb_period, k=self.config.bb_std)
        self.atr = AverageTrueRange(period=self.config.atr_period)

        self.register_indicator_for_bars(self.config.bar_type, self.rsi)
        self.register_indicator_for_bars(self.config.bar_type, self.bb)
        self.register_indicator_for_bars(self.config.bar_type, self.atr)

        self.mean_reversion_params = MeanReversionParams(
            strategy_id=self.config.strategy_label,
            rsi_oversold=self.config.rsi_oversold,
            rsi_overbought=self.config.rsi_overbought,
            atr_stop_multiplier=Decimal(str(self.config.atr_stop_multiplier)),
            risk_reward_ratio=Decimal(str(self.config.risk_reward_ratio)),
            risk_pct=Decimal(str(self.config.risk_pct)),
            max_position_size_pct=Decimal(str(self.config.max_position_size_pct)),
            bb_touch_tolerance_pct=Decimal(str(self.config.bb_touch_tolerance_pct)),
        )

        risk_limits = RiskLimits(
            MAX_DAILY_LOSS_PCT=self.config.max_daily_loss_pct,
            MAX_WEEKLY_LOSS_PCT=self.config.max_weekly_loss_pct,
            MAX_POSITION_SIZE_PCT=self.config.max_position_size_pct,
            MAX_OPEN_POSITIONS=self.config.max_open_positions,
            MAX_LEVERAGE=self.config.max_leverage,
            MIN_ACCOUNT_EQUITY=self.config.min_account_equity,
            MAX_RISK_PER_TRADE_PCT=self.config.max_risk_per_trade_pct,
            MIN_RISK_REWARD_RATIO=self.config.min_risk_reward_ratio,
            TRADING_HOURS_START=self.config.trading_hours_start,
            TRADING_HOURS_END=self.config.trading_hours_end,
            TRADING_HOURS_TIMEZONE=self.config.trading_hours_timezone,
        )
        self.risk_engine = RiskEngine(risk_limits)

        self.circuit_breaker = CircuitBreaker(
            state_file=Path(self.config.circuit_breaker_state_path),
            max_consecutive_losses=self.config.max_consecutive_losses,
            max_losses_in_10=self.config.max_losses_in_10,
        )

        db_manager = DatabaseManager(db_path=self.config.audit_db_path)
        self.audit_log = AuditLog(db_manager)

        self.fallback_engine = FallbackRuleEngine()

        if self.config.agent_mode != AgentMode.OFF:
            rag_store = RAGStore(
                persist_directory=self.config.rag_persist_directory,
                embedding_model=self.config.rag_embedding_model,
                api_base_url=self.config.api_base_url,
            )
            self.context_builder = ContextBuilder(rag_store=rag_store)

            playbook_dir = Path("playbooks")
            if playbook_dir.exists():
                for f in playbook_dir.glob("*.md"):
                    rag_store.add_documents_from_file(f, doc_type="playbook")

            if self.config.agent_mode != AgentMode.FALLBACK_ONLY:
                self.reviewer = AgenticReviewer(
                    context_builder=self.context_builder,
                    llm_provider=self.config.llm_provider,
                    model=self.config.llm_model,
                    temperature=self.config.llm_temperature,
                    max_tokens=self.config.llm_max_tokens,
                    timeout_seconds=self.config.llm_timeout_seconds,
                    api_base_url=self.config.api_base_url,
                )
                self.sync_bridge = SyncBridge()

        self.subscribe_bars(self.config.bar_type)

    def on_stop(self) -> None:
        self.unsubscribe_bars(self.config.bar_type)
        if self.sync_bridge is not None:
            self.sync_bridge.close()

    def on_save(self) -> dict[str, bytes]:
        """Persist the daily/weekly equity anchors so restart-recovery
        doesn't reset the loss-limit clock (migration plan §4.2 —
        this was a real gap in the old system, where a restart silently
        forgot how much had already been lost that day)."""
        state = {
            "day_start_equity": str(self._day_start_equity) if self._day_start_equity is not None else None,
            "current_trading_day": self._current_trading_day.isoformat() if self._current_trading_day else None,
            "week_start_equity": str(self._week_start_equity) if self._week_start_equity is not None else None,
            "current_trading_week": list(self._current_trading_week) if self._current_trading_week else None,
        }
        return {"pnl_tracking": json.dumps(state).encode()}

    def on_load(self, state: dict[str, bytes]) -> None:
        raw = state.get("pnl_tracking")
        if not raw:
            return
        data = json.loads(raw.decode())
        self._day_start_equity = Decimal(data["day_start_equity"]) if data.get("day_start_equity") else None
        self._current_trading_day = (
            date.fromisoformat(data["current_trading_day"]) if data.get("current_trading_day") else None
        )
        self._week_start_equity = Decimal(data["week_start_equity"]) if data.get("week_start_equity") else None
        week = data.get("current_trading_week")
        self._current_trading_week = tuple(week) if week else None

    def on_position_closed(self, position: Position) -> None:
        if position.instrument_id != self.instrument.id:
            return
        pnl = float(position.realized_pnl) if position.realized_pnl else 0.0
        self.circuit_breaker.record_trade(pnl)
        if self.circuit_breaker.should_halt():
            self.log.warning(f"Circuit breaker triggered: {self.circuit_breaker.state.halt_reason}")

    # ------------------------------------------------------------------
    # Decision pipeline (migration plan §4.8)
    # ------------------------------------------------------------------

    def on_bar(self, bar: Bar) -> None:
        if not (self.rsi.initialized and self.bb.initialized and self.atr.initialized):
            return

        self._roll_pnl_windows_if_needed(bar)

        if self.config.circuit_breaker_enabled and self.circuit_breaker.should_halt():
            return

        account = self._account_snapshot()
        if account is None:
            return
        position = self._current_position()
        current_qty = Decimal(str(position.signed_qty)) if position else Decimal(0)

        features = build_features(
            bar=bar,
            instrument_id=str(self.instrument.id),
            timeframe=self.config.timeframe,
            # Nautilus's RelativeStrengthIndex reports on a 0-1 scale;
            # rescale to the conventional 0-100 scale that
            # signals.mean_reversion / config.yaml's rsi_oversold and
            # rsi_overbought (and the playbooks) all assume.
            rsi_value=self.rsi.value * 100 if self.rsi.initialized else None,
            bb_upper=self.bb.upper if self.bb.initialized else None,
            bb_middle=self.bb.middle if self.bb.initialized else None,
            bb_lower=self.bb.lower if self.bb.initialized else None,
            atr_value=self.atr.value if self.atr.initialized else None,
            current_position_qty=current_qty,
            account_equity=account.equity,
        )

        intent = evaluate(features, self.mean_reversion_params)
        if intent is None:
            return

        # Always the bar's own timestamp, never wall-clock: in a
        # backtest, `datetime.now()` is today's real date, not the
        # simulated date, and would spuriously reject on trading-hours/
        # weekend/blackout-day checks (an actual bug caught by running
        # this end-to-end rather than trusting the pipeline on paper).
        bar_time = datetime.fromtimestamp(bar.ts_event / 1e9, tz=timezone.utc)

        pre_verdict = self.risk_engine.check(intent, account, current_time=bar_time)
        self.audit_log.record_risk_verdict(intent, pre_verdict, stage="PRE")
        if not pre_verdict.approved:
            self.log.info(f"PRE risk check rejected: {pre_verdict.reason}")
            return
        intent = intent.with_qty(pre_verdict.approved_qty)

        if self.config.agent_mode != AgentMode.OFF:
            intent = self._run_agent_pipeline(intent, bar, account)
            if intent is None:
                return  # only possible in FULL mode, on a REJECT verdict

        post_verdict = self.risk_engine.check(intent, account, current_time=bar_time)
        self.audit_log.record_risk_verdict(intent, post_verdict, stage="POST")
        if not post_verdict.approved:
            # Not skippable: a DOWNGRADE changed the risk picture, and
            # this is the check that catches it (migration plan §4.8).
            self.log.warning(f"POST risk check rejected: {post_verdict.reason}")
            return

        order_list = build_bracket_order(self.order_factory, self.instrument, intent)
        self.submit_order_list(order_list)
        self.log.info(
            f"Submitted bracket order: {intent.side.value} {intent.requested_qty} "
            f"{intent.instrument_id} @ {intent.entry_price} "
            f"(SL {intent.stop_loss}, TP {intent.take_profit})"
        )

    def _run_agent_pipeline(
        self, intent: TradeIntent, bar: Bar, account: AccountSnapshot
    ) -> Optional[TradeIntent]:
        market_state = bar_to_market_state(bar, str(self.instrument.id))
        recent_trades = self._recent_trades()
        context = self.context_builder.build_context(
            intent, market_state, account, recent_trades=recent_trades
        )

        if self.config.agent_mode == AgentMode.FALLBACK_ONLY:
            verdict = self.fallback_engine.decide(intent, context, market_state)
        else:
            try:
                verdict = self.sync_bridge.run(
                    self.reviewer.review(intent, context, market_state),
                    timeout=self.config.review_bridge_timeout_seconds,
                )
            except Exception as e:
                self.log.warning(f"Reviewer bridge failed ({e}), using fallback")
                self.audit_log.record_fallback_event(
                    reason="bridge_error", detail=str(e), instrument_id=intent.instrument_id
                )
                verdict = self.fallback_engine.decide(intent, context, market_state)

        self.audit_log.record_agent_decision(intent, verdict)
        self.audit_log.record_rag_context(intent, context)

        if self.config.agent_mode == AgentMode.REVIEW_ONLY:
            # Logged only — the plan's step 3: prove the agent's calls
            # are sane before letting them touch execution at all.
            return intent

        if self.config.agent_mode == AgentMode.DOWNGRADE_ENABLED:
            # Step 4: size reduction is live, REJECT is not enforced yet.
            if verdict.status == AgentStatus.DOWNGRADE:
                intent = self._apply_downgrade(intent, verdict)
            return intent

        # FULL (step 5): everything is live.
        if verdict.status == AgentStatus.REJECT:
            return None
        if verdict.status == AgentStatus.DOWNGRADE:
            intent = self._apply_downgrade(intent, verdict)
        return intent

    @staticmethod
    def _apply_downgrade(intent: TradeIntent, verdict) -> TradeIntent:
        new_qty = (intent.requested_qty * Decimal(str(verdict.size_multiplier))).quantize(
            Decimal("1"), rounding=ROUND_DOWN
        )
        new_qty = max(Decimal(1), new_qty)
        return intent.with_qty(new_qty)

    # ------------------------------------------------------------------
    # Nautilus state -> core types
    # ------------------------------------------------------------------

    def _current_position(self) -> Optional[Position]:
        positions = self.cache.positions_open(instrument_id=self.instrument.id, strategy_id=self.id)
        return positions[0] if positions else None

    def _account_snapshot(self) -> Optional[AccountSnapshot]:
        venue = self.instrument.id.venue
        account = self.portfolio.account(venue)
        if account is None:
            self.log.warning(f"No account registered for venue {venue} yet — skipping this bar")
            return None
        currency = self.instrument.quote_currency

        equity = account.balance_total(currency).as_decimal()
        cash = account.balance_free(currency).as_decimal()
        margin_used = account.balance_locked(currency).as_decimal()

        daily_pnl = equity - self._day_start_equity if self._day_start_equity is not None else Decimal(0)
        weekly_pnl = equity - self._week_start_equity if self._week_start_equity is not None else Decimal(0)

        positions = {}
        position = self._current_position()
        if position is not None and position.signed_qty != 0:
            unrealized_money = self.portfolio.unrealized_pnl(self.instrument.id)
            unrealized = unrealized_money.as_decimal() if unrealized_money is not None else Decimal(0)
            positions[str(self.instrument.id)] = position_to_snapshot(position, unrealized_pnl=unrealized)

        return AccountSnapshot(
            equity=equity,
            cash=cash,
            margin_used=margin_used,
            daily_pnl=daily_pnl,
            weekly_pnl=weekly_pnl,
            positions=positions,
            timestamp=datetime.now(timezone.utc),
        )

    def _roll_pnl_windows_if_needed(self, bar: Bar) -> None:
        bar_dt = datetime.fromtimestamp(bar.ts_event / 1e9, tz=timezone.utc)
        trading_day = bar_dt.date()
        iso_year, iso_week, _ = bar_dt.isocalendar()
        trading_week = (iso_year, iso_week)

        venue = self.instrument.id.venue
        account = self.portfolio.account(venue)
        if account is None:
            return
        current_equity = account.balance_total(self.instrument.quote_currency).as_decimal()

        if self._current_trading_day != trading_day:
            self._current_trading_day = trading_day
            self._day_start_equity = current_equity

        if self._current_trading_week != trading_week:
            self._current_trading_week = trading_week
            self._week_start_equity = current_equity

    def _recent_trades(self, limit: int = 10) -> list[dict[str, Any]]:
        closed = self.cache.positions_closed(instrument_id=self.instrument.id, strategy_id=self.id)
        recent = sorted(closed, key=lambda p: p.ts_closed, reverse=True)[:limit]
        return [
            {
                "instrument_id": str(p.instrument_id),
                "side": "LONG" if p.entry == OrderSide.BUY else "SHORT",
                "entry_price": float(p.avg_px_open),
                "exit_price": float(p.avg_px_close) if p.avg_px_close else None,
                "pnl": float(p.realized_pnl) if p.realized_pnl else 0.0,
            }
            for p in recent
        ]
