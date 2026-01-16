"""
Run the Streamlit dashboard.
"""

import subprocess
import sys
from pathlib import Path

if __name__ == "__main__":
    dashboard_path = Path(__file__).parent.parent / "monitoring" / "dashboard.py"
    
    print("Starting Streamlit dashboard...")
    print("Dashboard will be available at: http://localhost:8501")
    print("\nPress Ctrl+C to stop the dashboard\n")
    
    try:
        subprocess.run([
            sys.executable, "-m", "streamlit", "run",
            str(dashboard_path),
            "--server.port", "8501"
        ])
    except KeyboardInterrupt:
        print("\nDashboard stopped")

