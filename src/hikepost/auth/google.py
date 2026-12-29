"""Google sign-in for a desktop app: system browser, loopback redirect, PKCE."""

import base64
import hashlib
import secrets
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError

AUTHORIZATION_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
SIGN_IN_TIMEOUT_SECONDS = 300.0
# Browsers open spare connections without sending a request; these must not block the listener.
IDLE_CONNECTION_SECONDS = 2.0


class GoogleAuthError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class OAuthClient:
    client_id: str
    client_secret: str


class _Token(BaseModel):
    model_config = ConfigDict(extra="ignore")

    access_token: str
    refresh_token: str | None = None
    scope: str = ""


class _Listener(HTTPServer):
    """Accepts one answer from Google, recognised by its state."""

    def __init__(self, state: str) -> None:
        super().__init__(("127.0.0.1", 0), _RedirectHandler)
        self.state = state
        self.answer: dict[str, str] | None = None

    def wait(self, timeout: float) -> dict[str, str]:
        deadline = time.monotonic() + timeout
        while self.answer is None:
            self.timeout = deadline - time.monotonic()
            if self.timeout <= 0:
                raise GoogleAuthError("Google sign-in was not completed in time")
            self.handle_request()
        return self.answer


class _RedirectHandler(BaseHTTPRequestHandler):
    server: _Listener
    timeout = IDLE_CONNECTION_SECONDS

    def do_GET(self) -> None:
        query = parse_qs(urlsplit(self.path).query)
        answer = {name: values[0] for name, values in query.items()}
        if not secrets.compare_digest(
            answer.get("state", "").encode(), self.server.state.encode()
        ) or not ("code" in answer or "error" in answer):
            self.send_error(404)
            return
        self.server.answer = answer
        body = b"Google has answered hikepost. Close this window and return to the terminal."
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        """Stay silent: the request line holds the authorization code."""


def sign_in(
    client: OAuthClient,
    scopes: Sequence[str],
    http: httpx.Client,
    open_browser: Callable[[str], object],
    timeout: float = SIGN_IN_TIMEOUT_SECONDS,
) -> str:
    """Let the user grant all scopes in the browser and return a refresh token."""
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
    with _Listener(state) as listener:
        redirect_uri = f"http://127.0.0.1:{listener.server_port}"
        query = {
            "client_id": client.client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": " ".join(scopes),
            "state": state,
            "code_challenge": challenge.rstrip(b"=").decode(),
            "code_challenge_method": "S256",
            "access_type": "offline",
            "prompt": "select_account consent",
        }
        open_browser(f"{AUTHORIZATION_URL}?{urlencode(query)}")
        answer = listener.wait(timeout)
    if "code" not in answer:
        raise GoogleAuthError(f"Google sign-in failed: {_error_code(answer.get('error'))}")
    token = _request_token(
        client,
        {
            "grant_type": "authorization_code",
            "code": answer["code"],
            "code_verifier": verifier,
            "redirect_uri": redirect_uri,
        },
        http,
    )
    missing = set(scopes) - set(token.scope.split())
    if missing:
        names = ", ".join(sorted(scope.rsplit("/", 1)[-1] for scope in missing))
        raise GoogleAuthError(f"Not all permissions were granted; missing: {names}")
    if token.refresh_token is None:
        raise GoogleAuthError("Google returned no refresh token")
    return token.refresh_token


def fetch_access_token(client: OAuthClient, refresh_token: str, http: httpx.Client) -> str:
    """Exchange the stored refresh token for an access token that lasts about an hour."""
    fields = {"grant_type": "refresh_token", "refresh_token": refresh_token}
    return _request_token(client, fields, http).access_token


def _request_token(client: OAuthClient, fields: dict[str, str], http: httpx.Client) -> _Token:
    data = {**fields, "client_id": client.client_id, "client_secret": client.client_secret}
    try:
        response = http.post(TOKEN_URL, data=data)
    except httpx.HTTPError:
        raise GoogleAuthError("Google sign-in service is unreachable") from None
    try:
        body = response.json()
        if response.status_code >= 400:
            raise GoogleAuthError(f"Google refused the token: {_error_code(body.get('error'))}")
        return _Token.model_validate(body)
    except (ValidationError, ValueError, AttributeError):
        raise GoogleAuthError("Unexpected answer from the Google sign-in service") from None


def _error_code(value: object) -> str:
    """OAuth error codes are short identifiers; anything else is not shown."""
    if isinstance(value, str) and value.isascii() and value.replace("_", "").isalnum():
        return value[:60]
    return "no details"
