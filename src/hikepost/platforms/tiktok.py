import base64
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError

from hikepost.auth.keychain import load_secret, store_secret
from hikepost.media.video import inspect_video

# TikTok's own API is closed to tools for one's own account, Buffer's is not.
API_URL = "https://api.buffer.com"
UPLOAD_URL = "https://uploads.buffer.com/uploads"
UPLOAD_HOST = "uploads.buffer.com"
TUS_VERSION = "1.0.0"
# Buffer takes at most 100 MB per request.
UPLOAD_PART_BYTES = 48 * 1024 * 1024
# Buffer answers the last part only after it has read the whole video.
UPLOAD_TIMEOUT = httpx.Timeout(60.0, read=600.0)
VIDEO_SUFFIXES = frozenset({".mp4", ".mov"})
MAX_CAPTION_UNITS = 2200
KEYCHAIN_ACCOUNT = "tiktok"
POSTS_PER_PAGE = 100
# Without "error": a post that failed may be sent again.
EXISTING_POSTS = ("draft", "needs_approval", "scheduled", "sending", "sent")
# Buffer needs a minute or two to hand a video to TikTok.
PUBLISH_TIMEOUT_SECONDS = 300
PUBLISH_POLL_SECONDS = 10
MAX_ERROR_MESSAGE_LENGTH = 200
URL_PATTERN = re.compile(r"https?://\S+")

ORGANIZATIONS_QUERY = "query { account { organizations { id } } }"
CHANNELS_QUERY = """
query ($organizationId: OrganizationId!) {
  channels(input: {organizationId: $organizationId}) {
    id name service isDisconnected isQueuePaused
  }
}
"""
POSTS_QUERY = """
query ($first: Int, $after: String, $input: PostsInput!) {
  posts(first: $first, after: $after, input: $input) {
    edges { node { id text status assets { id ... on VideoAsset { video { durationMs } } } } }
    pageInfo { hasNextPage endCursor }
  }
}
"""
POST_QUERY = """
query ($input: PostInput!) {
  post(input: $input) { status externalLink error { message } }
}
"""
POST_METRICS_QUERY = """
query ($first: Int, $after: String, $input: PostsInput!) {
  posts(first: $first, after: $after, input: $input) {
    edges {
      node {
        id text sentAt externalLink metricsUpdatedAt
        metrics { type value }
        assets { __typename ... on VideoAsset { video { durationMs } } }
      }
    }
    pageInfo { hasNextPage endCursor }
  }
}
"""
CREATE_POST_MUTATION = """
mutation ($input: CreatePostInput!) {
  createPost(input: $input) {
    ... on PostActionSuccess { post { id } }
    ... on MutationError { message }
  }
}
"""
EDIT_POST_MUTATION = """
mutation ($input: EditPostInput!) {
  editPost(input: $input) {
    ... on PostActionSuccess { post { id } }
    ... on MutationError { message }
  }
}
"""


class TikTokError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class TikTokCredentials:
    api_key: str
    channel_id: str
    username: str


@dataclass(frozen=True, slots=True)
class Channel:
    id: str
    organization_id: str
    username: str


@dataclass(frozen=True, slots=True)
class PostMetrics:
    id: str
    timestamp: datetime
    permalink: str | None
    caption: str
    # None: a photo post.
    duration_seconds: float | None
    # None: Buffer has not read the post since it went live.
    metrics: dict[str, int | float] | None


class _Response(BaseModel):
    model_config = ConfigDict(extra="ignore")


class _Organization(_Response):
    id: str


class _Account(_Response):
    organizations: list[_Organization]


class _AccountData(_Response):
    account: _Account


class _Channel(_Response):
    id: str
    name: str
    service: str
    isDisconnected: bool
    isQueuePaused: bool


class _ChannelsData(_Response):
    channels: list[_Channel]


class _VideoMetadata(_Response):
    durationMs: int | None = None


class _PostAsset(_Response):
    id: str | None = None
    video: _VideoMetadata | None = None


class Post(_Response):
    id: str
    text: str
    status: str
    assets: list[_PostAsset]


class _PostEdge[T: _Response](_Response):
    node: T


class _PageInfo(_Response):
    hasNextPage: bool
    endCursor: str | None = None


