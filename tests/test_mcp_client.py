import pytest
import requests

from execution.mcp_client import McpClientError, StreamableHttpMcpClient


class FakeResponse:
    def __init__(self, status_code=200, payload=None, headers=None, content=b"x"):
        self.status_code = status_code
        self._payload = payload or {}
        self.headers = headers or {}
        self.content = content
        self.text = ""

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError("boom", response=self)


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def post(self, url, headers=None, json=None, timeout=None):
        self.calls.append({
            "url": url,
            "headers": headers or {},
            "json": json,
            "timeout": timeout,
        })
        return self.responses.pop(0)


class RefreshingProvider:
    def __init__(self):
        self.refreshed = False

    def access_token(self):
        return "fresh-token" if self.refreshed else "stale-token"

    def refresh_access_token(self):
        self.refreshed = True
        return True


class EmptyProvider:
    def access_token(self):
        return None

    def refresh_access_token(self):
        return False


def test_mcp_client_refreshes_token_after_401():
    provider = RefreshingProvider()
    client = StreamableHttpMcpClient(
        "https://agent.robinhood.com/mcp/trading",
        token_provider=provider,
    )
    client.session = FakeSession([
        FakeResponse(status_code=401),
        FakeResponse(payload={"jsonrpc": "2.0", "id": 1, "result": {"ok": True}}),
    ])

    result = client._request("ping")

    assert result == {"ok": True}
    assert client.session.calls[0]["headers"]["Authorization"] == "Bearer stale-token"
    assert client.session.calls[1]["headers"]["Authorization"] == "Bearer fresh-token"


def test_mcp_client_falls_back_to_oauth_after_stale_bearer_token():
    provider = RefreshingProvider()
    provider.refreshed = True
    client = StreamableHttpMcpClient(
        "https://agent.robinhood.com/mcp/trading",
        token="old-token",
        token_provider=provider,
    )
    client.session = FakeSession([
        FakeResponse(status_code=401),
        FakeResponse(payload={"jsonrpc": "2.0", "id": 1, "result": {"ok": True}}),
    ])

    result = client._request("ping")

    assert result == {"ok": True}
    assert client.session.calls[0]["headers"]["Authorization"] == "Bearer old-token"
    assert client.session.calls[1]["headers"]["Authorization"] == "Bearer fresh-token"


def test_mcp_client_401_without_cached_oauth_has_relogin_hint():
    client = StreamableHttpMcpClient(
        "https://agent.robinhood.com/mcp/trading",
        token_provider=EmptyProvider(),
    )
    client.session = FakeSession([FakeResponse(status_code=401)])

    with pytest.raises(McpClientError) as excinfo:
        client._request("ping")

    assert "scripts/robinhood_mcp_login.py" in str(excinfo.value)
