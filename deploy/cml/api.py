"""CML start script for dps-api.

CML may run this inside an interactive Python kernel, where __file__ can be missing and an
event loop is already running. The server therefore always runs as a child process.
"""

import os
import subprocess
import sys
from pathlib import Path


def find_root() -> Path:
    marker = Path("backend/dps/api/app.py")
    here = globals().get("__file__")
    starts = [Path(here).resolve().parent] if here else []
    starts.append(Path.cwd())
    for start in starts:
        for folder in (start, *start.parents):
            if (folder / marker).exists():
                return folder
    for folder in Path.cwd().iterdir():
        if (folder / marker).exists():
            return folder
    sys.exit("Cannot find the application folder. Set the CML project folder correctly.")


root = find_root()
port = os.environ.get("DPS_PORT") or os.environ.get("CDSW_APP_PORT")
if not port:
    sys.exit("No port. Set DPS_PORT, or run this as a CML application.")
venv_python = root / "backend" / ".venv" / "bin" / "python"
python = str(venv_python) if venv_python.exists() else sys.executable
command = [
    python,
    "-m",
    "uvicorn",
    "dps.api.app:create_app",
    "--factory",
    "--host",
    os.environ.get("DPS_BIND_HOST") or "127.0.0.1",
    "--port",
    port,
    "--no-proxy-headers",
    "--no-server-header",
]
env = {**os.environ, "PYTHONPATH": str(root / "backend"), "PYTHONUNBUFFERED": "1"}
code = subprocess.run(command, cwd=root, env=env).returncode
if code:
    sys.exit(f"dps-api stopped with exit code {code}")
