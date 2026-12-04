import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.config import Config
from execution.mcp_client import StreamableHttpMcpClient
from execution.robinhood_mcp_broker import RobinhoodMcpBroker


ACCOUNT_KEYS = (
    "account_number",
    "accountNumber",
    "brokerage_account_number",
    "brokerageAccountNumber",
    "account_id",
    "accountId",
    "id",
    "number",
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="List Robinhood MCP accounts and optionally save one to Keychain."
    )
    parser.add_argument(
        "--save",
        type=int,
        help="Save the 1-based account index as ROBINHOOD_ACCOUNT_NUMBER.",
    )
    args = parser.parse_args()

    client = StreamableHttpMcpClient(Config.ROBINHOOD_MCP_URL)
    result = client.call_tool("get_accounts", {})
    accounts = RobinhoodMcpBroker._extract_items(
        result,
        ("accounts", "brokerage_accounts", "results", "items", "data"),
    )
    choices = []
    for account in accounts:
        if not isinstance(account, dict):
            continue
        account_number = RobinhoodMcpBroker._first_value(account, ACCOUNT_KEYS)
        if not account_number:
            continue
        choices.append((str(account_number), account))

    if not choices:
        print("No account numbers were returned by Robinhood MCP.", file=sys.stderr)
        return 1

    for index, (account_number, account) in enumerate(choices, start=1):
        account_type = RobinhoodMcpBroker._first_value(
            account,
            ("account_type", "accountType", "brokerage_account_type", "type"),
        ) or "unknown-type"
        status = RobinhoodMcpBroker._first_value(
            account,
            ("status", "state", "account_status"),
        ) or "unknown-status"
        print(
            f"{index}. {RobinhoodMcpBroker._mask_account_number(account_number)} "
            f"| type={account_type} | status={status}"
        )

    if args.save is None:
        print()
        print("To save one, run: python3 scripts/robinhood_mcp_accounts.py --save <index>")
        return 0

    if args.save < 1 or args.save > len(choices):
        print(f"Invalid account index: {args.save}", file=sys.stderr)
        return 1

    account_number = choices[args.save - 1][0]
    service = Config.KEYCHAIN_SERVICE
    subprocess.run(
        [
            "security",
            "add-generic-password",
            "-U",
            "-s",
            service,
            "-a",
            "ROBINHOOD_ACCOUNT_NUMBER",
            "-w",
            account_number,
        ],
        check=True,
    )
    print(
        "Saved ROBINHOOD_ACCOUNT_NUMBER to Keychain: "
        f"{RobinhoodMcpBroker._mask_account_number(account_number)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
