"""stdio configuration for the project's standalone MCP servers."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Dict

from mcp.client.stdio import StdioServerParameters
from dotenv import load_dotenv

BACKEND_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ENV_PATH = BACKEND_ROOT / ".env"

load_dotenv(BACKEND_ENV_PATH, override=False)

SERVER_MODULES = {
    "log": "app.mcp_servers.log_mcp_server",
    "metrics": "app.mcp_servers.metrics_mcp_server",
    "prometheus": "app.mcp_servers.prometheus_mcp_server",
    "grafana": "app.mcp_servers.grafana_mcp_server",
}


def load_server_config() -> Dict[str, StdioServerParameters]:
    """Create stdio launch parameters using this Python environment."""
    return {
        name: StdioServerParameters(
            command=sys.executable,
            args=["-m", module],
            cwd=str(BACKEND_ROOT),
        )
        for name, module in SERVER_MODULES.items()
    }


SERVER_CONFIGS = load_server_config()
