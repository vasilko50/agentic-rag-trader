"""Sandbox entry point (migration plan Phase 4): real live IB market
data, simulated execution — Nautilus's ``SandboxExecutionClient`` paired
with a real ``InteractiveBrokersDataClient``.

WHAT THIS SCRIPT HAS NOT BEEN ABLE TO VERIFY, AND WHY:

This environment has no route to a running TWS/IB Gateway — everything
up to this file has been backtesting against historical data, with no
live broker in the loop. One thing here is structurally sound (config
shape) but *unverified against a real connection* until a first watched
run:

1. **IB contract symbols/exchanges for the 26 markets**
   (``IB_CONTRACT_MAP`` below). These are best-effort based on IB's
   usual conventions, not confirmed against your actual IB Gateway's
   contract database — IB's root symbols and exchange codes don't
   always match Databento's (used for backtesting) or even CME's own.
   Wrong entries will fail to resolve at ``on_start`` (visible
   immediately, not a silent risk) rather than trade something
   unintended, but expect to correct some of these on the first run.

RESOLVED (first real Gateway run, 2026-08-24): the data-to-execution
routing question this docstring used to flag as unverified is now
settled two ways, both discovered by actually running against a live
Gateway, not by review:

- Contracts must be requested as ``secType="CONTFUT"``, not ``"FUT"``,
  for the initial resolution call. A bare ``FUT`` with no
  ``lastTradeDateOrContractMonth`` makes IB return the *whole* expiry
  chain, and the installed adapter's
  ``InteractiveBrokersInstrumentProvider.get_contract_details()`` does
  ``[qualified] = details`` expecting exactly one row — CONTFUT is the
  one secType IB always resolves to a single row.
  ``build_futures_chain=True`` then expands the chain internally from
  that one row.
- A CONTFUT contract's *own* resolved instrument keeps the bare root
  symbol (``contract.symbol``, e.g. ``"CL"``), not the dated local
  symbol (``"CLV6"``) used by the individual chain members — see
  ``_encode_contract_symbol`` in the installed adapter. That gives a
  stable identity (``CL.NYMEX``) that never needs a manual roll, the
  live analog of the continuous contracts used throughout backtesting.
  Verified against the 2026-08-24 run's logs: ``CL.NYMEX``/``GC.COMEX``/
  ``ZN.CBOT`` were added to the cache with contract specs (multiplier,
  price_increment) matching the backtest's own ``FUTURES_SPECS``.

Given that, strategies now trade under the *same* venue IB resolves
each root to (NYMEX/COMEX/CBOT/CME), and each real venue gets its own
``SandboxExecutionClient`` — see the portfolio-capital-split design
note below. This also settles a design question raised after the
first run: a single shared sandbox venue can't host multi-exchange
futures without a manual data-relabeling layer (real bars retagged
under a fake venue) that risks exactly the kind of silent
spec-mismatch bug ``max_position_size_pct`` already caused once (see
trend_config.py). Trading under the real venues removes that layer
entirely — data and execution see the same instrument object.

Portfolio capital split: one ``SandboxExecutionClient`` per real venue
means one simulated account per venue, not one pooled account. Total
--initial-capital is split across venues by REFERENCE_NOTIONAL_USD
(multiplier x last available close per market, i.e. relative
capital-intensity) rather than evenly — an even split would starve
COMEX (GC's ~$262k/contract notional) relative to CBOT (ZC's ~$23k),
reproducing the exact zero-size sizing bug that was already found and
fixed once for a single shared account (see trend_config.py). RiskActor
sums equity across all venues for one portfolio-level high-water mark
and a single, portfolio-wide halt.

Usage:
    python runners/run_sandbox.py
    python runners/run_sandbox.py --symbols CL GC ZN   # smaller first run

    # If a couple of weeks pass with zero trades, that's not informative
    # on its own (55/20 is meant to be infrequent) — the signal->order
    # path itself hasn't been exercised. Run a SEPARATE instance with a
    # much shorter window purely to force triggers and prove the plumbing
    # works; --entry-period/--exit-period already support this. The
    # production parameter stays 55/20
    # (docs/trend_following_25market_preregistration.md) — this is a
    # diagnostic run, not a proposal to change it there. Use a disjoint
    # --shared-circuit-breaker-path / --audit-db-dir so it doesn't share
    # state with a concurrent production run.
    python runners/run_sandbox.py --entry-period 20 --exit-period 10 \\
        --shared-circuit-breaker-path ./data/plumbing_circuit_breaker_state.json \\
        --audit-db-dir ./data/plumbing_audit

    # Live halt-path verification (--test-halt-injection): the drawdown
    # halt logic is covered by a BacktestEngine-based unit test
    # (runners/test_risk_actor_halt.py), but a live run is a different
    # code path in practice, not just in theory — the first live
    # Gateway run in this project crashed on a line
    # (self.log.critical, self.cache.currency()) that the backtest
    # unit tests never touched. This forces a real drawdown breach
    # inside the LIVE node (via a fabricated AccountState, same
    # mechanism as the unit test) so the halt can be confirmed against
    # the real Portfolio/RiskEngine/ExecutionEngine stack. Use a tight
    # --drawdown-limit-pct so it triggers unambiguously, and a
    # dedicated state path so it can't collide with a real run's halt
    # state. Never combine with real capital.
    python runners/run_sandbox.py --symbols CL GC ZN --test-halt-injection \\
        --drawdown-limit-pct 2.0 \\
        --shared-circuit-breaker-path ./data/halt_verification_circuit_breaker_state.json \\
        --audit-db-dir ./data/halt_verification_audit
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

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
from nautilus_integration.verification_actors import LossInjector, LossInjectorConfig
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

# Notional per contract (multiplier x last available close, 2024-12-31 —
# the same data used throughout backtesting) used ONLY to weight how
# --initial-capital is split across per-venue sandbox accounts. This is
# notional exposure, not a real IB margin figure (that needs a live
# SecDef margin query, out of scope here) — but the backtest itself uses
# Nautilus's generic per-account leverage margin model, not IB's
# differentiated per-product schedule, so notional is the same basis the
# backtest's own margin usage was implicitly scaled by. Any symbol not
# listed here (shouldn't happen for the 26-market set) falls back to a
# flat $100k weight rather than crashing.
REFERENCE_NOTIONAL_USD: dict[str, float] = {
    "GC": 262_020, "YM": 214_600, "ZT": 205_641, "NKD": 197_825, "SI": 146_850,
    "6S": 139_494, "6E": 130_500, "ZB": 114_281, "RTY": 112_335, "ZN": 109_016,
    "ZF": 106_422, "HG": 102_275, "HO": 96_856, "RB": 83_752, "6J": 80_281,
    "6B": 78_388, "LE": 76_150, "CL": 71_210, "6C": 69_880, "6A": 62_190,
    "ZS": 49_612, "PL": 45_800, "NG": 38_700, "ZM": 31_160, "ZW": 27_438, "ZC": 22_638,
}


def _venue_starting_balances(symbols: list[str], initial_capital: float) -> dict[str, float]:
    """Group the requested symbols by their real IB exchange and split
    initial_capital across those venues proportional to each venue's
    total REFERENCE_NOTIONAL_USD — not evenly. See module docstring."""
    venue_notional: dict[str, float] = {}
    for symbol_root in symbols:
        if symbol_root not in IB_CONTRACT_MAP:
            continue
        _, ib_exchange = IB_CONTRACT_MAP[symbol_root]
        notional = REFERENCE_NOTIONAL_USD.get(symbol_root, 100_000.0)
        venue_notional[ib_exchange] = venue_notional.get(ib_exchange, 0.0) + notional

    total_notional = sum(venue_notional.values())
    return {
        venue: initial_capital * (notional / total_notional)
        for venue, notional in venue_notional.items()
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Sandbox run: live IB data, simulated execution")
    parser.add_argument("--symbols", nargs="+", default=DEFAULT_SYMBOLS)
    parser.add_argument("--entry-period", type=int, default=55, help="Pre-registered: don't change without a new pre-registration")
    parser.add_argument("--exit-period", type=int, default=20)
    parser.add_argument("--initial-capital", type=float, default=1_000_000.0, help="Total across all per-venue sandbox accounts combined, split by REFERENCE_NOTIONAL_USD")
    parser.add_argument(
        "--shared-circuit-breaker-path", default="./data/sandbox_portfolio_circuit_breaker_state.json",
        help="Every strategy instance AND the RiskActor point at this same file — see nautilus_integration/risk_actor.py",
    )
    parser.add_argument("--audit-db-dir", default="./data/sandbox_audit")
    parser.add_argument(
        "--gross-leverage-cap", type=float, default=4.0,
        help="Portfolio-wide gross notional cap, as a multiple of equity — see risk/notional_limits.py.",
    )
    parser.add_argument(
        "--cluster-leverage-cap", type=float, default=2.0,
        help="Per-cluster notional cap, as a multiple of equity — see risk/notional_limits.py.",
    )
    parser.add_argument(
        "--margin-utilization-cap", type=float, default=0.5,
        help="Real margin_used/equity gate (IB's actual AccountState figure) — a live-only "
        "last line of defense. See nautilus_integration/trend_config.py.",
    )
    parser.add_argument(
        "--drawdown-limit-pct", type=float, default=15.0,
        help="Portfolio (sum across all venues, from their high-water mark) drawdown hard "
        "limit — decided in advance from the reconciled 26-market backtest's real equity "
        "curve (-51.85%% peak-to-trough), not a number to change mid-drawdown. See "
        "nautilus_integration/risk_actor.py.",
    )
    parser.add_argument(
        "--test-halt-injection", action="store_true",
        help="VERIFICATION-ONLY: adds a LossInjector actor (nautilus_integration/"
        "verification_actors.py) that forcibly halves the FIRST venue's account balance on "
        "its first bar, to prove the RiskActor drawdown halt fires in a real live node "
        "without waiting for genuine losses (a flat book has zero real drawdown by "
        "construction). Pair with a tight --drawdown-limit-pct (e.g. 2.0) for a fast, "
        "unambiguous trigger. Run once, confirm the halt in the logs and the shared "
        "circuit-breaker state file, then STOP this node, delete/reset "
        "--shared-circuit-breaker-path, and start a fresh run without this flag for the "
        "real observation period — never combine this with real capital.",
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
        # secType must be CONTFUT, not FUT — see module docstring "RESOLVED" section.
        load_contracts.add(IBContract(secType="CONTFUT", symbol=ib_symbol, exchange=ib_exchange, build_futures_chain=True))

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

    starting_balances = _venue_starting_balances(args.symbols, args.initial_capital)
    exec_clients = {}
    for venue, balance in starting_balances.items():
        exec_clients[f"SANDBOX-{venue}"] = SandboxExecutionClientConfig(
            venue=venue,
            starting_balances=[f"{balance:.2f} USD"],
            base_currency="USD",
            account_type="MARGIN",
        )
        logger.info(f"Sandbox venue {venue}: starting balance ${balance:,.2f} USD")

    node_config = TradingNodeConfig(
        trader_id="SANDBOX-001",
        logging=LoggingConfig(log_level="INFO"),
        data_clients=data_clients,
        exec_clients=exec_clients,
    )

    node = TradingNode(config=node_config)
    node.add_data_client_factory("IB", InteractiveBrokersLiveDataClientFactory)
    # Nautilus derives the factory-lookup name from the exec_clients dict
    # key by splitting on the first "-" (node_builder.py: build_exec_clients
    # does `name = parts.partition("-")[0]`) — this lets several client
    # instances share one factory (e.g. "IB-001"/"IB-002"). Our keys are
    # "SANDBOX-<venue>", so the factory must be registered once under the
    # shared prefix "SANDBOX", not once per full key (that registered three
    # factories named "SANDBOX-NYMEX" etc., none of which build_exec_clients
    # ever looks up — found by actually running this against the Gateway).
    node.add_exec_client_factory("SANDBOX", SandboxLiveExecClientFactory)

    for symbol_root in args.symbols:
        if symbol_root not in IB_CONTRACT_MAP:
            continue
        ib_symbol, ib_exchange = IB_CONTRACT_MAP[symbol_root]
        spec = FUTURES_SPECS.get(symbol_root)
        contract_multiplier = spec.multiplier if spec else 100.0

        # Real venue AND real IB symbol this root resolves to, not a
        # synthetic sandbox venue or our own key — see module docstring
        # "RESOLVED" section for why a single shared fake venue can't
        # work for a multi-exchange portfolio. Using ib_symbol (not
        # symbol_root) matters for the 6 currency futures, where IB's
        # own contract.symbol differs from our root (e.g. "6E" ->
        # "EUR") — building the instrument_id from our own key there
        # would never match what CONTFUT resolution actually adds to
        # the cache, the same "Could not find instrument" failure mode
        # already found and fixed once for CL/GC/ZN.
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
            audit_db_path=f"{args.audit_db_dir}/{symbol_root}.db",
            gross_leverage_cap=args.gross_leverage_cap,
            cluster_leverage_cap=args.cluster_leverage_cap,
            margin_utilization_cap=args.margin_utilization_cap,
        )
        node.trader.add_strategy(DonchianTrendStrategy(config=strategy_config))

    risk_actor_config = RiskActorConfig(
        bar_types=bar_type_strs,
        venues=list(starting_balances.keys()),
        circuit_breaker_state_path=args.shared_circuit_breaker_path,
        drawdown_limit_pct=args.drawdown_limit_pct,
    )
    node.trader.add_actor(RiskActor(config=risk_actor_config))

    if args.test_halt_injection:
        first_venue = next(iter(starting_balances.keys()))
        logger.warning(
            f"--test-halt-injection is ON: {first_venue}'s balance will be forcibly halved on "
            f"its first bar to prove the halt fires live. Do NOT use this flag for the real "
            f"observation run — see the flag's help text for the stop/reset steps after."
        )
        node.trader.add_actor(LossInjector(config=LossInjectorConfig(
            bar_type=next(bt for bt in bar_type_strs if f".{first_venue}-" in bt),
            venue=first_venue,
            new_balance_fraction=0.5,
        )))

    logger.info(f"Sandbox starting: {len(args.symbols)} markets across {len(starting_balances)} venues, entry/exit={args.entry_period}/{args.exit_period}")
    logger.info("Watch the startup logs for instrument resolution — this is the first live check of IB_CONTRACT_MAP")

    node.build()
    try:
        node.run()
    finally:
        node.dispose()

    return 0


if __name__ == "__main__":
    sys.exit(main())
