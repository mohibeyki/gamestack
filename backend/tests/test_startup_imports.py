import subprocess
import sys
from pathlib import Path


def test_starting_the_app_does_not_load_the_mcp_sdk():
    code = "import sys, app.main; sys.exit('mcp' in sys.modules)"
    subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1], check=True)
