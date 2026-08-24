"""Signal-frequency diagnostic for DonchianTrendStrategy — NOT a
backtest. Counts, per market: bars loaded, bars where the entry channel
is warmed up, raw breakout events (channel comparison only, ignoring
position state), and how many of those would actually result in a trade
under the real flat/in-position gating (still no risk engine or sizing
involved).

Built because the 8-market portfolio backtest produced only 43 trades
over 14.5 years (0.37 trades/market/year) — an order of magnitude below
the ~3-8/market/year a diversified daily-bar Donchian(20,10) system
typically produces — with GC and 6E producing *zero* signals across a
window containing some of the most obvious sustained trends either
market has had in decades. That combination is a red flag for a bug,
not a real characteristic, and should be checked before drawing any
conclusion about the strategy itself.

Usage:
    python runners/diagnose_trend_signals.py
    python runners/diagnose_trend_signals.py --symbols GC 6E
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from nautilus_trader.indicators.volatility import AverageTrueRange, DonchianChannel
from nautilus_trader.model.data import BarType

from core.enums import Side
from runners.run_backtest import _find_catalog_instrument, _load_catalog_bars

DEFAULT_SYMBOLS = ["CL", "NG", "GC", "HG", "6E", "6J", "ZC", "ZN"]


def diagnose_symbol(symbol_root: str, catalog_path: str, entry_period: int, exit_period: int, atr_period: int) -> dict:
    instrument = _find_catalog_instrument(catalog_path, symbol_root)
    if instrument is None:
        return {"symbol": symbol_root, "error": "instrument not found in catalog"}

    bar_type = BarType.from_str(f"{instrument.id}-1-DAY-LAST-EXTERNAL")
    bars = sorted(_load_catalog_bars(catalog_path, bar_type), key=lambda b: b.ts_event)
    if not bars:
        return {"symbol": symbol_root, "error": "no bars in catalog"}

    entry_channel = DonchianChannel(period=entry_period)
    exit_channel = DonchianChannel(period=exit_period)
    atr = AverageTrueRange(period=atr_period)

    total_bars = len(bars)
    warmed_up_bars = 0
    raw_long_events = 0
    raw_short_events = 0
    gated_trades_entered = 0
    gated_trades_exited = 0

    position: Side | None = None
    first_warmup_date = None
    sample_channel_values = []

    for i, bar in enumerate(bars):
        entry_upper_prev = entry_channel.upper if entry_channel.initialized else None
        entry_lower_prev = entry_channel.lower if entry_channel.initialized else None
        exit_upper_prev = exit_channel.upper if exit_channel.initialized else None
        exit_lower_prev = exit_channel.lower if exit_channel.initialized else None

        ready = atr.initialized and entry_channel.initialized and exit_channel.initialized
        if ready:
            if warmed_up_bars == 0:
                first_warmup_date = bar.ts_event
            warmed_up_bars += 1

            high = float(bar.high)
            low = float(bar.low)

            if len(sample_channel_values) < 5:
                sample_channel_values.append((str(bar.ts_event), high, low, entry_upper_prev, entry_lower_prev))

            long_break = high > entry_upper_prev
            short_break = low < entry_lower_prev
            if long_break:
                raw_long_events += 1
            if short_break:
                raw_short_events += 1

            if position is None:
                if long_break:
                    position = Side.LONG
                    gated_trades_entered += 1
                elif short_break:
                    position = Side.SHORT
                    gated_trades_entered += 1
            else:
                exited = False
                if position is Side.LONG and exit_lower_prev is not None and low < exit_lower_prev:
                    exited = True
                elif position is Side.SHORT and exit_upper_prev is not None and high > exit_upper_prev:
                    exited = True
                if exited:
                    gated_trades_exited += 1
                    position = None

        atr.update_raw(float(bar.high), float(bar.low), float(bar.close))
        entry_channel.update_raw(float(bar.high), float(bar.low))
        exit_channel.update_raw(float(bar.high), float(bar.low))

    return {
        "symbol": symbol_root,
        "total_bars": total_bars,
        "warmed_up_bars": warmed_up_bars,
        "first_warmup_date": str(first_warmup_date) if first_warmup_date else None,
        "raw_long_events": raw_long_events,
        "raw_short_events": raw_short_events,
        "raw_total_events": raw_long_events + raw_short_events,
        "gated_trades_entered": gated_trades_entered,
        "gated_trades_still_open_at_end": 1 if position is not None else 0,
        "sample_channel_values": sample_channel_values,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Diagnose Donchian signal frequency per market")
    parser.add_argument("--symbols", nargs="+", default=DEFAULT_SYMBOLS)
    parser.add_argument("--catalog-path", default="./data/catalog")
    parser.add_argument("--entry-period", type=int, default=20)
    parser.add_argument("--exit-period", type=int, default=10)
    parser.add_argument("--atr-period", type=int, default=14)
    parser.add_argument("--show-samples", action="store_true", help="Print the first 5 warmed-up bars' channel values per market")
    return parser.parse_args()


def main() -> int:
    args = parse_args()

    print(f"{'Symbol':<8} {'Bars':>6} {'Warmed':>7} {'RawLong':>8} {'RawShort':>9} {'RawTotal':>9} {'GatedEntries':>13}")
    print("-" * 70)
    results = []
    for symbol_root in args.symbols:
        r = diagnose_symbol(symbol_root, args.catalog_path, args.entry_period, args.exit_period, args.atr_period)
        results.append(r)
        if "error" in r:
            print(f"{symbol_root:<8} ERROR: {r['error']}")
            continue
        print(
            f"{r['symbol']:<8} {r['total_bars']:>6} {r['warmed_up_bars']:>7} "
            f"{r['raw_long_events']:>8} {r['raw_short_events']:>9} {r['raw_total_events']:>9} "
            f"{r['gated_trades_entered']:>13}"
        )

    if args.show_samples:
        print("\nSample warmed-up bar channel values (first 5 per market):")
        for r in results:
            if "error" in r:
                continue
            print(f"\n{r['symbol']} (warmup starts {r['first_warmup_date']}):")
            for ts, high, low, upper, lower in r["sample_channel_values"]:
                print(f"  {ts}: high={high:.4f} low={low:.4f} entry_upper_prev={upper:.4f} entry_lower_prev={lower:.4f}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