class _PostPage[T: _Response](_Response):
    edges: list[_PostEdge[T]]
    pageInfo: _PageInfo


class _PostsData[T: _Response](_Response):
    posts: _PostPage[T]


class _Metric(_Response):
    type: str
    value: int | float


class _MeasuredPost(_Response):
    id: str
    text: str
    sentAt: datetime
    externalLink: str | None = None
    metricsUpdatedAt: datetime | None = None
    metrics: list[_Metric] | None = None
    assets: list[_PostAsset]


class _CreatedPost(_Response):
    id: str


class _PostAction(_Response):
    post: _CreatedPost | None = None
    message: str = "no details"


class _CreatePostData(_Response):
    createPost: _PostAction


class _EditPostData(_Response):
    editPost: _PostAction


class _PublishingError(_Response):
    message: str


class _Publication(_Response):
    status: str
    externalLink: str | None = None
    error: _PublishingError | None = None


class _PostData(_Response):
    post: _Publication


class _Asset(_Response):
    id: str
    status: str


def save_credentials(credentials: TikTokCredentials) -> None:
    store_secret(
        KEYCHAIN_ACCOUNT,
        {
            "api_key": credentials.api_key,
            "channel_id": credentials.channel_id,
            "username": credentials.username,
        },
    )


def load_credentials() -> TikTokCredentials | None:
    stored = load_secret(KEYCHAIN_ACCOUNT)
    if stored is None:
        return None
    try:
        return TikTokCredentials(
            api_key=stored["api_key"],
            channel_id=stored["channel_id"],
            username=stored["username"],
        )
    except KeyError as error:
        raise TikTokError(
            "Stored TikTok credentials are incomplete; run `hikepost auth tiktok`"
        ) from error


def fetch_channel(api_key: str, http: httpx.Client) -> Channel:
    """The TikTok account connected to Buffer; one that would not publish is refused."""
    account = _query(ORGANIZATIONS_QUERY, {}, _AccountData, api_key, http).account
    found = [
        (organization.id, channel)
        for organization in account.organizations
        for channel in _query(
            CHANNELS_QUERY, {"organizationId": organization.id}, _ChannelsData, api_key, http
        ).channels
        if channel.service == "tiktok"
    ]
    if len(found) != 1:
        raise TikTokError(f"Buffer has {len(found)} TikTok channels; connect exactly one")
    organization_id, channel = found[0]
    if channel.isDisconnected:
        raise TikTokError("Buffer lost the connection to TikTok; reconnect the channel in Buffer")
    if channel.isQueuePaused:
        raise TikTokError("The TikTok channel is paused in Buffer; resume it there")
    return Channel(id=channel.id, organization_id=organization_id, username=channel.name)


def fetch_posts(channel: Channel, api_key: str, http: httpx.Client) -> list[Post]:
    """The channel's drafts, scheduled and sent posts."""
    return _fetch_posts(POSTS_QUERY, EXISTING_POSTS, _PostsData[Post], channel, api_key, http)


def fetch_post_metrics(channel: Channel, api_key: str, http: httpx.Client) -> list[PostMetrics]:
    """Lifetime metrics of the sent posts Buffer knows, also of those uploaded in the app."""
    posts = _fetch_posts(
        POST_METRICS_QUERY, ("sent",), _PostsData[_MeasuredPost], channel, api_key, http
    )
    return [_post_metrics(post) for post in posts]


def _post_metrics(post: _MeasuredPost) -> PostMetrics:
    durations = [asset.video.durationMs for asset in post.assets if asset.video]
    # Until its first daily reading, Buffer fills a new post with zeros and an earlier time.
    is_read = post.metricsUpdatedAt is not None and post.metricsUpdatedAt > post.sentAt
    return PostMetrics(
        id=post.id,
        timestamp=post.sentAt,
        permalink=post.externalLink.partition("?")[0] if post.externalLink else None,
        caption=post.text,
        duration_seconds=durations[0] / 1000 if durations and durations[0] else None,
        metrics={metric.type: metric.value for metric in post.metrics or []} if is_read else None,
    )


