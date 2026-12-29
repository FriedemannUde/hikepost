import re
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from itertools import batched
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError

from hikepost.auth.google import OAuthClient
from hikepost.auth.keychain import load_secret, store_secret

API_URL = "https://youtube.googleapis.com/youtube/v3"
ANALYTICS_URL = "https://youtubeanalytics.googleapis.com/v2"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
UPLOAD_HOST = "www.googleapis.com"
# YouTube answers only after it has stored the whole file.
UPLOAD_TIMEOUT = httpx.Timeout(60.0, read=600.0)
THUMBNAIL_URL = "https://www.googleapis.com/upload/youtube/v3/thumbnails/set"
THUMBNAIL_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}
MAX_THUMBNAIL_BYTES = 50 * 1024 * 1024
PROCESSING_POLL_SECONDS = 5.0
PROCESSING_TIMEOUT_SECONDS = 600.0
VIDEO_TYPES = {".mp4": "video/mp4", ".mov": "video/quicktime"}
TRAVEL_CATEGORY = "19"
MAX_TITLE_LENGTH = 100
MAX_DESCRIPTION_BYTES = 5000
CLIENT_KEYCHAIN_ACCOUNT = "youtube-client"
KEYCHAIN_ACCOUNT = "youtube"
# Uploading and reading only: none of these can edit or delete a video.
SCOPES = (
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
)
MAX_VIDEOS_PER_REQUEST = 50
# YouTube's first day, so a report covers a video's whole life.
ANALYTICS_START = date(2005, 2, 14)
ANALYTICS_METRICS = (
    "views",
    "engagedViews",
    "averageViewDuration",
    "averageViewPercentage",
    "shares",
    "subscribersGained",
    "subscribersLost",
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


class _Playlists(_Response):
    uploads: str


class _ChannelContent(_Response):
    relatedPlaylists: _Playlists


class _ChannelStatistics(_Response):
    subscriberCount: int


class _Channel(_Response):
    id: str
    snippet: _Snippet
    statistics: _ChannelStatistics
    contentDetails: _ChannelContent


class _Channels(_Response):
    items: list[_Channel] = []


class _PlaylistContent(_Response):
    videoId: str


class _PlaylistItem(_Response):
    snippet: _Snippet
    contentDetails: _PlaylistContent


class _PlaylistPage(_Response):
    items: list[_PlaylistItem] = []
    nextPageToken: str | None = None


class _VideoStatus(_Response):
    privacyStatus: str


class _Video(_Response):
    id: str
    status: _VideoStatus


class _VideoSnippet(_Response):
    title: str
    publishedAt: str


class _VideoStatistics(_Response):
    viewCount: int = 0
    likeCount: int = 0
    commentCount: int = 0


class _ListedVideo(_Video):
    snippet: _VideoSnippet
    statistics: _VideoStatistics


class _ListedVideos(_Response):
    items: list[_ListedVideo] = []


class _Column(_Response):
    name: str


class _Report(_Response):
    columnHeaders: list[_Column]
    rows: list[list[str | int | float]] = []


class _Processing(_Response):
    processingStatus: str


class _ProcessedVideo(_Response):
    processingDetails: _Processing


class _ProcessedVideos(_Response):
    items: list[_ProcessedVideo] = []


@dataclass(frozen=True, slots=True)
class Channel:
    id: str
    handle: str
    uploads_playlist: str
    subscribers: int


@dataclass(frozen=True, slots=True)
class Video:
    id: str
    title: str
    privacy: str
    # Upload time until the video is published.
    timestamp: str
    views: int
    likes: int
    comments: int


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
    params = {"part": "snippet,contentDetails,statistics", "mine": "true"}
    channels = _parse(_get("/channels", params, access_token, http), _Channels, access_token).items
    if len(channels) != 1:
        raise YouTubeError("The signed-in Google account has no YouTube channel")
    channel = channels[0]
    return Channel(
        id=channel.id,
        handle=channel.snippet.customUrl or channel.snippet.title,
        uploads_playlist=channel.contentDetails.relatedPlaylists.uploads,
        subscribers=channel.statistics.subscriberCount,
    )


def fetch_upload_titles(channel: Channel, access_token: str, http: httpx.Client) -> set[str]:
    """Titles of all videos of the channel, private ones included."""
    return {item.snippet.title for item in _fetch_uploads(channel, access_token, http)}


def fetch_videos(channel: Channel, access_token: str, http: httpx.Client) -> list[Video]:
    """All videos of the channel with their current counters, private ones included."""
    ids = [item.contentDetails.videoId for item in _fetch_uploads(channel, access_token, http)]
    videos: list[Video] = []
    for batch in batched(ids, MAX_VIDEOS_PER_REQUEST, strict=False):
        params = {"part": "snippet,status,statistics", "id": ",".join(batch)}
        response = _get("/videos", params, access_token, http)
        videos += [
            Video(
                id=item.id,
                title=item.snippet.title,
                privacy=item.status.privacyStatus,
                timestamp=item.snippet.publishedAt,
                views=item.statistics.viewCount,
                likes=item.statistics.likeCount,
                comments=item.statistics.commentCount,
            )
            for item in _parse(response, _ListedVideos, access_token).items
        ]
    return videos


def fetch_analytics(
    video_ids: Sequence[str], access_token: str, http: httpx.Client
) -> dict[str, dict[str, int | float]]:
    """Lifetime metrics by video ID; videos YouTube has no report for yet are absent."""
    metrics: dict[str, dict[str, int | float]] = {}
    for batch in batched(video_ids, MAX_VIDEOS_PER_REQUEST, strict=False):
        params = {
            "ids": "channel==MINE",
            "startDate": ANALYTICS_START.isoformat(),
            "endDate": datetime.now(UTC).date().isoformat(),
            "dimensions": "video",
            "metrics": ",".join(ANALYTICS_METRICS),
            "filters": f"video=={','.join(batch)}",
        }
        response = _get("/reports", params, access_token, http, ANALYTICS_URL)
        report = _parse(response, _Report, access_token)
        names = [column.name for column in report.columnHeaders]
        for row in report.rows:
            values = dict(zip(names, row, strict=True))
            metrics[str(values.pop("video"))] = {
                name: value for name, value in values.items() if not isinstance(value, str)
            }
    return metrics


def _fetch_uploads(channel: Channel, access_token: str, http: httpx.Client) -> list[_PlaylistItem]:
    params = {
        "part": "snippet,contentDetails",
        "playlistId": channel.uploads_playlist,
        "maxResults": "50",
    }
    uploads: list[_PlaylistItem] = []
    while True:
        response = _get("/playlistItems", params, access_token, http)
        # A channel without videos has no uploads playlist yet.
        if response.status_code == 404 and not uploads:
            return uploads
        page = _parse(response, _PlaylistPage, access_token)
        uploads += page.items
        if page.nextPageToken is None:
            return uploads
        params["pageToken"] = page.nextPageToken


def check_upload(video: Path, title: str, description: str) -> None:
    """Reject what YouTube would refuse, before anything is sent."""
    if not video.is_file() or video.suffix.lower() not in VIDEO_TYPES:
        raise YouTubeError(f"Not an MP4 or MOV file: {video.name}")
    if not title or len(title) > MAX_TITLE_LENGTH:
        raise YouTubeError(f"The title needs 1 to {MAX_TITLE_LENGTH} characters")
    if len(description.encode()) > MAX_DESCRIPTION_BYTES:
        raise YouTubeError(f"The description is longer than {MAX_DESCRIPTION_BYTES} bytes")
    if set("<>") & set(title + description):
        raise YouTubeError("YouTube allows no < or > in title and description")


def upload_private_video(
    video: Path, title: str, description: str, access_token: str, http: httpx.Client
) -> str:
    """Upload a video that only the channel's owner sees and return its ID.

    YouTube creates the video once the whole file has arrived, so a broken upload leaves none.
    """
    check_upload(video, title, description)
    media_type = VIDEO_TYPES[video.suffix.lower()]
    size = str(video.stat().st_size)
    authorization = {"Authorization": f"Bearer {access_token}"}
    try:
        session = http.post(
            UPLOAD_URL,
            params={"uploadType": "resumable", "part": "snippet,status"},
            headers={
                **authorization,
                "X-Upload-Content-Length": size,
                "X-Upload-Content-Type": media_type,
            },
            json={
                "snippet": {
                    "title": title,
                    "description": description,
                    "categoryId": TRAVEL_CATEGORY,
                },
                "status": {"privacyStatus": "private", "selfDeclaredMadeForKids": False},
            },
        )
        if session.status_code >= 400:
            raise _failure(session, access_token)
        target = httpx.URL(session.headers.get("Location", ""))
        if target.scheme != "https" or target.host != UPLOAD_HOST:
            raise YouTubeError("YouTube returned no valid upload address")
        with video.open("rb") as content:
            response = http.put(
                target,
                content=content,
                headers={**authorization, "Content-Length": size, "Content-Type": media_type},
                timeout=UPLOAD_TIMEOUT,
            )
    except (httpx.HTTPError, httpx.InvalidURL):
        raise YouTubeError("The upload was interrupted; check YouTube Studio") from None
    uploaded = _parse(response, _Video, access_token)
    if uploaded.status.privacyStatus != "private":
        raise YouTubeError(f"Video {uploaded.id} is not private; check YouTube Studio at once")
    return uploaded.id


def check_thumbnail(image: Path) -> None:
    if not image.is_file() or image.suffix.lower() not in THUMBNAIL_TYPES:
        raise YouTubeError(f"Not a JPEG or PNG file: {image.name}")
    if image.stat().st_size > MAX_THUMBNAIL_BYTES:
        raise YouTubeError("The thumbnail is larger than 50 MB")


def set_thumbnail(video_id: str, image: Path, access_token: str, http: httpx.Client) -> None:
    """Replace the thumbnail; YouTube accepts one for a Short only after processing the video."""
    check_thumbnail(image)
    _wait_until_processed(video_id, access_token, http)
    try:
        response = http.post(
            THUMBNAIL_URL,
            params={"videoId": video_id, "uploadType": "media"},
            content=image.read_bytes(),
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": THUMBNAIL_TYPES[image.suffix.lower()],
            },
            timeout=UPLOAD_TIMEOUT,
        )
    except httpx.HTTPError:
        raise YouTubeError("The thumbnail upload was interrupted") from None
    _parse(response, _Response, access_token)


