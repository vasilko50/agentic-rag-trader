"""One-off utility: flatten ALL open positions in the IB PAPER account.

Exists because 7 manually-opened positions predate the Phase 5 paper
run and keep tripping reconciliation warnings ("no execution mass
status") — their instruments aren't in the runner's provider load list.

Safety: refuses non-D accounts (paper ids are DU/DF/DUP) and any port
other than 7497 (TWS paper). Uses its own client id so it can run next
to the live paper node.

Usage:
    python scripts/close_paper_positions.py --account DUP126126 [--list-only]
"""

from __future__ import annotations

import argparse
import threading
import time

from ibapi.client import EClient
from ibapi.contract import Contract
from ibapi.order import Order
from ibapi.wrapper import EWrapper

PAPER_PORT = 7497


class App(EWrapper, EClient):
    def __init__(self, account: str, list_only: bool) -> None:
        EClient.__init__(self, self)
        self.account = account
        self.list_only = list_only
        self.positions: list[tuple[Contract, float]] = []
        self.next_id = None
        self.done = threading.Event()
        self.orders_placed = 0

    def nextValidId(self, orderId: int) -> None:
        self.next_id = orderId
        self.reqPositions()

    def position(self, account: str, contract: Contract, pos, avgCost: float) -> None:
        if account == self.account and pos != 0:
            self.positions.append((contract, float(pos)))

    def positionEnd(self) -> None:
        self.cancelPositions()
        print(f"{len(self.positions)} open position(s) in {self.account}:")
        for c, p in self.positions:
            print(f"  {c.secType} {c.localSymbol or c.symbol} ({c.currency}) exch={c.exchange or c.primaryExchange or '?'} conId={c.conId} pos={p}")
        if self.list_only:
            self.done.set()
            return
        for c, p in self.positions:
            # Position callbacks come back with exchange empty; a conId +
            # SMART/primary routing qualifies unambiguously.
            order_contract = Contract()
            order_contract.conId = c.conId
            # STK routing must be SMART: the listing exchange coming back
            # in the callback (NASDAQ/NYSE) isn't a valid routing venue.
            order_contract.exchange = "SMART" if c.secType == "STK" else (c.exchange or c.primaryExchange or "SMART")
            order = Order()
            order.action = "SELL" if p > 0 else "BUY"
            order.totalQuantity = abs(p)
            order.orderType = "MKT"
            order.account = self.account
            order.tif = "DAY"
            print(f"  -> {order.action} {order.totalQuantity} x conId {c.conId} @ MKT")
            self.placeOrder(self.next_id, order_contract, order)
            self.next_id += 1
            self.orders_placed += 1
        self.done.set()

    def error(self, reqId, errorCode, errorString, *args) -> None:
        if errorCode in (2104, 2106, 2158, 2107, 2108):
            return
        print(f"[{errorCode}] reqId={reqId}: {errorString}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--account", required=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--client-id", type=int, default=33)
    parser.add_argument("--list-only", action="store_true")
    args = parser.parse_args()

    if not args.account.upper().startswith("D"):
        print("Refusing: not a paper account id (must start with D)")
        return 1

    app = App(args.account, args.list_only)
    app.connect(args.host, PAPER_PORT, args.client_id)
    thread = threading.Thread(target=app.run, daemon=True)
    thread.start()
    if not app.done.wait(timeout=30):
        print("Timed out waiting for positions")
        app.disconnect()
        return 1
    # Give order transmissions time to flush before disconnecting.
    time.sleep(5)
    app.disconnect()
    print(f"Done. Orders placed: {app.orders_placed}")
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
