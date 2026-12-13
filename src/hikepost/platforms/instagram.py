import re
import time
from collections.abc import Sequence
from dataclasses import dataclass
from types import TracebackType
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError

from hikepost.auth.keychain import load_secret, store_secret

# Unversioned calls use the app's default Graph API version (App settings > Advanced).
GRAPH_URL = "https://graph.facebook.com"
KEYCHAIN_ACCOUNT = "instagram"
# Insights use a separate read-only token, so a leaked one cannot publish.
INSIGHTS_KEYCHAIN_ACCOUNT = "instagram-insights"
MAX_ERROR_MESSAGE_LENGTH = 200
CONTAINER_POLL_SECONDS = 3.0
CONTAINER_TIMEOUT_SECONDS = 300.0
URL_PATTERN = re.compile(r"https?://\S+")


class InstagramError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class InstagramCredentials:
    """An access token and the Instagram account it acts for."""

    access_token: str
    user_id: str
    username: str


@dataclass(frozen=True, slots=True)
class CarouselItem:
    url: str
    alt_text: str
    is_video: bool = False


@dataclass(frozen=True, slots=True)
class PublishingQuota:
    used: int
    total: int


class _Response(BaseModel):
    model_config = ConfigDict(extra="ignore")


class _Account(_Response):
    id: str
    username: str


class _QuotaConfig(_Response):
    quota_total: int


class _QuotaEntry(_Response):
    quota_usage: int
    config: _QuotaConfig


class _Quota(_Response):
    data: list[_QuotaEntry]


class _Created(_Response):
    id: str


class _MediaList(_Response):
    data: list[_Created]


class _ContainerStatus(_Response):
    status_code: str


class _Permalink(_Response):
    permalink: str | None = None


def save_credentials(
    credentials: InstagramCredentials, keychain_account: str = KEYCHAIN_ACCOUNT
) -> None:
    store_secret(
        keychain_account,
        {
            "access_token": credentials.access_token,
            "user_id": credentials.user_id,
            "username": credentials.username,
        },
    )


def load_credentials(keychain_account: str = KEYCHAIN_ACCOUNT) -> InstagramCredentials | None:
    stored = load_secret(keychain_account)
    if stored is None:
        return None
    try:
        return InstagramCredentials(
            access_token=stored["access_token"],
            user_id=stored["user_id"],
            username=stored["username"],
        )
    except KeyError as error:
        raise InstagramError(
            "Stored Instagram credentials are incomplete; run `hikepost auth instagram`"
        ) from error


