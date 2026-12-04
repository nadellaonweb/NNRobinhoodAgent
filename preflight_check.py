import json
from pathlib import Path

from core.config import Config
from execution.broker_factory import create_broker


def main():
    Config.validate_security()
    broker = create_broker()

    failures = []
    print(f"MOST-ONLY {Config.BROKER} PREFLIGHT")
    print("----------------------------")
    print(f"Mode: {Config.MODE}")
    print(f"Broker: {Config.BROKER}")
    print(f"Symbols: {Config.most_symbols()}")
    print(f"Live Trading Allowed: {Config.ALLOW_LIVE_TRADING}")
    if Config.BROKER == "ROBINHOOD":
        print(f"Robinhood Order Mode: {Config.ROBINHOOD_ORDER_MODE}")
        print(f"Robinhood Market Hours: {Config.ROBINHOOD_MARKET_HOURS}")

    if Config.MODE != "ROBINHOOD_AGENTIC":
        failures.append("MODE must be ROBINHOOD_AGENTIC for the Robinhood MCP run.")

    broker.cancel_open_orders()

    print("\nPositions")
    for symbol in Config.most_symbols():
        qty = broker.get_position_qty(symbol)
        print(f"{symbol}: {qty}")
        if qty != 0 and Config.ROBINHOOD_ORDER_MODE != "ENABLED":
            failures.append(f"{symbol} has open broker qty {qty}.")

    state_path = Path("results/most_only_paper_state.json")
    if state_path.exists():
        state = json.loads(state_path.read_text())
    else:
        state = {"positions": {}, "daily_trades": [], "entry_counts": {}}

    print("\nLocal State")
    print(f"{state_path}:")
    print(f"  positions: {len(state.get('positions', {}))}")
    print(f"  daily_trades: {len(state.get('daily_trades', []))}")
    print(f"  entry_counts: {state.get('entry_counts', {})}")

    if state.get("positions"):
        failures.append(f"{state_path} has local positions.")

    print("\nResult")
    if failures:
        print("FAIL")
        for failure in failures:
            print(f"- {failure}")
        raise SystemExit(1)

    print("PASS")


if __name__ == "__main__":
    main()
