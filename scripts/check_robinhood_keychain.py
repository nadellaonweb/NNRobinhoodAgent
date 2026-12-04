import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.config import Config
from execution.mcp_client import StreamableHttpMcpClient
from execution.mcp_oauth import RobinhoodMcpOAuth, default_cache_path


SECRET_NAMES = (
    "ROBINHOOD_MCP_TOKEN",
    "ROBINHOOD_MCP_ACCESS_TOKEN",
)


def mask_status(value: str | None) -> str:
    if not value:
        return "missing"
    return f"set ({len(value)} characters)"


def clean_env_value(name: str) -> str | None:
    value = os.getenv(name)
    if not value:
        return None
    if value.strip().startswith("export "):
        return None
    return value


def keychain_value(name: str) -> str | None:
    service = os.getenv("KEYCHAIN_SERVICE", "NNRobinhoodAgent")
    try:
        result = subprocess.run(
            [
                "security",
                "find-generic-password",
                "-s",
                service,
                "-a",
                name,
                "-w",
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (FileNotFoundError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def token_with_source() -> tuple[str | None, str]:
    for name in SECRET_NAMES:
        value = clean_env_value(name)
        if value:
            return value, f"environment:{name}"
    for name in SECRET_NAMES:
        value = keychain_value(name)
        if value:
            return value, f"keychain:{name}"
    return None, "missing"


def oauth_status() -> str:
    oauth = RobinhoodMcpOAuth(Config.ROBINHOOD_MCP_URL)
    token_state = oauth._load_cache()
    path = default_cache_path()
    if not token_state:
        return f"missing ({path})"
    expires_at = int(token_state.get("expires_at", 0) or 0)
    if expires_at <= int(time.time()):
        return f"expired ({path})"
    return f"set ({path})"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--probe",
        action="store_true",
        help="Make a live MCP initialize request to verify the token with Robinhood.",
    )
    args = parser.parse_args()

    token, source = token_with_source()
    print(f"ROBINHOOD_MCP_TOKEN: {mask_status(token)}")
    print(f"ROBINHOOD_MCP_TOKEN_SOURCE: {source}")
    print(f"ROBINHOOD_MCP_OAUTH_CACHE: {oauth_status()}")
    print(f"ROBINHOOD_ACCOUNT_NUMBER: {mask_status(Config.ROBINHOOD_ACCOUNT_NUMBER)}")
    print(f"ROBINHOOD_MCP_URL: {Config.ROBINHOOD_MCP_URL}")

    if not token and oauth_status().startswith("missing"):
        return 1

    if args.probe:
        client = StreamableHttpMcpClient(
            Config.ROBINHOOD_MCP_URL,
            token=token,
            timeout_seconds=20,
        )
        client.initialize()
        print("MCP probe: ok")

    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"MCP probe failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
