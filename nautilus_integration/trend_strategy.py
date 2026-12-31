"""DonchianTrendStrategy — the smallest-step trend-following test from
``docs/trend_following_mcl_preregistration.md``.

Deliberately minimal, unlike ``AgenticStrategy``: no agent review, no
regime filter, no RAG. Just the raw Donchian breakout signal against the
same hard risk engine / circuit breaker / audit log the mean-reversion
strategy uses. The point of this run is a go/no-go read on whether the
signal has anything to it before any of that complexity gets added.

The one real wrinkle versus ``AgenticStrategy``: the entry/exit Donchian
channels are updated *manually* here, not via ``register_indicator_for_bars``
(which updates registered indicators before ``on_bar`` runs). A breakout
check against a channel that already includes the current bar's own
high/low is tautological — of course the bar "broke out" of a range that
was just stretched by that very bar. So each bar's signal check reads the
channel's value *before* this bar is folded in, and only then updates it
for next time.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import ROUND_DOWN, Decimal
from pathlib import Path
from typing import Optional

from nautilus_trader.indicators.volatility import AverageTrueRange, DonchianChannel
from nautilus_trader.model.data import Bar
from nautilus_trader.model.enums import OrderType
from nautilus_trader.model.identifiers import Venue
from nautilus_trader.model.instruments import Instrument
from nautilus_trader.model.position import Position
from nautilus_trader.trading.strategy import Strategy

from agentic.fallback import FallbackRuleEngine
from core.enums import AgentStatus, Side
from core.types import AccountSnapshot, TradeIntent
from database.db_manager import DatabaseManager
from nautilus_integration.adapters import build_bracket_order, position_to_snapshot
from nautilus_integration.trend_config import DonchianStrategyConfig
from observability.audit_log import AuditLog
from risk.circuit_breaker import CircuitBreaker
from risk.engine import RiskEngine
from risk.event_calendar import EventFlag, EventRiskGate, next_business_day
from risk.limits import RiskLimits
from risk.notional_limits import NotionalCapConfig, check_notional_caps, cluster_of, position_notional
from signals.trend_following import DonchianParams, evaluate_entry, evaluate_exit


class DonchianTrendStrategy(Strategy):
    """Donchian breakout trend-following strategy — see module docstring."""

    def __init__(self, config: DonchianStrategyConfig) -> None:
        super().__init__(config)

        self.instrument: Optional[Instrument] = None
        self.entry_channel: Optional[DonchianChannel] = None
        self.exit_channel: Optional[DonchianChannel] = None
        self.atr: Optional[AverageTrueRange] = None

        self.donchian_params: Optional[DonchianParams] = None
        self.risk_engine: Optional[RiskEngine] = None
        self.circuit_breaker: Optional[CircuitBreaker] = None
        self.audit_log: Optional[AuditLog] = None
        self.fallback_engine: Optional[FallbackRuleEngine] = None
        self.event_gate: Optional[EventRiskGate] = None
        self._prev_close: Optional[float] = None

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

        self.entry_channel = DonchianChannel(period=self.config.entry_period)
        self.exit_channel = DonchianChannel(period=self.config.exit_period)
        self.atr = AverageTrueRange(period=self.config.atr_period)
        # ATR auto-registers fine (a stop-distance measure has no
        # lookahead problem); the two Donchian channels are updated
        # manually in on_bar, deliberately not registered here.
        self.register_indicator_for_bars(self.config.bar_type, self.atr)

        self.donchian_params = DonchianParams(
            strategy_id=self.config.strategy_label,
            entry_period=self.config.entry_period,
            exit_period=self.config.exit_period,
            atr_stop_multiplier=Decimal(str(self.config.atr_stop_multiplier)),
            backstop_reward_multiple=Decimal(str(self.config.backstop_reward_multiple)),
            risk_pct=Decimal(str(self.config.risk_pct)),
            max_position_size_pct=Decimal(str(self.config.max_position_size_pct)),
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
            ENFORCE_TRADING_HOURS=self.config.enforce_trading_hours,
        )
        self.risk_engine = RiskEngine(risk_limits)

        self.circuit_breaker = CircuitBreaker(
            state_file=Path(self.config.circuit_breaker_state_path),
            max_consecutive_losses=self.config.max_consecutive_losses,
            max_losses_in_10=self.config.max_losses_in_10,
        )

        self.notional_cap_config = NotionalCapConfig(
            gross_leverage_cap=self.config.gross_leverage_cap,
            cluster_leverage_cap=self.config.cluster_leverage_cap,
        )
        self._cluster = cluster_of(self.config.order_id_tag)

        db_manager = DatabaseManager(db_path=self.config.audit_db_path)
        self.audit_log = AuditLog(db_manager)

        if self.config.fallback_engine_enabled:
            # Phase 5 stage 2 — see DonchianStrategyConfig.fallback_engine_enabled.
            self.fallback_engine = FallbackRuleEngine()
            self.log.info("Fallback rule engine ENABLED (Phase 5 stage 2): its verdicts are enforced")

        if self.config.event_gate_mode != "off":
            self.event_gate = EventRiskGate(
                mode=self.config.event_gate_mode,
                gap_threshold_atr=self.config.event_gap_threshold_atr,
            )
            self.log.info(f"Event-risk gate ENABLED in {self.config.event_gate_mode} mode")

        self.subscribe_bars(self.config.bar_type)

    def on_stop(self) -> None:
        self.unsubscribe_bars(self.config.bar_type)

    # ------------------------------------------------------------------
    # Decision pipeline
    # ------------------------------------------------------------------

    def on_bar(self, bar: Bar) -> None:
        # Capture channel state *before* this bar folds in, so the
        # breakout check below can't be tautological. Applies even while
        # not yet initialized / while halted, so the channels stay
        # correctly warmed up regardless of trading state.
        entry_upper_prev = self.entry_channel.upper if self.entry_channel.initialized else None
        entry_lower_prev = self.entry_channel.lower if self.entry_channel.initialized else None
        exit_upper_prev = self.exit_channel.upper if self.exit_channel.initialized else None
        exit_lower_prev = self.exit_channel.lower if self.exit_channel.initialized else None

        ready = self.atr.initialized and self.entry_channel.initialized and self.exit_channel.initialized
        halted = self.config.circuit_breaker_enabled and self.circuit_breaker.should_halt()

        if ready and not halted:
            self._roll_pnl_windows_if_needed(bar)
            self._process_signal(bar, entry_upper_prev, entry_lower_prev, exit_upper_prev, exit_lower_prev)
        elif halted:
            # Circuit breaker tripped (possibly by another instrument in
            # a shared-state portfolio setup, not necessarily this one —
            # see nautilus_integration/risk_actor.py). No new signals, and
            # any still-resting entry/bracket orders on this instrument
            # get pulled too; already-open positions keep their protective
            # stop/take-profit (those are separate child orders, not
            # cancelled here) rather than being force-flattened.
            entry_orders = self._resting_entry_orders()
            if entry_orders:
                self.log.warning(f"Circuit breaker halted — cancelling {len(entry_orders)} resting entry order(s)")
                self.cancel_orders(entry_orders)
            # A halt stops NEW risk only: the trailing channel exit of an
            # open position keeps working.
            position = self._current_position()
            if position is not None and position.signed_qty != 0:
                self._exit_on_channel_breach(bar, position, exit_upper_prev, exit_lower_prev)

        self.entry_channel.update_raw(float(bar.high), float(bar.low))
        self.exit_channel.update_raw(float(bar.high), float(bar.low))
        self._prev_close = float(bar.close)

    def _exit_on_channel_breach(
        self, bar: Bar, position: Position, exit_upper_prev: Optional[float], exit_lower_prev: Optional[float]
    ) -> None:
        side = Side.LONG if position.signed_qty > 0 else Side.SHORT
        features = {
            "high": float(bar.high),
            "low": float(bar.low),
            "exit_upper_prev": exit_upper_prev,
            "exit_lower_prev": exit_lower_prev,
        }
        if evaluate_exit(features, side):
            self.log.info(f"Exit-channel breach — closing {side.value} {self.instrument.id} position")
            self.cancel_all_orders(self.instrument.id)
            self.close_position(position)

    def on_order_rejected(self, event) -> None:
        """A position must never run without its stop. The venue refuses a
        stop that price has already passed (an entry filled in a move that
        went straight on through the stop), and drops the take-profit with
        it — so get out at the market, as the stop would have."""
        order = self.cache.order(event.client_order_id)
        if order is None or not order.tags or "STOP_LOSS" not in order.tags:
            return
        position = self._current_position()
        if position is None or position.signed_qty == 0:
            return      # the entry itself was refused
        if any(o.tags and "STOP_LOSS" in o.tags for o in self.cache.orders_open(
                instrument_id=self.instrument.id, strategy_id=self.id)):
            return
        self.log.error(f"Stop loss rejected ({event.reason}) — closing {self.instrument.id} position")
        self.cancel_all_orders(self.instrument.id)
        self.close_position(position)

    def _resting_entry_orders(self) -> list:
        open_orders = self.cache.orders_open(instrument_id=self.instrument.id, strategy_id=self.id)
        return [o for o in open_orders if o.tags and "ENTRY" in o.tags]

    def _process_signal(
        self,
        bar: Bar,
        entry_upper_prev: Optional[float],
        entry_lower_prev: Optional[float],
        exit_upper_prev: Optional[float],
        exit_lower_prev: Optional[float],
    ) -> None:
        account = self._account_snapshot()
        if account is None:
            return
        position = self._current_position()
        bar_time = datetime.fromtimestamp(bar.ts_event / 1e9, tz=timezone.utc)

        if position is not None and position.signed_qty != 0:
            self._exit_on_channel_breach(bar, position, exit_upper_prev, exit_lower_prev)
            return

        current_qty = Decimal(0)
        features = {
            "instrument_id": str(self.instrument.id),
            "timeframe": self.config.timeframe,
            "price": Decimal(str(bar.close)),
            "high": Decimal(str(bar.high)),
            "low": Decimal(str(bar.low)),
            "entry_upper_prev": Decimal(str(entry_upper_prev)) if entry_upper_prev is not None else None,
            "entry_lower_prev": Decimal(str(entry_lower_prev)) if entry_lower_prev is not None else None,
            "atr": Decimal(str(self.atr.value)) if self.atr.initialized else None,
            "current_position_qty": current_qty,
            "account_equity": account.equity,
            "contract_multiplier": Decimal(str(self.config.contract_multiplier)),
            "tick_size": Decimal(str(self.instrument.price_increment)),
            "generated_at": bar_time,
        }

        intent, rejection_reason = evaluate_entry(features, self.donchian_params)
        if intent is None:
            if rejection_reason is not None:
                # A breakout genuinely fired but was rejected before
                # becoming a trade — must not be silent, in live trading
                # this is indistinguishable from "no signal" otherwise.
                self.log.warning(f"Signal rejected: {rejection_reason} [{self.instrument.id}]")
                self.audit_log.record_fallback_event(
                    reason=rejection_reason,
                    detail=f"price={features['price']} atr={features['atr']}",
                    instrument_id=str(self.instrument.id),
                )
            return

        if self.event_gate is not None and self._event_gate_blocks(bar, bar_time):
            return

        multiplier = Decimal(str(self.config.contract_multiplier))
        pre_verdict = self.risk_engine.check(intent, account, current_time=bar_time, contract_multiplier=multiplier)
        self.audit_log.record_risk_verdict(intent, pre_verdict, stage="PRE")
        if not pre_verdict.approved:
            self.log.info(f"PRE risk check rejected [{self.instrument.id}]: {pre_verdict.reason}")
            return
        intent = intent.with_qty(pre_verdict.approved_qty)

        if self.fallback_engine is not None:
            intent = self._run_fallback_review(intent, account)
            if intent is None:
                return

        post_verdict = self.risk_engine.check(intent, account, current_time=bar_time, contract_multiplier=multiplier)
        self.audit_log.record_risk_verdict(intent, post_verdict, stage="POST")
        if not post_verdict.approved:
            self.log.warning(f"POST risk check rejected [{self.instrument.id}]: {post_verdict.reason}")
            return

        notional_rejection = self._check_notional_caps(intent, self._portfolio_equity())
        if notional_rejection is not None:
            self.log.warning(f"Signal rejected: {notional_rejection} [{self.instrument.id}]")
            self.audit_log.record_fallback_event(
                reason=notional_rejection,
                detail=f"requested_qty={intent.requested_qty} entry_price={intent.entry_price} cluster={self._cluster}",
                instrument_id=str(self.instrument.id),
            )
            return

        margin_rejection = self._check_margin_utilization(account)
        if margin_rejection is not None:
            self.log.warning(f"Signal rejected: {margin_rejection} [{self.instrument.id}]")
            self.audit_log.record_fallback_event(
                reason=margin_rejection,
                detail=f"margin_used={account.margin_used} equity={account.equity}",
                instrument_id=str(self.instrument.id),
            )
            return

        # One entry at a time: a breakout order from an earlier bar that is
        # still waiting is replaced, not joined, by the new one. Otherwise
        # each new high adds an order and one pullback fills them all.
        resting = self._resting_entry_orders()
        if resting:
            self.log.info(f"Replacing {len(resting)} resting entry order(s) on {self.instrument.id}")
            self.cancel_orders(resting)

        order_list = build_bracket_order(
            self.order_factory, self.instrument, intent,
            entry_order_type=OrderType.MARKET_IF_TOUCHED,
        )
        self.submit_order_list(order_list)
        self.log.info(
            f"Submitted breakout bracket: {intent.side.value} {intent.requested_qty} "
            f"{intent.instrument_id} @ {intent.entry_price} "
            f"(SL {intent.stop_loss}, backstop TP {intent.take_profit})"
        )

    def _event_flags(self, bar: Bar, bar_time: datetime) -> list[EventFlag]:
        """Flags for the session the entry order would execute in — the
        order is submitted after this bar closes, so FOMC/custom events
        are looked up for the NEXT business day; the gap check reads this
        bar's own open against the previous close."""
        expiry = None
        expiration_ns = getattr(self.instrument, "expiration_ns", None)
        if expiration_ns:
            expiry_dt = datetime.fromtimestamp(expiration_ns / 1e9, tz=timezone.utc)
            # The backtest's synthetic continuous instrument expires in
            # 2099 by construction — not a real contract expiry.
            if expiry_dt.year < 2090:
                expiry = expiry_dt.date()
        return self.event_gate.flags(
            self.config.order_id_tag or str(self.instrument.id.symbol),
            next_business_day(bar_time.date()),
            expiry=expiry,
            open_=float(bar.open),
            prev_close=self._prev_close,
            atr=float(self.atr.value) if self.atr.initialized else None,
        )

    def _event_gate_blocks(self, bar: Bar, bar_time: datetime) -> bool:
        flags = self._event_flags(bar, bar_time)
        if not flags:
            return False
        detail = "; ".join(f.as_text() for f in flags)
        blocked = self.event_gate.blocking(flags)
        self.audit_log.record_fallback_event(
            reason="REJECTED_EVENT_RISK" if blocked else "EVENT_RISK_SHADOW",
            detail=detail,
            instrument_id=str(self.instrument.id),
        )
        if blocked:
            self.log.warning(f"Signal rejected: REJECTED_EVENT_RISK [{self.instrument.id}] ({detail})")
        else:
            self.log.info(f"Event risk flagged (shadow, not blocking) [{self.instrument.id}]: {detail}")
        return blocked

    def _run_fallback_review(
        self, intent: TradeIntent, account: AccountSnapshot
    ) -> Optional[TradeIntent]:
        """Phase 5 stage 2: run the deterministic fallback rule engine on
        an intent that already passed the PRE risk check, and ENFORCE its
        verdict (unlike AgenticStrategy's REVIEW_ONLY mode — stage 2 is
        exactly "fallback rule engine ON", per the migration plan). No
        market_state feed here (no VIX subscription on this runner), so
        the engine's VIX gate stays at its neutral default; the PnL,
        position-count and duplicate-position rules are all live."""
        context = {
            "daily_pnl": float(account.daily_pnl),
            "weekly_pnl": float(account.weekly_pnl),
            "account_equity": float(account.equity),
            "current_positions": {
                iid: {"qty": float(p.qty), "avg_price": float(p.avg_price)}
                for iid, p in account.positions.items()
            },
            "market_regime": "unknown",
        }
        verdict = self.fallback_engine.decide(intent, context, market_state=None)
        self.audit_log.record_agent_decision(intent, verdict)

        if verdict.status == AgentStatus.REJECT:
            self.log.warning(f"Fallback rule engine REJECT [{intent.instrument_id}]: {verdict.reasoning}")
            return None
        if verdict.status == AgentStatus.DOWNGRADE:
            new_qty = (intent.requested_qty * Decimal(str(verdict.size_multiplier))).quantize(
                Decimal("1"), rounding=ROUND_DOWN
            )
            new_qty = max(Decimal(1), new_qty)
            self.log.warning(
                f"Fallback rule engine DOWNGRADE: {intent.requested_qty} -> {new_qty} ({verdict.reasoning})"
            )
            return intent.with_qty(new_qty)
        return intent

    # ------------------------------------------------------------------
    # Nautilus state -> core types (mirrors AgenticStrategy)
    # ------------------------------------------------------------------

    def _portfolio_equity(self) -> Decimal:
        """Sum of every account's equity in the cache, not just this
        instrument's own venue. Needed because the notional cap's
        numerator (self.cache.positions_open(), no filter) is already
        portfolio-wide across every venue — comparing that against a
        single venue's equity would make the cap far tighter than
        intended whenever venues are split (e.g. the sandbox's one
        SandboxExecutionClient per real exchange): with N roughly-equal
        venues, a 4x gross_leverage_cap would effectively bind at
        ~4/N x. self.cache.accounts() enumerates every registered
        account regardless of venue (found by inspecting the installed
        nautilus_trader — the same class of check that caught
        Cache.currency() not existing)."""
        total = Decimal(0)
        for account in self.cache.accounts():
            # Normalized into the instrument's quote currency (live FX
            # rate when the account is denominated differently) so the
            # sum never mixes currencies — an EUR account's balance
            # added as-if-USD would overstate equity by the EUR/USD
            # rate. Fail-closed per account: unconvertible balances are
            # excluded (understating equity tightens the caps, never
            # loosens them).
            balance = self._balance_in_quote_currency(account, "total")
            if balance is None:
                self.log.warning(
                    f"Account {account.id} excluded from portfolio equity — see preceding warning"
                )
                continue
            total += balance
        return total

    def _check_notional_caps(self, intent, equity: Decimal) -> Optional[str]:
        """Portfolio-wide gross and cluster notional, from ALL open
        positions across every strategy sharing this Trader's cache
        (self.cache.positions_open() with no filter — the same
        portfolio-wide convention nautilus_integration/risk_actor.py
        already uses for positions_closed()), not just this
        instrument's own — ``equity`` must be portfolio-wide too (see
        ``_portfolio_equity()``), not one venue's account. See
        risk/notional_limits.py."""
        gross_notional = Decimal(0)
        cluster_notional = Decimal(0)
        for position in self.cache.positions_open():
            notional = position_notional(position.quantity, position.avg_px_open, position.multiplier)
            gross_notional += notional
            # Cluster from the position's order_id_tag (encoded as the
            # suffix of strategy_id, e.g. "DonchianTrendStrategy-6E" ->
            # "6E"), NOT from position.instrument_id's own symbol: for
            # the 6 currency futures, IB's real contract.symbol ("EUR"
            # etc) differs from our canonical root ("6E", the only key
            # CLUSTERS actually uses) — deriving cluster from the traded
            # instrument's symbol would silently return None for every
            # position in those 6 markets, permanently exempting them
            # from the cluster cap.
            root = str(position.strategy_id).rsplit("-", 1)[-1]
            position_cluster = cluster_of(root)
            if position_cluster is None:
                self.log.warning(f"Position {position.id} (root={root}) has no known cluster — excluded from cluster cap accounting")
            elif self._cluster is not None and position_cluster == self._cluster:
                cluster_notional += notional

        # Use the instrument's own multiplier — the same source
        # position.multiplier reflects once the position is open — so a
        # config.contract_multiplier that drifts from the instrument
        # can't make the pre-trade cap disagree with post-trade
        # accounting above.
        new_notional = position_notional(
            intent.requested_qty, intent.entry_price, Decimal(str(self.instrument.multiplier))
        )
        return check_notional_caps(
            existing_gross_notional=gross_notional,
            existing_cluster_notional=cluster_notional,
            new_position_notional=new_notional,
            equity=equity,
            cluster=self._cluster,
            config=self.notional_cap_config,
        )

    def _check_margin_utilization(self, account: AccountSnapshot) -> Optional[str]:
        """Real, broker-reported margin utilization
        (account.margin_used / account.equity — mapped in
        _account_snapshot() from account.balance_locked()) — see
        DonchianStrategyConfig.margin_utilization_cap for why this is a
        separate gate from the structural notional cap, AND for why
        it's inert through backtest AND sandbox both, only becoming
        live/functional with the real IB execution client (Phase 5)."""
        if account.equity <= 0:
            return "REJECTED_MARGIN_UTILIZATION"
        utilization = account.margin_used / account.equity
        if utilization > Decimal(str(self.config.margin_utilization_cap)):
            return "REJECTED_MARGIN_UTILIZATION"
        return None

    def _current_position(self) -> Optional[Position]:
        positions = self.cache.positions_open(instrument_id=self.instrument.id, strategy_id=self.id)
        return positions[0] if positions else None

    def _account_venue(self) -> Venue:
        """Venue the account is registered under — the instrument's own
        venue unless config.account_venue overrides it (live/paper IB:
        one account under INTERACTIVE_BROKERS, instruments under their
        real venues — see DonchianStrategyConfig.account_venue)."""
        if self.config.account_venue:
            return Venue(self.config.account_venue)
        return self.config.instrument_id.venue

    def _balance_in_quote_currency(self, account, kind: str) -> Optional[Decimal]:
        """Account balance (total/free/locked) in the INSTRUMENT's quote
        currency, converting from the account's base currency via a live
        cached FX rate when they differ (live IB: EUR-denominated paper
        account vs USD-quoted CME futures). Fail-closed: returns None —
        skip the bar, don't trade on a wrong-currency equity figure —
        when neither a direct balance nor a conversion rate exists."""
        currency = self.instrument.quote_currency
        getter = getattr(account, f"balance_{kind}")
        direct = getter(currency)
        if direct is not None:
            return direct.as_decimal()

        # Live IB registers the account with base_currency=None and one
        # AccountBalance per actual currency held (observed: a single
        # EUR balance on the paper account) — so convert and sum every
        # held currency rather than relying on account.base_currency.
        held = [c for c in account.currencies() if getter(c) is not None]
        if not held:
            self.log.warning(f"No balances at all on account {account.id} — skipping this bar")
            return None
        total = Decimal(0)
        for held_currency in held:
            balance = getter(held_currency)
            if held_currency == currency:
                total += balance.as_decimal()
                continue
            xrate = self.cache.get_xrate(Venue(self.config.fx_venue), held_currency, currency)
            if not xrate:
                self.log.warning(
                    f"Account {account.id} holds {held_currency} but no {held_currency}/{currency} "
                    f"rate cached from {self.config.fx_venue} yet (FX quote subscription warming "
                    f"up?) — skipping this bar"
                )
                return None
            total += balance.as_decimal() * Decimal(str(xrate))
        return total

    def _account_snapshot(self) -> Optional[AccountSnapshot]:
        venue = self._account_venue()
        account = self.portfolio.account(venue)
        if account is None:
            self.log.warning(f"No account registered for venue {venue} yet — skipping this bar")
            return None

        equity = self._balance_in_quote_currency(account, "total")
        cash = self._balance_in_quote_currency(account, "free")
        margin_used = self._balance_in_quote_currency(account, "locked")
        if equity is None or cash is None or margin_used is None:
            return None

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

        venue = self._account_venue()
        account = self.portfolio.account(venue)
        if account is None:
            return
        current_equity = self._balance_in_quote_currency(account, "total")
        if current_equity is None:
            return

        if self._current_trading_day != trading_day:
            self._current_trading_day = trading_day
            self._day_start_equity = current_equity

        if self._current_trading_week != trading_week:
            self._current_trading_week = trading_week
            self._week_start_equity = current_equity
