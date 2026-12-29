"""A forged redirect or a partial grant would store the wrong access, so sign-in is tested."""

import base64
import hashlib
import threading
from collections.abc import Callable
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from hikepost.auth.google import GoogleAuthError, OAuthClient, sign_in

CLIENT = OAuthClient(client_id="client", client_secret="secret")
SCOPES = ("https://example.org/auth/upload", "https://example.org/auth/read")


class Google:
    """Answers the browser and the token endpoint; checks PKCE like the real service."""

    def __init__(self, granted: tuple[str, ...] = SCOPES) -> None:
        self.granted = granted
        self.challenge = ""
        self.statuses: list[int] = []

    def browser(self, *answers: Callable[[str], dict[str, str]]) -> Callable[[str], None]:
        def open_browser(url: str) -> None:
            query = {name: value[0] for name, value in parse_qs(urlsplit(url).query).items()}
            self.challenge = query["code_challenge"]
            threading.Thread(
                target=self._visit,
                args=(query["redirect_uri"], [answer(query["state"]) for answer in answers]),
                daemon=True,
            ).start()

        return open_browser

    def _visit(self, redirect_uri: str, answers: list[dict[str, str]]) -> None:
        for answer in answers:
            response = httpx.get(redirect_uri, params=answer, trust_env=False)
            self.statuses.append(response.status_code)

    def http(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self._token))

    def _token(self, request: httpx.Request) -> httpx.Response:
        form = {name: value[0] for name, value in parse_qs(request.content.decode()).items()}
        digest = hashlib.sha256(form["code_verifier"].encode()).digest()
        assert base64.urlsafe_b64encode(digest).rstrip(b"=").decode() == self.challenge
        assert form["code"] == "genuine"
        return httpx.Response(
            200,
            json={
                "access_token": "access",
                "refresh_token": "refresh",
                "scope": " ".join(self.granted),
            },
        )


def test_forged_redirect_is_ignored_and_the_genuine_one_accepted() -> None:
    google = Google()
    browser = google.browser(
        lambda state: {"code": "forged", "state": "guess"},
        lambda state: {"code": "genuine", "state": state},
    )
    with google.http() as http:
        assert sign_in(CLIENT, SCOPES, http, browser, timeout=10) == "refresh"
    assert google.statuses[0] == 404


def test_partial_grant_is_rejected() -> None:
    google = Google(granted=SCOPES[1:])
    browser = google.browser(lambda state: {"code": "genuine", "state": state})
    with google.http() as http, pytest.raises(GoogleAuthError, match="missing: upload"):
        sign_in(CLIENT, SCOPES, http, browser, timeout=10)


def test_declined_consent_is_reported() -> None:
    google = Google()
    browser = google.browser(lambda state: {"error": "access_denied", "state": state})
    with google.http() as http, pytest.raises(GoogleAuthError, match="access_denied"):
        sign_in(CLIENT, SCOPES, http, browser, timeout=10)


def test_unanswered_sign_in_times_out() -> None:
    google = Google()
    with google.http() as http, pytest.raises(GoogleAuthError, match="in time"):
        sign_in(CLIENT, SCOPES, http, google.browser(), timeout=0.2)