class InstagramClient:
    """Instagram Graph API over graph.facebook.com; the token travels only in a header."""

    def __init__(self, access_token: str) -> None:
        self._token = access_token
        self._http = httpx.Client(
            base_url=GRAPH_URL,
            timeout=httpx.Timeout(30.0),
            follow_redirects=False,
            headers={"Authorization": f"Bearer {access_token}"},
        )

    def __enter__(self) -> "InstagramClient":
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._http.close()

    def username(self, user_id: str) -> str:
        _require_user_id(user_id)
        account = self._get(f"/{user_id}", {"fields": "id,username"}, _Account)
        if account.id != user_id:
            raise InstagramError("Instagram returned a different account")
        return account.username

    def check_insights(self, user_id: str) -> None:
        """Read one metric of the latest post; fails without the insights permission."""
        _require_user_id(user_id)
        media = self._get(f"/{user_id}/media", {"fields": "id", "limit": "1"}, _MediaList)
        if not media.data:
            raise InstagramError("The account has no posts to check insights access with")
        media_id = media.data[0].id
        _require_numeric_id(media_id)
        self._get(f"/{media_id}/insights", {"metric": "reach"}, _Response)

    def publishing_quota(self, user_id: str) -> PublishingQuota:
        """Fails without the content-publish permission, so it doubles as a scope check."""
        _require_user_id(user_id)
        quota = self._get(
            f"/{user_id}/content_publishing_limit", {"fields": "quota_usage,config"}, _Quota
        )
        if not quota.data:
            raise InstagramError("Instagram returned no publishing limit")
        entry = quota.data[0]
        return PublishingQuota(used=entry.quota_usage, total=entry.config.quota_total)

    def create_carousel(
        self,
        user_id: str,
        items: Sequence[CarouselItem],
        caption: str,
    ) -> str:
        """Create child containers and their carousel parent; waits for video processing.

        Nothing is public until `publish` is called; unpublished containers expire.
        """
        _require_user_id(user_id)
        children = [self._post(f"/{user_id}/media", _child_fields(item)) for item in items]
        for child, item in zip(children, items, strict=True):
            if item.is_video:
                self.wait_until_ready(child)
        return self._post(
            f"/{user_id}/media",
            {"media_type": "CAROUSEL", "children": ",".join(children), "caption": caption},
        )

    def container_status(self, container_id: str) -> str:
        _require_numeric_id(container_id)
        return self._get(
            f"/{container_id}", {"fields": "status_code"}, _ContainerStatus
        ).status_code

    def wait_until_ready(self, container_id: str) -> None:
        deadline = time.monotonic() + CONTAINER_TIMEOUT_SECONDS
        while True:
            status = self.container_status(container_id)
            if status == "FINISHED":
                return
            if status in {"ERROR", "EXPIRED", "PUBLISHED"}:
                raise InstagramError(f"Media container is {status}")
            if time.monotonic() > deadline:
                raise InstagramError("Instagram did not finish processing the media in time")
            time.sleep(CONTAINER_POLL_SECONDS)

    def publish(self, user_id: str, container_id: str) -> str:
        """Make the container public and return the media ID. This cannot be undone here."""
        _require_user_id(user_id)
        return self._post(f"/{user_id}/media_publish", {"creation_id": container_id})

    def permalink(self, media_id: str) -> str | None:
        _require_numeric_id(media_id)
        return self._get(f"/{media_id}", {"fields": "permalink"}, _Permalink).permalink

    def _post(self, path: str, data: dict[str, str]) -> str:
        """POST form data (keeps signed media URLs out of request URLs) and return the new ID."""
        try:
            response = self._http.post(path, data=data)
        except httpx.HTTPError:
            raise InstagramError("Instagram Graph API is unreachable") from None
        created = self._parse(response, _Created).id
        _require_numeric_id(created)
        return created

    def _get[T: _Response](self, path: str, params: dict[str, str], model: type[T]) -> T:
        try:
            response = self._http.get(path, params=params)
        except httpx.HTTPError:
            raise InstagramError("Instagram Graph API is unreachable") from None
        return self._parse(response, model)

    def _parse[T: _Response](self, response: httpx.Response, model: type[T]) -> T:
        if response.status_code >= 400:
            raise InstagramError(
                f"Instagram request failed ({response.status_code}): {self._error_detail(response)}"
            )
        try:
            return model.model_validate(response.json())
        except (ValidationError, ValueError):
            raise InstagramError(
                f"Unexpected Instagram response for {model.__name__.lstrip('_')}"
            ) from None

    def _error_detail(self, response: httpx.Response) -> str:
        try:
            error: Any = response.json().get("error", {})
        except ValueError:
            return "no details"
        if not isinstance(error, dict):
            return "no details"
        code = error.get("code")
        message = str(error.get("message", "no details")).replace(self._token, "[token]")
        message = URL_PATTERN.sub("[url]", message)
        return f"code {code}, {message[:MAX_ERROR_MESSAGE_LENGTH]}"


def _child_fields(item: CarouselItem) -> dict[str, str]:
    # Instagram accepts alt text for images only.
    if item.is_video:
        return {"media_type": "VIDEO", "video_url": item.url, "is_carousel_item": "true"}
    return {"image_url": item.url, "is_carousel_item": "true", "alt_text": item.alt_text}


def _require_user_id(user_id: str) -> None:
    if not _is_numeric(user_id):
        raise InstagramError("The Instagram account ID must be numeric")


def _require_numeric_id(value: str) -> None:
    if not _is_numeric(value):
        raise InstagramError("Instagram returned a non-numeric ID")


def _is_numeric(value: str) -> bool:
    return value.isascii() and value.isdigit()