def _fetch_posts[T: _Response](
    query: str,
    status: tuple[str, ...],
    model: type[_PostsData[T]],
    channel: Channel,
    api_key: str,
    http: httpx.Client,
) -> list[T]:
    posts: list[T] = []
    variables: dict[str, Any] = {
        "first": POSTS_PER_PAGE,
        "after": None,
        "input": {
            "organizationId": channel.organization_id,
            "filter": {"channelIds": [channel.id], "status": status},
        },
    }
    while True:
        page = _query(query, variables, model, api_key, http).posts
        posts += [edge.node for edge in page.edges]
        if not page.pageInfo.hasNextPage:
            return posts
        variables["after"] = page.pageInfo.endCursor


def check_upload(
    video: Path, caption: str, due_at: datetime | None, cover_at: float | None = None
) -> None:
    """Reject what TikTok would refuse, and a time in the past, before anything is sent."""
    if not video.is_file() or video.suffix.lower() not in VIDEO_SUFFIXES:
        raise TikTokError(f"Not an MP4 or MOV file: {video.name}")
    if not caption or len(caption.encode("utf-16-le")) // 2 > MAX_CAPTION_UNITS:
        raise TikTokError(f"The caption needs 1 to {MAX_CAPTION_UNITS} characters")
    _check_due_at(due_at)
    if cover_at is not None:
        _check_cover(cover_at, inspect_video(video).duration_seconds)


def find_scheduled(posts: list[Post], caption: str) -> Post:
    """The scheduled post with this caption; one already on its way cannot be changed."""
    found = [post for post in posts if post.status == "scheduled" and post.text.strip() == caption]
    if len(found) != 1:
        raise TikTokError(f"Buffer has {len(found)} scheduled posts with this caption")
    return found[0]


def check_update(post: Post, due_at: datetime | None, cover_at: float | None) -> None:
    _check_due_at(due_at)
    if cover_at is not None:
        match post.assets:
            case [_PostAsset(id=str(), video=_VideoMetadata(durationMs=int(duration)))]:
                _check_cover(cover_at, duration / 1000)
            case _:
                raise TikTokError("Buffer does not name the post's video; set the cover there")


def _check_due_at(due_at: datetime | None) -> None:
    if due_at and due_at <= datetime.now(UTC):
        raise TikTokError("The time to go live has passed")


def _check_cover(cover_at: float, duration: float) -> None:
    if not 0 <= cover_at < duration:
        raise TikTokError(f"The cover must lie within the video's {duration:.1f} s")


def upload_video(video: Path, channel: Channel, api_key: str, http: httpx.Client) -> str:
    """Store a video in Buffer and return its ID; unused, it is deleted after a week."""
    headers = {"Authorization": f"Bearer {api_key}", "Tus-Resumable": TUS_VERSION}
    metadata = {"filename": video.name, "organizationId": channel.organization_id}
    try:
        response = http.post(
            UPLOAD_URL,
            headers={
                **headers,
                "Upload-Length": str(video.stat().st_size),
                "Upload-Metadata": ",".join(
                    f"{key} {base64.b64encode(value.encode()).decode()}"
                    for key, value in metadata.items()
                ),
            },
        )
        if response.status_code >= 400:
            raise _failure(response, api_key)
        target = httpx.URL(UPLOAD_URL).join(response.headers.get("Location", ""))
        if target.scheme != "https" or target.host != UPLOAD_HOST:
            raise TikTokError("Buffer returned no valid upload address")
        with video.open("rb") as content:
            offset = 0
            while part := content.read(UPLOAD_PART_BYTES):
                response = http.patch(
                    target,
                    content=part,
                    headers={
                        **headers,
                        "Content-Type": "application/offset+octet-stream",
                        "Upload-Offset": str(offset),
                    },
                    timeout=UPLOAD_TIMEOUT,
                )
                if response.status_code >= 400:
                    raise _failure(response, api_key)
                offset += len(part)
    except (httpx.HTTPError, httpx.InvalidURL):
        raise TikTokError("The upload was interrupted; nothing was posted") from None
    asset = _parse(_json(response), _Asset)
    if asset.status != "ready":
        raise TikTokError(f"Buffer could not store the video: {asset.status}")
    return asset.id


