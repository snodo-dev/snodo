"""The command line starts without loading model or MCP libraries."""

import json
import os
import subprocess
import sys
from pathlib import Path


_ROOT = Path(__file__).resolve().parents[2]


def test_loading_the_cli_loads_no_model_or_mcp_library():
    code = (
        "import json, sys\n"
        "import snodo.cli.main\n"
        "loaded = {name: name in sys.modules for name in ('litellm', 'openai', 'mcp')}\n"
        "print(json.dumps(loaded))\n"
    )
    env = {
        **os.environ,
        "PYTHONPATH": str(_ROOT) + os.pathsep + os.environ.get("PYTHONPATH", ""),
    }
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    loaded = json.loads(result.stdout)
    assert loaded == {"litellm": False, "openai": False, "mcp": False}
