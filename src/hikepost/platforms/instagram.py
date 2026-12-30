import re
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from types import TracebackType
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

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
MEDIA_FIELDS = "id,caption,media_type,media_product_type,timestamp,permalink"
MEDIA_PAGE_SIZE = "50"
# Fields go into a nested query, so a username must not contain its syntax.
USERNAME_PATTERN = re.compile(r"[A-Za-z0-9._]{1,30}")
DISCOVERY_FIELDS = (
    "username,followers_count,media.limit(50)"
    "{media_product_type,timestamp,permalink,caption,media_url,"
    "view_count,like_count,comments_count}"
)
PERMALINK_PATTERN = re.compile(
    r"https://www\.instagram\.com/(?:[\w.]+/)?(?:reel|p|tv)/([A-Za-z0-9_-]+)/?"
)
# Hosts of Meta's media links, which expire and work without a token.
MEDIA_HOSTS = (".cdninstagram.com", ".fbcdn.net")
MAX_DOWNLOAD_BYTES = 200_000_000
# Personal, age-gated, renamed and unknown accounts are all reported as an invalid user.
UNKNOWN_ACCOUNT_ERROR_CODE = 110
# Meta reports media it keeps no insights for (some older posts) as an invalid parameter.
NO_INSIGHTS_ERROR_CODE = 100
FEED_INSIGHT_METRICS = (
    "views",
    "reach",
    "likes",
    "comments",
    "shares",
    "saved",
    "total_interactions",
    "follows",
    "profile_visits",
)
REELS_INSIGHT_METRICS = (
    "views",
    "reach",
    "likes",
    "comments",
    "shares",
    "saved",
    "total_interactions",
    "ig_reels_avg_watch_time",
    "ig_reels_video_view_total_time",
    "reels_skip_rate",
)
ACCOUNT_FIELDS = "id,followers_count,follows_count,media_count"
# follows_and_unfollows stays empty below 100 followers; Meta returns no row then.
ACCOUNT_INSIGHT_METRICS = (
    "views",
    "reach",
    "accounts_engaged",
    "total_interactions",
    "profile_views",
    "follows_and_unfollows",
)
# The longest span Meta accepts between since and until.
MAX_ACCOUNT_INSIGHT_DAYS = 30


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


class InstagramMedia(_Response):
    id: str
    media_type: str
    media_product_type: str
    timestamp: str
    permalink: str | None = None
    caption: str = ""


class PublicMedia(_Response):
    media_product_type: str
    timestamp: datetime
    permalink: str | None = None
    caption: str = ""
    # A signed link, never shown. Meta leaves it out for licensed music and where the owner
    # has turned downloads off.
    media_url: str | None = Field(default=None, repr=False)
    # Only reels carry views; owners can hide likes.
    view_count: int | None = None
    like_count: int | None = None
    comments_count: int | None = None

    @property
    def shortcode(self) -> str | None:
        """The post's name in its link, safe as a file name."""
        link = PERMALINK_PATTERN.fullmatch(self.permalink or "")
        return link.group(1) if link else None


class _PublicMediaList(_Response):
    data: list[PublicMedia] = []


class PublicAccount(_Response):
    username: str
    followers_count: int
    media: _PublicMediaList = _PublicMediaList()


class _Discovery(_Response):
    business_discovery: PublicAccount


class _Cursors(_Response):
    after: str | None = None


class _Paging(_Response):
    cursors: _Cursors | None = None
    next: str | None = None


class _MediaPage(_Response):
    data: list[InstagramMedia]
    paging: _Paging | None = None


class _InsightValue(_Response):
    value: int | float


class _Insight(_Response):
    name: str
    values: list[_InsightValue]


class _Insights(_Response):
    data: list[_Insight]


class AccountCounts(_Response):
    id: str
    followers_count: int
    follows_count: int
    media_count: int


class _BreakdownResult(_Response):
    dimension_values: list[str]
    value: int | float


class _Breakdown(_Response):
    results: list[_BreakdownResult]


class _TotalValue(_Response):
    value: int | float
    breakdowns: list[_Breakdown] = []


class _AccountInsight(_Response):
    name: str
    total_value: _TotalValue


class _AccountInsights(_Response):
    data: list[_AccountInsight]


