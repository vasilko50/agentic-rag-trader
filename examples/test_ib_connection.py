"""
Test IB connection and verify paper trading mode.
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from orchestrator.config import Config
from ib_layer.ib_client import IBClient
from loguru import logger


async def test_connection():
    """Test IB connection."""
    print("="*60)
    print("TESTING IB CONNECTION")
    print("="*60)
    
    # Load config
    config = Config.load_from_file()
    
    print(f"\nConfig:")
    print(f"  Mode: {config.mode}")
    print(f"  IB Host: {config.ib.host}")
    print(f"  IB Port: {config.get_ib_port()}")
    print(f"  Paper Trading: {config.is_paper_trading()}")
    
    # Create IB client
    ib_client = IBClient(
        host=config.ib.host,
        port=config.get_ib_port(),
        client_id=config.ib.client_id,
        paper_trading=config.is_paper_trading()
    )
    
    print(f"\nConnecting to IB...")
    print(f"  Expected: {'Paper Trading' if config.is_paper_trading() else 'Live Trading'}")
    
    # Try to connect
    connected = await ib_client.connect()
    
    if connected:
        print(f"\n[OK] Connected successfully!")
        
        # Check if really connected (not mock)
        if ib_client.is_connected():
            print(f"  Connection state: {ib_client.state}")
            
            # Try to get account state
            try:
                account_state = await ib_client.get_account_state()
                print(f"\nAccount State:")
                print(f"  Equity: ${account_state.get('equity', 0):,.2f}")
                print(f"  Cash: ${account_state.get('cash', 0):,.2f}")
                print(f"  Daily P&L: ${account_state.get('daily_pnl', 0):,.2f}")
                print(f"  Positions: {len(account_state.get('positions', {}))}")
                
                # Check if mock data
                if account_state.get('equity') == 100000.0 and len(account_state.get('positions', {})) == 0:
                    print(f"\n[WARNING] This looks like mock data!")
                    print(f"  Make sure TWS/Gateway is running in paper trading mode")
                    print(f"  Check port: {config.get_ib_port()}")
                else:
                    print(f"\n[OK] Real account data received!")
                    
            except Exception as e:
                print(f"\n[ERROR] Failed to get account state: {e}")
        else:
            print(f"[WARNING] Not actually connected (mock mode)")
    else:
        print(f"\n[FAIL] Failed to connect")
        print(f"\nTroubleshooting:")
        print(f"  1. Is TWS/Gateway running?")
        print(f"  2. Is API enabled in TWS/Gateway?")
        print(f"  3. Is the port correct? (7497 for paper, 7496 for live)")
        print(f"  4. Is 127.0.0.1 in trusted IPs?")
    
    # Disconnect
    await ib_client.disconnect()
    
    print("\n" + "="*60)


if __name__ == "__main__":
    asyncio.run(test_connection())

