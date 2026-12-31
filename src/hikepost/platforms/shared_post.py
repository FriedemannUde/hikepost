"""One public video behind a link that someone shares, from Instagram or TikTok.

Read as a visitor without an account sees it: the post's page carries its caption, counts and
the address of the video file as JSON. That format is undocumented, so a change on either site
ends up here: in `POST_LINKS`, the two `_find` conditions and the two page models.
"""

import json
import re
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import httpx
from pydantic import AliasPath, BaseModel, ConfigDict, Field, ValidationError

# Pages, short links and video files; a redirect to any other host is refused.
HOSTS = (
    ".instagram.com",
    ".cdninstagram.com",
    ".fbcdn.net",
    ".tiktok.com",
    ".tiktokcdn.com",
    ".tiktokcdn-eu.com",
)
type Platform = Literal["instagram", "tiktok"]
POST_LINKS: dict[Platform, re.Pattern[str]] = {
    "instagram": re.compile(
        r"https://(?:www\.)?instagram\.com/(?:[\w.]+/)?(?:reels?|p|tv)/([A-Za-z0-9_-]+)/?"
    ),
    "tiktok": re.compile(r"https://(?:www\.|m\.)?tiktok\.com/@[\w.]+/video/(\d+)/?"),
}
# Usernames name folders.
USERNAME = r"^\w[\w.]{0,29}$"
JSON_SCRIPT = re.compile(r'<script[^>]*\btype="application/json"[^>]*>(.*?)</script>', re.DOTALL)
MAX_PAGE_BYTES = 10_000_000
MAX_VIDEO_BYTES = 200_000_000


class SharedPostError(Exception):
    pass


class SharedPost(BaseModel):
    model_config = ConfigDict(extra="ignore")

    platform: Platform
    link: str
    id: str
    username: str = Field(pattern=USERNAME)
    published: datetime
    caption: str
    # None where the page does not say; Instagram shows a visitor no views.
    views: int | None = None
    likes: int | None = None
    comments: int | None = None
    shares: int | None = None
    # A signed link, never shown or saved.
    video_url: str = Field(repr=False, exclude=True)


class _InstagramPost(SharedPost):
    id: str = Field(validation_alias="code")
    username: str = Field(validation_alias=AliasPath("user", "username"), pattern=USERNAME)
    published: datetime = Field(validation_alias="taken_at")
    caption: str = Field(default="", validation_alias=AliasPath("caption", "text"))
    likes: int | None = Field(default=None, validation_alias="like_count")
    comments: int | None = Field(default=None, validation_alias="comment_count")
    video_url: str = Field(
        validation_alias=AliasPath("video_versions", 0, "url"), repr=False, exclude=True
    )


class _TikTokPost(SharedPost):
    username: str = Field(validation_alias=AliasPath("author", "uniqueId"), pattern=USERNAME)
    published: datetime = Field(validation_alias="createTime")
    caption: str = Field(default="", validation_alias="desc")
    views: int | None = Field(default=None, validation_alias=AliasPath("stats", "playCount"))
    likes: int | None = Field(default=None, validation_alias=AliasPath("stats", "diggCount"))
    comments: int | None = Field(default=None, validation_alias=AliasPath("stats", "commentCount"))
    shares: int | None = Field(default=None, validation_alias=AliasPath("stats", "shareCount"))
    video_url: str = Field(
        validation_alias=AliasPath("video", "playAddr"), repr=False, exclude=True
    )


def download_shared_video(
    link: str, destination: Path, transport: httpx.BaseTransport | None = None
) -> SharedPost:
    """Save the video behind a link and return what its page says about it."""
    try:
        # What follows the path only tells who shared the link.
        url = httpx.URL(link.strip()).copy_with(query=None, fragment=None)
    except httpx.InvalidURL:
        raise SharedPostError("This is not a valid link") from None
    try:
        # One client for both requests: TikTok's video needs the cookies its page sets.
        with httpx.Client(
            # Instagram leaves the post out of its page unless HTML is asked for by name.
            headers={"accept": "text/html"},
            timeout=30.0,
            follow_redirects=True,
            transport=transport,
            event_hooks={"request": [_require_known_host]},
        ) as http:
            with http.stream("GET", url) as response:
                page = b"".join(_body(response, MAX_PAGE_BYTES)).decode("utf-8", "replace")
                address = str(response.url.copy_with(query=None, fragment=None))
            post = _read_post(address, page)
            with (
                http.stream("GET", post.video_url, headers={"referer": post.link}) as response,
                destination.open("wb") as file,
            ):
                for chunk in _body(response, MAX_VIDEO_BYTES):
                    file.write(chunk)
    except (httpx.HTTPError, httpx.InvalidURL):
        raise SharedPostError("The post or its video could not be loaded") from None
    return post


def _identify(address: str) -> tuple[Platform, str]:
    for platform, pattern in POST_LINKS.items():
        if match := pattern.fullmatch(address):
            return platform, match.group(1)
    raise SharedPostError("This link leads to no Instagram reel or TikTok video")


def _read_post(address: str, page: str) -> SharedPost:
    platform, post_id = _identify(address)
    model: type[SharedPost]
    if platform == "instagram":
        model = _InstagramPost
        found = _find(page, lambda item: item.get("code") == post_id and "video_versions" in item)
    else:
        model = _TikTokPost
        found = _find(page, lambda item: item.get("id") == post_id and "author" in item)
    try:
        return model.model_validate({**(found or {}), "platform": platform, "link": address})
    except ValidationError:
        raise SharedPostError(
            "The page shows visitors no video: the post holds photos, is private or "
            "age-restricted, or the site has changed its pages"
        ) from None


def _find(page: str, wanted: Callable[[dict[str, Any]], bool]) -> dict[str, Any] | None:
    """The first wanted object in the page's JSON, wherever the site nests it."""
    for script in JSON_SCRIPT.findall(page):
        try:
            pending: list[Any] = [json.loads(script)]
        except (ValueError, RecursionError):
            continue
        while pending:
            value = pending.pop()
            if isinstance(value, dict):
                if wanted(value):
                    return value
                pending.extend(value.values())
            elif isinstance(value, list):
                pending.extend(value)
    return None


def _require_known_host(request: httpx.Request) -> None:
    if request.url.scheme != "https" or not f".{request.url.host}".endswith(HOSTS):
        raise SharedPostError("The link leads outside Instagram and TikTok")


def _body(response: httpx.Response, limit: int) -> Iterator[bytes]:
    if response.status_code != 200:
        raise SharedPostError(f"The site answered with status {response.status_code}")
    size = 0
    for chunk in response.iter_bytes():
        size += len(chunk)
        if size > limit:
            raise SharedPostError("The page or video is too large")
        yield chunk