@dataclass(frozen=True, slots=True)
class AccountInsights:
    """Totals over a window; reach is also split into followers and non-followers."""

    metrics: dict[str, int | float]
    reach_by_follow_type: dict[str, int | float]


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

    def media(self, user_id: str) -> list[InstagramMedia]:
        """All posts of the account, newest first."""
        _require_user_id(user_id)
        params = {"fields": MEDIA_FIELDS, "limit": MEDIA_PAGE_SIZE}
        items: list[InstagramMedia] = []
        while True:
            page = self._get(f"/{user_id}/media", params, _MediaPage)
            items.extend(page.data)
            paging = page.paging
            after = paging.cursors.after if paging and paging.cursors else None
            if not (paging and paging.next and after):
                return items
            params = {**params, "after": after}

    def media_insights(self, media: InstagramMedia) -> dict[str, int | float] | None:
        """Lifetime metrics of a post, or None when Meta keeps no insights for it."""
        _require_numeric_id(media.id)
        metrics = (
            REELS_INSIGHT_METRICS if media.media_product_type == "REELS" else FEED_INSIGHT_METRICS
        )
        try:
            response = self._http.get(f"/{media.id}/insights", params={"metric": ",".join(metrics)})
        except httpx.HTTPError:
            raise InstagramError("Instagram Graph API is unreachable") from None
        if response.status_code == 400 and self._error_code(response) == NO_INSIGHTS_ERROR_CODE:
            return None
        insights = self._parse(response, _Insights)
        return {
            insight.name: insight.values[0].value for insight in insights.data if insight.values
        }

    def account_counts(self, user_id: str) -> AccountCounts:
        _require_user_id(user_id)
        counts = self._get(f"/{user_id}", {"fields": ACCOUNT_FIELDS}, AccountCounts)
        if counts.id != user_id:
            raise InstagramError("Instagram returned a different account")
        return counts

    def account_insights(self, user_id: str, since: int, until: int) -> AccountInsights:
        """Account totals between two Unix times at most MAX_ACCOUNT_INSIGHT_DAYS apart."""
        _require_user_id(user_id)
        if not 0 < until - since <= MAX_ACCOUNT_INSIGHT_DAYS * 86400:
            raise InstagramError(
                f"Account insights need a window of 1 s to {MAX_ACCOUNT_INSIGHT_DAYS} days"
            )
        window = {
            "period": "day",
            "metric_type": "total_value",
            "since": str(since),
            "until": str(until),
        }
        path = f"/{user_id}/insights"
        totals = self._get(
            path, {**window, "metric": ",".join(ACCOUNT_INSIGHT_METRICS)}, _AccountInsights
        )
        # A breakdown applies to every metric of a request, so reach is asked for alone.
        reach = self._get(
            path, {**window, "metric": "reach", "breakdown": "follow_type"}, _AccountInsights
        )
        return AccountInsights(
            metrics={insight.name: insight.total_value.value for insight in totals.data},
            reach_by_follow_type={
                result.dimension_values[0].lower(): result.value
                for insight in reach.data
                for breakdown in insight.total_value.breakdowns
                for result in breakdown.results
                if result.dimension_values
            },
        )

    def public_account(self, user_id: str, username: str) -> PublicAccount | None:
        """Another professional account with its 50 latest posts; None if Meta does not show it."""
        _require_user_id(user_id)
        if not USERNAME_PATTERN.fullmatch(username):
            raise InstagramError(f"Invalid Instagram username: {username!r}")
        fields = f"business_discovery.username({username}){{{DISCOVERY_FIELDS}}}"
        try:
            response = self._http.get(f"/{user_id}", params={"fields": fields})
        except httpx.HTTPError:
            raise InstagramError("Instagram Graph API is unreachable") from None
        if response.status_code == 400 and self._error_code(response) == UNKNOWN_ACCOUNT_ERROR_CODE:
            return None
        return self._parse(response, _Discovery).business_discovery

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

    def create_reel(self, user_id: str, video_url: str, cover_url: str | None, caption: str) -> str:
        """Create the container of a reel; nothing is public until `publish` is called."""
        _require_user_id(user_id)
        fields = {
            "media_type": "REELS",
            "video_url": video_url,
            "caption": caption,
            "share_to_feed": "true",
        }
        if cover_url:
            fields["cover_url"] = cover_url
        return self._post(f"/{user_id}/media", fields)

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

    def _error_code(self, response: httpx.Response) -> object:
        error = _error_object(response)
        return error.get("code") if error is not None else None

    def _error_detail(self, response: httpx.Response) -> str:
        error = _error_object(response)
        if error is None:
            return "no details"
        code = error.get("code")
        message = str(error.get("message", "no details")).replace(self._token, "[token]")
        message = URL_PATTERN.sub("[url]", message)
        return f"code {code}, {message[:MAX_ERROR_MESSAGE_LENGTH]}"


def download_media(
    url: str, destination: Path, transport: httpx.BaseTransport | None = None
) -> None:
    """Save the file behind a media link of Meta. Sends no token and follows no redirect."""
    try:
        link = httpx.URL(url)
    except httpx.InvalidURL:
        raise InstagramError("Media link is not a valid URL") from None
    if link.scheme != "https" or not link.host.endswith(MEDIA_HOSTS):
        raise InstagramError("Media link points outside Meta's media hosts")
    size = 0
    try:
        with (
            httpx.Client(timeout=30.0, follow_redirects=False, transport=transport) as http,
            http.stream("GET", link) as response,
            destination.open("wb") as file,
        ):
            if response.status_code != 200:
                raise InstagramError(f"Media download failed ({response.status_code})")
            for chunk in response.iter_bytes():
                size += len(chunk)
                if size > MAX_DOWNLOAD_BYTES:
                    raise InstagramError("Media file is too large")
                file.write(chunk)
    except httpx.HTTPError:
        raise InstagramError("Media download failed") from None


def _error_object(response: httpx.Response) -> dict[str, Any] | None:
    try:
        error: Any = response.json().get("error", {})
    except (ValueError, AttributeError):
        return None
    return error if isinstance(error, dict) else None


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
