import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.config import Config
from execution.mcp_client import StreamableHttpMcpClient
from execution.mcp_oauth import RobinhoodMcpOAuth, default_cache_path


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Authorize the local bot with Robinhood MCP OAuth."
    )
    parser.add_argument(
        "--probe",
        action="store_true",
        help="After login, initialize the MCP server and list available tool names.",
    )
    args = parser.parse_args()

    oauth = RobinhoodMcpOAuth(Config.ROBINHOOD_MCP_URL)
    oauth.interactive_login()
    print(f"Saved Robinhood MCP OAuth tokens to: {default_cache_path()}")

    if args.probe:
        client = StreamableHttpMcpClient(Config.ROBINHOOD_MCP_URL)
        tools = client.list_tools()
        names = [
            tool.get("name", str(tool))
            for tool in tools
            if isinstance(tool, dict)
        ]
        print("MCP probe: ok")
        print("Available tools:")
        for name in sorted(names):
            print(f"  - {name}")

    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("Login cancelled.", file=sys.stderr)
        raise SystemExit(130)
