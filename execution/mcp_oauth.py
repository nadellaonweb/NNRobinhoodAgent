import base64
import hashlib
import json
import os
import secrets
import stat
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import requests


class McpOAuthError(RuntimeError):
    pass


def default_cache_path() -> Path:
    configured = os.getenv("ROBINHOOD_MCP_OAUTH_CACHE")
    if configured:
        return Path(configured).expanduser()
    return Path.home() / ".config" / "nnrobinhoodagent" / "robinhood_mcp_oauth.json"


def _base64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


class RobinhoodMcpOAuth:
    def __init__(
        self,
        resource_url: str,
        cache_path: str | Path | None = None,
        timeout_seconds: int = 30,
    ):
        self.resource_url = resource_url
        self.cache_path = Path(cache_path).expanduser() if cache_path else default_cache_path()
        self.timeout_seconds = timeout_seconds
        self.session = requests.Session()

    def access_token(self) -> str | None:
        token_state = self._load_cache()
        if not token_state:
            return None
        if self._is_access_token_current(token_state):
            return token_state.get("access_token")
        if self.refresh_access_token(token_state):
            refreshed = self._load_cache()
            return refreshed.get("access_token") if refreshed else None
        return None

    def refresh_access_token(self, token_state: dict | None = None) -> bool:
        token_state = token_state or self._load_cache()
        if not token_state or not token_state.get("refresh_token"):
            return False

        metadata = self.authorization_server_metadata()
        data = {
            "grant_type": "refresh_token",
            "refresh_token": token_state["refresh_token"],
            "client_id": token_state["client_id"],
            "resource": self.resource_url,
            "scope": "internal",
        }
        response = self.session.post(
            metadata["token_endpoint"],
            data=data,
            timeout=self.timeout_seconds,
        )
        if response.status_code >= 400:
            return False

        new_token = response.json()
        merged = dict(token_state)
        merged.update(new_token)
        if "refresh_token" not in new_token:
            merged["refresh_token"] = token_state["refresh_token"]
        self._save_token_state(merged)
        return True

    def interactive_login(self) -> dict:
        metadata = self.authorization_server_metadata()
        server = HTTPServer(("127.0.0.1", 0), _OAuthCallbackHandler)
        redirect_uri = f"http://127.0.0.1:{server.server_port}/callback"

        client = self._register_client(metadata, redirect_uri)
        code_verifier = _base64url(secrets.token_bytes(48))
        code_challenge = _base64url(hashlib.sha256(code_verifier.encode("ascii")).digest())
        state = secrets.token_urlsafe(32)

        auth_url = self._authorization_url(
            metadata=metadata,
            client_id=client["client_id"],
            redirect_uri=redirect_uri,
            code_challenge=code_challenge,
            state=state,
        )
        print("Authorize Robinhood MCP by opening this URL:")
        print(auth_url)
        print()
        webbrowser.open(auth_url)

        server.handle_request()
        callback = server.callback
        if callback.get("error"):
            raise McpOAuthError(f"Robinhood authorization failed: {callback['error']}")
        if callback.get("state") != state:
            raise McpOAuthError("Robinhood authorization failed: state mismatch.")
        if not callback.get("code"):
            raise McpOAuthError("Robinhood authorization failed: no code returned.")

        token_state = self._exchange_code(
            metadata=metadata,
            client_id=client["client_id"],
            redirect_uri=redirect_uri,
            code=callback["code"],
            code_verifier=code_verifier,
        )
        token_state["client_id"] = client["client_id"]
        token_state["resource"] = self.resource_url
        self._save_token_state(token_state)
        return token_state

    def protected_resource_metadata(self) -> dict:
        parsed = urllib.parse.urlparse(self.resource_url)
        metadata_url = urllib.parse.urlunparse((
            parsed.scheme,
            parsed.netloc,
            f"/.well-known/oauth-protected-resource{parsed.path}",
            "",
            "",
            "",
        ))
        return self._get_json(metadata_url)

    def authorization_server_metadata(self) -> dict:
        resource_metadata = self.protected_resource_metadata()
        auth_servers = resource_metadata.get("authorization_servers") or []
        if not auth_servers:
            raise McpOAuthError("Robinhood MCP did not advertise an OAuth server.")

        issuer = auth_servers[0]
        parsed = urllib.parse.urlparse(issuer)
        metadata_url = urllib.parse.urlunparse((
            parsed.scheme,
            parsed.netloc,
            f"/.well-known/oauth-authorization-server{parsed.path}",
            "",
            "",
            "",
        ))
        return self._get_json(metadata_url)

    def _register_client(self, metadata: dict, redirect_uri: str) -> dict:
        payload = {
            "client_name": "NNRobinhoodAgent",
            "redirect_uris": [redirect_uri],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
            "scope": "internal",
        }
        response = self.session.post(
            metadata["registration_endpoint"],
            json=payload,
            timeout=self.timeout_seconds,
        )
        response.raise_for_status()
        client = response.json()
        if not client.get("client_id"):
            raise McpOAuthError("Robinhood client registration did not return client_id.")
        return client

    def _authorization_url(
        self,
        metadata: dict,
        client_id: str,
        redirect_uri: str,
        code_challenge: str,
        state: str,
    ) -> str:
        query = urllib.parse.urlencode({
            "response_type": "code",
            "client_id": client_id,
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "redirect_uri": redirect_uri,
            "scope": "internal",
            "resource": self.resource_url,
        })
        return f"{metadata['authorization_endpoint']}?{query}"

    def _exchange_code(
        self,
        metadata: dict,
        client_id: str,
        redirect_uri: str,
        code: str,
        code_verifier: str,
    ) -> dict:
        data = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "code_verifier": code_verifier,
            "resource": self.resource_url,
        }
        response = self.session.post(
            metadata["token_endpoint"],
            data=data,
            timeout=self.timeout_seconds,
        )
        response.raise_for_status()
        token_state = response.json()
        if not token_state.get("access_token"):
            raise McpOAuthError("Robinhood token exchange did not return access_token.")
        return token_state

    def _get_json(self, url: str) -> dict:
        response = self.session.get(url, timeout=self.timeout_seconds)
        response.raise_for_status()
        return response.json()

    def _load_cache(self) -> dict | None:
        if not self.cache_path.exists():
            return None
        try:
            return json.loads(self.cache_path.read_text())
        except (OSError, json.JSONDecodeError):
            return None

    def _save_token_state(self, token_state: dict):
        state = dict(token_state)
        expires_in = int(state.get("expires_in", 3600) or 3600)
        state["expires_at"] = int(time.time()) + max(0, expires_in - 60)

        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(self.cache_path.parent, stat.S_IRWXU)
        self.cache_path.write_text(json.dumps(state, indent=2))
        os.chmod(self.cache_path, stat.S_IRUSR | stat.S_IWUSR)

    @staticmethod
    def _is_access_token_current(token_state: dict) -> bool:
        token = token_state.get("access_token")
        expires_at = int(token_state.get("expires_at", 0) or 0)
        return bool(token and expires_at > int(time.time()) + 30)


class _OAuthCallbackHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        params = urllib.parse.parse_qs(parsed.query)
        self.server.callback = {
            key: values[0]
            for key, values in params.items()
            if values
        }
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(
            b"Robinhood MCP authorization complete. You can close this browser tab."
        )

    def log_message(self, format, *args):
        return
