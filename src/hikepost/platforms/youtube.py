import re
from dataclasses import dataclass
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError

from hikepost.auth.google import OAuthClient
from hikepost.auth.keychain import load_secret, store_secret

CHANNELS_URL = "https://youtube.googleapis.com/youtube/v3/channels"
CLIENT_KEYCHAIN_ACCOUNT = "youtube-client"
KEYCHAIN_ACCOUNT = "youtube"
# Uploading and reading only: none of these can edit or delete a video.
SCOPES = (
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
)
MAX_ERROR_MESSAGE_LENGTH = 200
URL_PATTERN = re.compile(r"https?://\S+")


class YouTubeError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class YouTubeCredentials:
    refresh_token: str
    channel_id: str
    handle: str


class _Response(BaseModel):
    model_config = ConfigDict(extra="ignore")


class _Snippet(_Response):
    title: str
    customUrl: str | None = None


class _Channel(_Response):
    id: str
    snippet: _Snippet


class _Channels(_Response):
    items: list[_Channel] = []


@dataclass(frozen=True, slots=True)
class Channel:
    id: str
    handle: str


def save_client(client: OAuthClient) -> None:
    store_secret(
        CLIENT_KEYCHAIN_ACCOUNT,
        {"client_id": client.client_id, "client_secret": client.client_secret},
    )


def load_client() -> OAuthClient | None:
    stored = load_secret(CLIENT_KEYCHAIN_ACCOUNT)
    if stored is None:
        return None
    try:
        return OAuthClient(client_id=stored["client_id"], client_secret=stored["client_secret"])
    except KeyError as error:
        raise YouTubeError(
            "Stored OAuth client is incomplete; run `hikepost auth youtube --new-client`"
        ) from error


def save_credentials(credentials: YouTubeCredentials) -> None:
    store_secret(
        KEYCHAIN_ACCOUNT,
        {
            "refresh_token": credentials.refresh_token,
            "channel_id": credentials.channel_id,
            "handle": credentials.handle,
        },
    )


def load_credentials() -> YouTubeCredentials | None:
    stored = load_secret(KEYCHAIN_ACCOUNT)
    if stored is None:
        return None
    try:
        return YouTubeCredentials(
            refresh_token=stored["refresh_token"],
            channel_id=stored["channel_id"],
            handle=stored["handle"],
        )
    except KeyError as error:
        raise YouTubeError(
            "Stored YouTube credentials are incomplete; run `hikepost auth youtube`"
        ) from error


def fetch_channel(access_token: str, http: httpx.Client) -> Channel:
    """The channel chosen at sign-in."""
    try:
        response = http.get(
            CHANNELS_URL,
            params={"part": "snippet", "mine": "true"},
            headers={"Authorization": f"Bearer {access_token}"},
        )
    except httpx.HTTPError:
        raise YouTubeError("YouTube Data API is unreachable") from None
    if response.status_code >= 400:
        raise YouTubeError(
            f"YouTube request failed ({response.status_code}): "
            f"{_error_detail(response, access_token)}"
        )
    try:
        channels = _Channels.model_validate(response.json()).items
    except (ValidationError, ValueError):
        raise YouTubeError("Unexpected YouTube response for the channel") from None
    if len(channels) != 1:
        raise YouTubeError("The signed-in Google account has no YouTube channel")
    channel = channels[0]
    return Channel(id=channel.id, handle=channel.snippet.customUrl or channel.snippet.title)


def _error_detail(response: httpx.Response, access_token: str) -> str:
    try:
        error: Any = response.json().get("error", {})
        message = str(error.get("message", "no details"))
    except (ValueError, AttributeError):
        return "no details"
    message = URL_PATTERN.sub("[url]", message.replace(access_token, "[token]"))
    return message[:MAX_ERROR_MESSAGE_LENGTH]
