"""
Example script to run the full trading system.
This demonstrates the complete pipeline.
"""

import sys
import asyncio
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from orchestrator.main import main


if __name__ == "__main__":
    print("\n" + "="*60)
    print("STARTING TRADING SYSTEM")
    print("="*60)
    print("\nNote: This will run in paper trading mode.")
    print("Make sure TWS/IB Gateway is running if you want real IB connection.")
    print("Otherwise, it will run in mock mode.\n")
    
    try:
        exit_code = asyncio.run(main())
        sys.exit(exit_code)
    except KeyboardInterrupt:
        print("\n\nShutdown requested by user")
        sys.exit(0)

