"""Paper trading entry point (migration plan Phase 5): real IB paper
account, REAL order flow — ``InteractiveBrokersExecutionClient`` doing
actual submissions to TWS/IB Gateway (paper port 7497), not the
sandbox's simulated fills.

Derived from runners/run_sandbox.py (Phase 4), which resolved the hard
integration questions against a live Gateway (CONTFUT resolution, real
venue identities, factory-name partitioning). What changes here:

1. **One real account instead of per-venue simulated accounts.** The IB
   execution client registers the single paper account as
   "IB-DUP126126", and Nautilus indexes accounts by the AccountId issuer
   — so account lookups use ``ACCOUNT_VENUE`` ("IB"), NOT IB_VENUE, while
   instruments keep their real venues (NYMEX/COMEX/CBOT/CME). Every
   strategy gets ``account_venue="IB"`` (see
   DonchianStrategyConfig.account_venue) and the RiskActor watches that
   single venue — no capital splitting, no REFERENCE_NOTIONAL_USD.
2. **Order routing.** The exec client is registered with
   ``RoutingConfig(default=True)`` so orders for any instrument venue
   route to IB.
3. **Reconciliation ON** (LiveExecEngineConfig) — a Phase 5 exit
   criterion is zero reconciliation mismatches; it must run from day 1.
4. **The margin_utilization_cap gate goes live here for the first
   time** (inert through backtest AND sandbox — see trend_config.py):
   the real IB AccountState's locked balance now feeds it.

Phase 5 rollout stages (migration plan §Fázis 5) — each stage needs
3-5 days of observation before moving to the next:

  1. signal + hard risk only, agent OFF        <- THIS RUNNER (default)
  2. fallback rule engine ON
  3. agent in review mode (logged, no effect)
  4. agent active, DOWNGRADE enabled
  5. agent active, REJECT enabled

--stage accepts 1 and 2. Stage 2 turns on the deterministic fallback
rule engine (agentic/fallback.py) inside ``DonchianTrendStrategy`` —
see DonchianStrategyConfig.fallback_engine_enabled. Stages 3-5 require
the LLM reviewer pipeline (agentic/reviewer.py + RAG), which is wired
into ``AgenticStrategy`` (mean reversion) but NOT yet into
``DonchianTrendStrategy`` — this runner refuses to pretend otherwise.

Usage:
    # First run: 3 liquid markets, watched, against a PAPER Gateway
    python runners/run_paper.py --symbols CL GC ZN

    # Full 26-market set once the first run is clean
    python runners/run_paper.py

Kill switch: Ctrl+C stops the node (node.dispose() cancels working
orders); for a hands-off halt, set manual_override in the shared
circuit-breaker state file — every strategy checks it on the next bar.
Both must be exercised as part of the Phase 5 exit criteria.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from loguru import logger
from nautilus_trader.adapters.interactive_brokers.common import IB_VENUE, IBContract
from nautilus_trader.adapters.interactive_brokers.config import (
    InteractiveBrokersDataClientConfig,
    InteractiveBrokersExecClientConfig,
    InteractiveBrokersInstrumentProviderConfig,
)
from nautilus_trader.adapters.interactive_brokers.factories import (
    InteractiveBrokersLiveDataClientFactory,
    InteractiveBrokersLiveExecClientFactory,
)
from nautilus_trader.common.actor import Actor
from nautilus_trader.common.config import ActorConfig
from nautilus_trader.config import LiveExecEngineConfig, LoggingConfig, RoutingConfig, TradingNodeConfig
from nautilus_trader.live.node import TradingNode
from nautilus_trader.model.data import BarType
from nautilus_trader.model.identifiers import InstrumentId, Symbol, Venue

from monitoring.heartbeat import PortfolioHeartbeat, PortfolioHeartbeatConfig
from nautilus_integration.risk_actor import RiskActor, RiskActorConfig
from nautilus_integration.trend_config import DonchianStrategyConfig
from nautilus_integration.trend_strategy import DonchianTrendStrategy
from orchestrator.config import Config
from runners.backfill_futures_continuous import FUTURES_SPECS
from runners.run_sandbox import IB_CONTRACT_MAP

DEFAULT_SYMBOLS = list(IB_CONTRACT_MAP.keys())

PAPER_PORT = 7497  # TWS paper; live is 7496 — refuse the latter, see main()

# The DUP126126 paper account is EUR-denominated: every balance-reading
# code path (strategy _account_snapshot / _portfolio_equity, RiskActor
# _check_drawdown) converts EUR->USD via Cache.get_xrate, which only
# works if FX quotes are actually flowing into the cache. This actor is
# that feed: it subscribes IDEALPRO FX quote ticks and does nothing
# else. Without it the conversions fail closed (no trading, drawdown
# check skipped) — safe, but a dead paper run.
FX_INSTRUMENT_IDS = ["EUR/USD.IDEALPRO"]

# Venue used for ACCOUNT lookups. NOT IB_VENUE: Nautilus indexes accounts
# by the issuer part of the AccountId, and the IB exec client registers
# the paper account as "IB-DUP126126" -> issuer "IB". Looking it up under
# IB_VENUE ("INTERACTIVE_BROKERS") returned None forever, which the
# fail-closed paths then reported as "no account" (verified in the live
# log: "no account registered for venue=INTERACTIVE_BROKERS" while
# AccountState events for IB-DUP126126 kept arriving). Instruments still
# use their real venues (NYMEX/COMEX/CBOT).
ACCOUNT_VENUE = Venue("IB")


class FxRateSubscriberConfig(ActorConfig, frozen=True):
    instrument_ids: list[str]


class FxRateSubscriber(Actor):
    def on_start(self) -> None:
        for iid in self.config.instrument_ids:
            self.subscribe_quote_ticks(InstrumentId.from_str(iid))
            self.log.info(f"Subscribed FX quotes: {iid} (feeds Cache.get_xrate for EUR->USD conversion)")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Phase 5 paper trading: real IB paper account, real order flow")
    parser.add_argument("--symbols", nargs="+", default=DEFAULT_SYMBOLS)
    parser.add_argument(
        "--stage", type=int, default=1, choices=[1, 2],
        help="Phase 5 rollout stage (migration plan §Fázis 5). 1 = signal + hard "
        "risk only; 2 = fallback rule engine ON (deterministic playbook rules, "
        "verdicts enforced). Stages 3-5 require the LLM reviewer pipeline in "
        "DonchianTrendStrategy — not wired yet, see module docstring.",
    )
    parser.add_argument("--entry-period", type=int, default=55, help="Pre-registered: don't change without a new pre-registration")
    parser.add_argument("--exit-period", type=int, default=20)
    parser.add_argument(
        "--account-id", default=None,
        help="IB paper account id (e.g. DU1234567). Defaults to $env:IB_ACCOUNT_ID. "
        "Required so orders can't accidentally go to a different account logged "
        "into the same Gateway.",
    )
    parser.add_argument(
        "--shared-circuit-breaker-path", default="./data/paper_portfolio_circuit_breaker_state.json",
        help="Every strategy instance AND the RiskActor point at this same file — "
        "deliberately distinct from the sandbox default so a concurrent sandbox "
        "run can't halt (or unhalt) the paper run.",
    )
    parser.add_argument("--audit-db", default="./data/paper_audit/paper.db")
    parser.add_argument("--heartbeat-path", default="./data/paper_heartbeat.json")
    parser.add_argument("--equity-history-path", default="./data/paper_equity_history.jsonl")
    parser.add_argument("--gross-leverage-cap", type=float, default=4.0)
    parser.add_argument("--cluster-leverage-cap", type=float, default=2.0)
    parser.add_argument("--margin-utilization-cap", type=float, default=0.5)
    parser.add_argument("--drawdown-limit-pct", type=float, default=15.0)
    parser.add_argument(
        "--event-gate", choices=["off", "shadow", "enforce"], default="shadow",
        help="Event-risk gate (risk/event_calendar.py). shadow = audit-log FOMC/roll/gap/custom "
        "flags without blocking (default: its effect on this strategy is unproven); enforce = "
        "HIGH flags block new entries.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    ib_config = Config.load_from_file().ib

    account_id = args.account_id or os.environ.get("IB_ACCOUNT_ID")
    if not account_id:
        logger.error("No IB account id: pass --account-id or set IB_ACCOUNT_ID (paper accounts look like DU1234567)")
        return 1
    if not account_id.upper().startswith("D"):
        # IB paper accounts are DU/DF-prefixed; real ones start with U.
        logger.error(f"Account id doesn't look like a PAPER account — Phase 5 is paper-only. Refusing to start.")
        return 1
    if ib_config.port != PAPER_PORT:
        logger.error(
            f"config.yaml ib.port={ib_config.port}, but Phase 5 is paper-only: "
            f"refusing any port other than {PAPER_PORT} (TWS paper). Live rollout is Phase 6, "
            f"with its own entry criteria."
        )
        return 1

    Path(args.audit_db).parent.mkdir(parents=True, exist_ok=True)
    Path(args.heartbeat_path).parent.mkdir(parents=True, exist_ok=True)
    Path(args.shared_circuit_breaker_path).parent.mkdir(parents=True, exist_ok=True)

    load_contracts = set()
    for symbol_root in args.symbols:
        if symbol_root not in IB_CONTRACT_MAP:
            logger.warning(f"No IB contract mapping for {symbol_root} — skipping")
            continue
        ib_symbol, ib_exchange = IB_CONTRACT_MAP[symbol_root]
        # secType must be CONTFUT, not FUT — see run_sandbox.py "RESOLVED" section.
        load_contracts.add(IBContract(secType="CONTFUT", symbol=ib_symbol, exchange=ib_exchange, build_futures_chain=True))

    # EUR/USD spot for the EUR-account -> USD balance conversion (see
    # FxRateSubscriber above). build_futures_chain must be explicitly
    # False: the provider-level default below is True and chains make
    # no sense for CASH.
    load_contracts.add(IBContract(secType="CASH", symbol="EUR", currency="USD", exchange="IDEALPRO", build_futures_chain=False))

    instrument_provider = InteractiveBrokersInstrumentProviderConfig(
        load_contracts=frozenset(load_contracts),
        # Deliberately NOT set provider-wide: a provider-level True
        # forces chain building for EVERY contract including the CASH
        # EUR/USD one (providers.py get_contract_details), which hangs
        # and times out the connect. The CONTFUT contracts carry their
        # own build_futures_chain=True, which is sufficient.
        build_futures_chain=False,
        min_expiry_days=1,
        max_expiry_days=90,
    )

    node_config = TradingNodeConfig(
        trader_id="PAPER-001",
        logging=LoggingConfig(log_level="INFO"),
        # Phase 5 exit criterion: zero reconciliation mismatches — so
        # reconciliation must be on from the first run, not added later.
        exec_engine=LiveExecEngineConfig(
            reconciliation=True,
            reconciliation_lookback_mins=1440,
        ),
        data_clients={
            "IB": InteractiveBrokersDataClientConfig(
                ibg_host=ib_config.host,
                ibg_port=ib_config.port,
                ibg_client_id=ib_config.client_id,
                instrument_provider=instrument_provider,
            ),
        },
        exec_clients={
            "IB": InteractiveBrokersExecClientConfig(
                ibg_host=ib_config.host,
                ibg_port=ib_config.port,
                # Distinct client id: TWS allows one connection per id,
                # and the data client above already holds ib_config.client_id.
                ibg_client_id=ib_config.client_id + 1,
                account_id=account_id,
                instrument_provider=instrument_provider,
                # Instruments live under their real venues (NYMEX/COMEX/
                # CBOT/CME) but every order goes to this one client.
                routing=RoutingConfig(default=True),
            ),
        },
    )

    node = TradingNode(config=node_config)
    node.add_data_client_factory("IB", InteractiveBrokersLiveDataClientFactory)
    node.add_exec_client_factory("IB", InteractiveBrokersLiveExecClientFactory)

    bar_type_strs = []
    for symbol_root in args.symbols:
        if symbol_root not in IB_CONTRACT_MAP:
            continue
        ib_symbol, ib_exchange = IB_CONTRACT_MAP[symbol_root]
        spec = FUTURES_SPECS.get(symbol_root)
        contract_multiplier = spec.multiplier if spec else 100.0

        # Real IB symbol + real venue, same identity the sandbox runs
        # verified against the Gateway — see run_sandbox.py.
        instrument_id = InstrumentId(Symbol(ib_symbol), Venue(ib_exchange))
        bar_type = BarType.from_str(f"{instrument_id}-1-DAY-LAST-EXTERNAL")
        bar_type_strs.append(str(bar_type))

        strategy_config = DonchianStrategyConfig(
            instrument_id=instrument_id,
            bar_type=bar_type,
            contract_multiplier=contract_multiplier,
            entry_period=args.entry_period,
            exit_period=args.exit_period,
            order_id_tag=symbol_root,
            circuit_breaker_enabled=True,
            circuit_breaker_state_path=args.shared_circuit_breaker_path,
            # One shared audit DB for the whole run (not one per symbol):
            # the dashboard needs portfolio-level aggregates, and
            # per-symbol files made every cross-market question a manual
            # join. Safe under WAL — see database/db_manager.py.
            audit_db_path=args.audit_db,
            gross_leverage_cap=args.gross_leverage_cap,
            cluster_leverage_cap=args.cluster_leverage_cap,
            margin_utilization_cap=args.margin_utilization_cap,
            fallback_engine_enabled=args.stage >= 2,
            event_gate_mode=args.event_gate,
            # The single real account lives under IB_VENUE, not the
            # instrument's venue — see DonchianStrategyConfig.account_venue.
            account_venue=str(ACCOUNT_VENUE),
        )
        node.trader.add_strategy(DonchianTrendStrategy(config=strategy_config))

    node.trader.add_actor(FxRateSubscriber(config=FxRateSubscriberConfig(
        instrument_ids=FX_INSTRUMENT_IDS,
    )))

    # Account/position state lives only in Nautilus's Cache, so the
    # dashboard process cannot see it — this actor writes it out.
    node.trader.add_actor(PortfolioHeartbeat(config=PortfolioHeartbeatConfig(
        path=args.heartbeat_path,
        venue=str(ACCOUNT_VENUE),
        stage=args.stage,
        circuit_breaker_state_path=args.shared_circuit_breaker_path,
        # Same bar types the strategies trade, so a dead feed shows up as
        # a stale "last bar" per market instead of silence.
        bar_types=bar_type_strs,
        gross_leverage_cap=args.gross_leverage_cap,
        margin_utilization_cap=args.margin_utilization_cap,
        drawdown_limit_pct=args.drawdown_limit_pct,
        history_path=args.equity_history_path,
    )))

    node.trader.add_actor(RiskActor(config=RiskActorConfig(
        bar_types=bar_type_strs,
        # One real account under IB's own venue — portfolio equity IS
        # this single account, unlike the sandbox's per-venue split.
        venues=[str(ACCOUNT_VENUE)],
        circuit_breaker_state_path=args.shared_circuit_breaker_path,
        drawdown_limit_pct=args.drawdown_limit_pct,
        balance_is_net_liquidation=True,
    )))

    stage_desc = {
        1: "signal + hard risk, agent OFF",
        2: "fallback rule engine ON (verdicts enforced)",
    }[args.stage]
    logger.info(
        f"Phase 5 paper trading, stage {args.stage} ({stage_desc}): "
        f"{len(bar_type_strs)} markets, account {account_id}, entry/exit={args.entry_period}/{args.exit_period}"
    )
    logger.info("Reconciliation is ON — watch startup logs for mismatches (Phase 5 exit criterion: zero)")

    node.build()
    try:
        node.run()
    finally:
        node.dispose()

    return 0


if __name__ == "__main__":
    sys.exit(main())