def _wait_until_processed(video_id: str, access_token: str, http: httpx.Client) -> None:
    deadline = time.monotonic() + PROCESSING_TIMEOUT_SECONDS
    params = {"part": "processingDetails", "id": video_id}
    while True:
        response = _get("/videos", params, access_token, http)
        videos = _parse(response, _ProcessedVideos, access_token).items
        if not videos:
            raise YouTubeError(f"The channel has no video {video_id}")
        status = videos[0].processingDetails.processingStatus
        if status == "succeeded":
            return
        if status != "processing":
            raise YouTubeError(f"YouTube could not process the video: {status}")
        if time.monotonic() > deadline:
            raise YouTubeError("YouTube did not finish processing the video in time")
        time.sleep(PROCESSING_POLL_SECONDS)


def _get(
    path: str,
    params: dict[str, str],
    access_token: str,
    http: httpx.Client,
    base_url: str = API_URL,
) -> httpx.Response:
    try:
        return http.get(
            f"{base_url}{path}",
            params=params,
            headers={"Authorization": f"Bearer {access_token}"},
        )
    except httpx.HTTPError:
        raise YouTubeError("YouTube is unreachable") from None


def _parse[T: _Response](response: httpx.Response, model: type[T], access_token: str) -> T:
    if response.status_code >= 400:
        raise _failure(response, access_token)
    try:
        return model.model_validate(response.json())
    except (ValidationError, ValueError):
        raise YouTubeError(
            f"Unexpected YouTube response for {model.__name__.lstrip('_')}"
        ) from None


def _failure(response: httpx.Response, access_token: str) -> YouTubeError:
    detail = _error_detail(response, access_token)
    return YouTubeError(f"YouTube request failed ({response.status_code}): {detail}")


def _error_detail(response: httpx.Response, access_token: str) -> str:
    try:
        error: Any = response.json().get("error", {})
        message = str(error.get("message", "no details"))
    except (ValueError, AttributeError):
        return "no details"
    message = URL_PATTERN.sub("[url]", message.replace(access_token, "[token]"))
    return message[:MAX_ERROR_MESSAGE_LENGTH]
