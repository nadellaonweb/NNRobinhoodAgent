from core.config import Config


def create_broker():
    if Config.BROKER != "ROBINHOOD":
        raise RuntimeError(f"Unsupported broker: {Config.BROKER}")

    from execution.robinhood_mcp_broker import RobinhoodMcpBroker

    return RobinhoodMcpBroker()
