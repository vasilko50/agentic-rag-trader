"""Sandbox entry point (migration plan Phase 4): real live IB market
data, simulated execution — Nautilus's ``SandboxExecutionClient`` paired
with a real ``InteractiveBrokersDataClient``.

WHAT THIS SCRIPT HAS NOT BEEN ABLE TO VERIFY, AND WHY:

This environment has no route to a running TWS/IB Gateway — everything
up to this file has been backtesting against historical data, with no
live broker in the loop. That means two things in here are structurally
sound (config shapes, wiring pattern) but *unverified against a real
connection*, and both need a first real run, watched, before trusting
this:

1. **IB contract symbols/exchanges for the 26 markets**
   (``IB_CONTRACT_MAP`` below). These are best-effort based on IB's
   usual conventions, not confirmed against your actual IB Gateway's
   contract database — IB's root symbols and exchange codes don't
   always match Databento's (used for backtesting) or even CME's own.
   Wrong entries will fail to resolve at ``on_start`` (visible
   immediately, not a silent risk) rather than trade something
   unintended, but expect to correct some of these on the first run.

2. **Data-to-execution routing.** The design assumes the Sandbox exec
   client's ``venue`` matches the venue IB resolves each instrument to,
   so data flows from the real IB connection into the *same* simulated
   matching engine that fills orders. This is the standard Nautilus
   pattern for this scenario, but this script's specific wiring has
   only been reviewed, not run.

Everything else — the strategy logic, risk engine, circuit breaker,
audit log, order construction — is the same code already validated in
runners/run_trend_portfolio_backtest.py.

Usage:
    python runners/run_sandbox.py
    python runners/run_sandbox.py --symbols CL GC ZN   # smaller first run

    # If a couple of weeks pass with zero trades, that's not informative
    # on its own (55/20 is meant to be infrequent) — the signal->order
    # path itself hasn't been exercised. Run a SEPARATE, parallel instance
    # with a much shorter window purely to force triggers and prove the
    # plumbing works; --entry-period/--exit-period already support this.
    # The production parameter stays 55/20 (docs/trend_following_25market_preregistration.md)
    # — this is a diagnostic run, not a proposal to change it there.
    python runners/run_sandbox.py --entry-period 20 --exit-period 10 --sandbox-venue SANDBOX-PLUMBING
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from decimal import Decimal

from loguru import logger
from nautilus_trader.adapters.interactive_brokers.common import IBContract
from nautilus_trader.adapters.interactive_brokers.config import (
    InteractiveBrokersDataClientConfig,
    InteractiveBrokersInstrumentProviderConfig,
)
from nautilus_trader.adapters.interactive_brokers.factories import InteractiveBrokersLiveDataClientFactory
from nautilus_trader.adapters.sandbox.config import SandboxExecutionClientConfig
from nautilus_trader.adapters.sandbox.factory import SandboxLiveExecClientFactory
from nautilus_trader.config import LoggingConfig, TradingNodeConfig
from nautilus_trader.live.node import TradingNode
from nautilus_trader.model.data import BarType
from nautilus_trader.model.identifiers import InstrumentId, Symbol, Venue

from nautilus_integration.risk_actor import RiskActor, RiskActorConfig
from nautilus_integration.trend_config import DonchianStrategyConfig
from nautilus_integration.trend_strategy import DonchianTrendStrategy
from orchestrator.config import Config
from runners.backfill_futures_continuous import FUTURES_SPECS

# Best-effort IB (symbol, exchange) per root — NOT verified against a
# live IB Gateway, see module docstring point 1. IB's `exchange` here is
# what its InstrumentProvider expects for contract resolution, which for
# most CME-family futures is the underlying exchange code
# (CME/NYMEX/CBOT/COMEX), not "SMART" (that's for equities).
IB_CONTRACT_MAP: dict[str, tuple[str, str]] = {
    "CL": ("CL", "NYMEX"), "NG": ("NG", "NYMEX"), "GC": ("GC", "COMEX"), "HG": ("HG", "COMEX"),
    "6E": ("EUR", "CME"), "6J": ("JPY", "CME"), "ZC": ("ZC", "CBOT"), "ZN": ("ZN", "CBOT"),
    "RB": ("RB", "NYMEX"), "HO": ("HO", "NYMEX"), "SI": ("SI", "COMEX"), "PL": ("PL", "NYMEX"),
    "ZS": ("ZS", "CBOT"), "ZW": ("ZW", "CBOT"), "ZM": ("ZM", "CBOT"), "LE": ("LE", "CME"),
    "ZB": ("ZB", "CBOT"), "ZF": ("ZF", "CBOT"), "ZT": ("ZT", "CBOT"), "6A": ("AUD", "CME"),
    "6B": ("GBP", "CME"), "6C": ("CAD", "CME"), "6S": ("CHF", "CME"), "RTY": ("RTY", "CME"),
    "YM": ("YM", "CBOT"), "NKD": ("NKD", "CME"),
}

DEFAULT_SYMBOLS = list(IB_CONTRACT_MAP.keys())


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Sandbox run: live IB data, simulated execution")
    parser.add_argument("--symbols", nargs="+", default=DEFAULT_SYMBOLS)
    parser.add_argument("--entry-period", type=int, default=55, help="Pre-registered: don't change without a new pre-registration")
    parser.add_argument("--exit-period", type=int, default=20)
    parser.add_argument("--initial-capital", type=float, default=1_000_000.0)
    parser.add_argument("--sandbox-venue", default="SANDBOX")
    parser.add_argument(
        "--shared-circuit-breaker-path", default="./data/sandbox_portfolio_circuit_breaker_state.json",
        help="Every strategy instance AND the RiskActor point at this same file — see nautilus_integration/risk_actor.py",
    )
    parser.add_argument("--audit-db-dir", default="./data/sandbox_audit")
    parser.add_argument(
        "--drawdown-limit-pct", type=float, default=15.0,
        help="Portfolio high-water-mark drawdown hard limit — decided in advance from the "
        "reconciled 26-market backtest's real equity curve (-51.85%% peak-to-trough), not a "
        "number to change mid-drawdown. See nautilus_integration/risk_actor.py.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    ib_config = Config.load_from_file().ib

    Path(args.audit_db_dir).mkdir(parents=True, exist_ok=True)
    Path(args.shared_circuit_breaker_path).parent.mkdir(parents=True, exist_ok=True)

    load_contracts = set()
    bar_type_strs = []
    for symbol_root in args.symbols:
        if symbol_root not in IB_CONTRACT_MAP:
            logger.warning(f"No IB contract mapping for {symbol_root} — skipping")
            continue
        ib_symbol, ib_exchange = IB_CONTRACT_MAP[symbol_root]
        load_contracts.add(IBContract(secType="FUT", symbol=ib_symbol, exchange=ib_exchange, build_futures_chain=True))

    data_clients = {
        "IB": InteractiveBrokersDataClientConfig(
            ibg_host=ib_config.host,
            ibg_port=ib_config.port,
            ibg_client_id=ib_config.client_id,
            instrument_provider=InteractiveBrokersInstrumentProviderConfig(
                load_contracts=frozenset(load_contracts),
                build_futures_chain=True,
                min_expiry_days=1,
                max_expiry_days=90,
            ),
        ),
    }

    exec_clients = {
        "SANDBOX": SandboxExecutionClientConfig(
            venue=args.sandbox_venue,
            starting_balances=[f"{args.initial_capital} USD"],
            base_currency="USD",
            account_type="MARGIN",
        ),
    }

    node_config = TradingNodeConfig(
        trader_id="SANDBOX-001",
        logging=LoggingConfig(log_level="INFO"),
        data_clients=data_clients,
        exec_clients=exec_clients,
    )

    node = TradingNode(config=node_config)
    node.add_data_client_factory("IB", InteractiveBrokersLiveDataClientFactory)
    node.add_exec_client_factory("SANDBOX", SandboxLiveExecClientFactory)

    for symbol_root in args.symbols:
        if symbol_root not in IB_CONTRACT_MAP:
            continue
        spec = FUTURES_SPECS.get(symbol_root)
        contract_multiplier = spec.multiplier if spec else 100.0

        # NOTE: instrument_id venue here must match what the IB
        # InstrumentProvider actually resolves each contract to at
        # startup (visible in the node's startup logs) — this is one of
        # the two unverified assumptions in the module docstring.
        instrument_id = InstrumentId(Symbol(symbol_root), Venue(args.sandbox_venue))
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
            audit_db_path=f"{args.audit_db_dir}/{symbol_root}.db",
        )
        node.trader.add_strategy(DonchianTrendStrategy(config=strategy_config))

    risk_actor_config = RiskActorConfig(
        bar_types=bar_type_strs,
        venue=args.sandbox_venue,
        circuit_breaker_state_path=args.shared_circuit_breaker_path,
        drawdown_limit_pct=args.drawdown_limit_pct,
    )
    node.trader.add_actor(RiskActor(config=risk_actor_config))

    logger.info(f"Sandbox starting: {len(args.symbols)} markets, entry/exit={args.entry_period}/{args.exit_period}")
    logger.info("Watch the startup logs for instrument resolution — this is the first live check of IB_CONTRACT_MAP")

    node.build()
    try:
        node.run()
    finally:
        node.dispose()

    return 0


if __name__ == "__main__":
    sys.exit(main())