def create_post(
    channel: Channel,
    video_id: str,
    caption: str,
    due_at: datetime | None,
    api_key: str,
    http: httpx.Client,
    cover_at: float | None = None,
    now: bool = False,
) -> str:
    """Have Buffer post the video at a time or now; without either it stays a draft in Buffer.

    `cover_at` is the second of the video whose frame becomes the cover, else the first frame.
    """
    post: dict[str, Any] = {
        "channelId": channel.id,
        "text": caption,
        "assets": [_video_asset(video_id, cover_at)],
        "schedulingType": "automatic",
    }
    post |= _timing(due_at, now) or {"mode": "addToQueue", "saveToDraft": True}
    data = _query(CREATE_POST_MUTATION, {"input": post}, _CreatePostData, api_key, http)
    if data.createPost.post is None:
        raise TikTokError(f"Buffer refused the post: {_redact(data.createPost.message, api_key)}")
    return data.createPost.post.id


def update_post(
    post: Post,
    due_at: datetime | None,
    cover_at: float | None,
    now: bool,
    api_key: str,
    http: httpx.Client,
) -> None:
    """Change time or cover of a scheduled post; what is not given stays as it is."""
    change: dict[str, Any] = {"id": post.id, **_timing(due_at, now)}
    if cover_at is not None:
        # Buffer replaces the whole list, so the same video is attached again.
        change["assets"] = [_video_asset(post.assets[0].id, cover_at)]
    data = _query(EDIT_POST_MUTATION, {"input": change}, _EditPostData, api_key, http)
    if data.editPost.post is None:
        raise TikTokError(f"Buffer refused the change: {_redact(data.editPost.message, api_key)}")


def wait_until_live(post_id: str, api_key: str, http: httpx.Client) -> str | None:
    """Wait for TikTok to take the post and return its link; None while Buffer still sends."""
    deadline = time.monotonic() + PUBLISH_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        post = _query(POST_QUERY, {"input": {"id": post_id}}, _PostData, api_key, http).post
        if post.status == "sent":
            return post.externalLink or ""
        if post.status == "error":
            reason = post.error.message if post.error else "no details"
            raise TikTokError(f"TikTok did not take the post: {_redact(reason, api_key)}")
        time.sleep(PUBLISH_POLL_SECONDS)
    return None


def _timing(due_at: datetime | None, now: bool) -> dict[str, Any]:
    if now:
        return {"mode": "shareNow"}
    if due_at:
        return {
            "mode": "customScheduled",
            "dueAt": f"{due_at.astimezone(UTC):%Y-%m-%dT%H:%M:%S.000Z}",
        }
    return {}


def _video_asset(video_id: str | None, cover_at: float | None) -> dict[str, Any]:
    asset: dict[str, Any] = {"id": video_id}
    if cover_at is not None:
        asset["metadata"] = {"thumbnailOffset": round(cover_at * 1000)}
    return {"video": asset}


def _query[T: _Response](
    query: str, variables: dict[str, Any], model: type[T], api_key: str, http: httpx.Client
) -> T:
    try:
        response = http.post(
            API_URL,
            json={"query": query, "variables": variables},
            headers={"Authorization": f"Bearer {api_key}"},
        )
    except httpx.HTTPError:
        raise TikTokError("Buffer is unreachable") from None
    body = _json(response)
    # GraphQL reports most failures with status 200.
    if response.status_code >= 400 or body.get("errors"):
        raise _failure(response, api_key)
    return _parse(body.get("data"), model)


def _json(response: httpx.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _parse[T: _Response](value: Any, model: type[T]) -> T:
    try:
        return model.model_validate(value)
    except ValidationError:
        raise TikTokError(f"Unexpected Buffer response for {model.__name__.lstrip('_')}") from None


def _failure(response: httpx.Response, api_key: str) -> TikTokError:
    body = _json(response)
    match body.get("errors"):
        case [{"message": message}, *_]:
            pass
        case _:
            status = f"status {response.status_code}"
            message = body.get("message") or body.get("error") or status
    return TikTokError(f"Buffer request failed: {_redact(str(message), api_key)}")


def _redact(message: str, api_key: str) -> str:
    message = URL_PATTERN.sub("[url]", message.replace(api_key, "[key]"))
    return message[:MAX_ERROR_MESSAGE_LENGTH]
