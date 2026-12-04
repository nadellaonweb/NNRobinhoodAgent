import json
from itertools import count

import requests

from execution.mcp_oauth import RobinhoodMcpOAuth


class McpClientError(RuntimeError):
    pass


class StreamableHttpMcpClient:
    def __init__(
        self,
        url: str,
        token: str | None = None,
        token_provider=None,
        timeout_seconds: int = 30,
    ):
        self.url = url
        self.token = token
        self.token_provider = token_provider
        self.timeout_seconds = timeout_seconds
        self.session = requests.Session()
        self.session_id = None
        self._ids = count(1)
        self._initialized = False

        if self.token_provider is None:
            self.token_provider = RobinhoodMcpOAuth(url, timeout_seconds=timeout_seconds)

    def call_tool(self, name: str, arguments: dict | None = None):
        if not self._initialized:
            self.initialize()
        result = self._request(
            "tools/call",
            {"name": name, "arguments": arguments or {}},
        )
        return self._unwrap_tool_result(result)

    def list_tools(self):
        if not self._initialized:
            self.initialize()
        result = self._request("tools/list")
        if not isinstance(result, dict):
            return result
        return result.get("tools", result)

    def initialize(self):
        result = self._request(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {
                    "name": "NNRobinhoodAgent",
                    "version": "1.0.0",
                },
            },
            initialize=True,
        )
        self._notification("notifications/initialized")
        self._initialized = True
        return result

    def _request(self, method: str, params: dict | None = None, initialize: bool = False):
        payload = {
            "jsonrpc": "2.0",
            "id": next(self._ids),
            "method": method,
        }
        if params is not None:
            payload["params"] = params
        response = self._post(payload, initialize=initialize)
        if "error" in response:
            raise McpClientError(f"MCP {method} failed: {response['error']}")
        return response.get("result")

    def _notification(self, method: str, params: dict | None = None):
        payload = {
            "jsonrpc": "2.0",
            "method": method,
        }
        if params is not None:
            payload["params"] = params
        self._post(payload)

    def _headers(self, initialize: bool = False):
        headers = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        if not initialize:
            headers["MCP-Protocol-Version"] = "2025-03-26"
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        token = self._token()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    def _post(self, payload: dict, initialize: bool = False):
        response = self.session.post(
            self.url,
            headers=self._headers(initialize=initialize),
            json=payload,
            timeout=self.timeout_seconds,
        )
        if response.status_code == 401 and self._refresh_token():
            response = self.session.post(
                self.url,
                headers=self._headers(initialize=initialize),
                json=payload,
                timeout=self.timeout_seconds,
            )
        if response.headers.get("Mcp-Session-Id"):
            self.session_id = response.headers["Mcp-Session-Id"]
        try:
            response.raise_for_status()
        except requests.HTTPError as exc:
            if response.status_code == 401 and self.token_provider and not self.token:
                raise McpClientError(
                    "Robinhood MCP authorization failed. Run "
                    "`PYTHONPATH=. python3 scripts/robinhood_mcp_login.py` "
                    "to re-authenticate the local bot."
                ) from exc
            raise

        if not response.content:
            return {}

        content_type = response.headers.get("content-type", "")
        if "text/event-stream" in content_type:
            return self._parse_sse_response(response.text)
        return response.json()

    def _parse_sse_response(self, text: str):
        data_lines = []
        for line in text.splitlines():
            if line.startswith("data:"):
                data_lines.append(line.removeprefix("data:").strip())
        if not data_lines:
            raise McpClientError("MCP SSE response did not include a data payload.")
        for data in data_lines:
            if data and data != "[DONE]":
                return json.loads(data)
        return {}

    def _unwrap_tool_result(self, result):
        if not isinstance(result, dict):
            return result
        if "structuredContent" in result:
            return result["structuredContent"]
        content = result.get("content")
        if not content:
            return result
        values = []
        for item in content:
            if not isinstance(item, dict):
                values.append(item)
                continue
            if item.get("type") == "text":
                text = item.get("text", "")
                try:
                    values.append(json.loads(text))
                except json.JSONDecodeError:
                    values.append(text)
            else:
                values.append(item)
        if len(values) == 1:
            return values[0]
        return values

    def _token(self) -> str | None:
        if self.token:
            return self.token
        if self.token_provider:
            return self.token_provider.access_token()
        return None

    def _refresh_token(self) -> bool:
        if not self.token_provider:
            return False
        if self.token:
            self.token = None
            return self.token_provider.access_token() is not None
        return self.token_provider.refresh_access_token()
