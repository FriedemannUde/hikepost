from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from pydantic import ValidationError

from hikepost.config import artifacts_directory
from hikepost.domain.models import StrictModel
from hikepost.platforms import tiktok
from hikepost.platforms.instagram import (
    MAX_ACCOUNT_INSIGHT_DAYS,
    InstagramClient,
    InstagramCredentials,
)
from hikepost.platforms.youtube import Channel, fetch_analytics, fetch_videos

INSTAGRAM_FILE = "instagram-insights.json"
YOUTUBE_FILE = "youtube-insights.json"
TIKTOK_FILE = "tiktok-insights.json"


class InsightsFileError(Exception):
    pass


class MediaInsights(StrictModel):
    id: str
    product_type: str
    media_type: str
    timestamp: str
    permalink: str | None
    caption: str
    # None: Meta keeps no insights for this post.
    metrics: dict[str, int | float] | None


class AccountSnapshot(StrictModel):
    followers: int
    following: int
    posts: int
    # Totals over the window; metrics Meta withholds (some below 100 followers) are absent.
    since: datetime
    until: datetime
    metrics: dict[str, int | float]
    reach_by_follow_type: dict[str, int | float]


class InsightsSnapshot(StrictModel):
    username: str
    fetched_at: datetime
    account: AccountSnapshot
    media: list[MediaInsights]


class VideoInsights(StrictModel):
    id: str
    title: str
    privacy: str
    timestamp: str
    # Current counters.
    views: int
    likes: int
    comments: int
    # Lifetime report, days behind the counters; None: YouTube has none yet.
    analytics: dict[str, int | float] | None


class YouTubeSnapshot(StrictModel):
    handle: str
    fetched_at: datetime
    subscribers: int
    videos: list[VideoInsights]


class TikTokPostInsights(StrictModel):
    id: str
    timestamp: datetime
    permalink: str | None
    caption: str
    # None: a photo post.
    duration_seconds: float | None
    # None: Buffer has not read the post since it went live.
    metrics: dict[str, int | float] | None


class TikTokSnapshot(StrictModel):
    username: str
    fetched_at: datetime
    posts: list[TikTokPostInsights]


def fetch_insights(client: InstagramClient, credentials: InstagramCredentials) -> InsightsSnapshot:
    fetched_at = datetime.now(UTC)
    since = fetched_at - timedelta(days=MAX_ACCOUNT_INSIGHT_DAYS)
    counts = client.account_counts(credentials.user_id)
    totals = client.account_insights(
        credentials.user_id, int(since.timestamp()), int(fetched_at.timestamp())
    )
    account = AccountSnapshot(
        followers=counts.followers_count,
        following=counts.follows_count,
        posts=counts.media_count,
        since=since,
        until=fetched_at,
        metrics=totals.metrics,
        reach_by_follow_type=totals.reach_by_follow_type,
    )
    media = [
        MediaInsights(
            id=item.id,
            product_type=item.media_product_type,
            media_type=item.media_type,
            timestamp=item.timestamp,
            permalink=item.permalink,
            caption=item.caption,
            metrics=client.media_insights(item),
        )
        for item in client.media(credentials.user_id)
    ]
    return InsightsSnapshot(
        username=credentials.username, fetched_at=fetched_at, account=account, media=media
    )


def fetch_youtube_insights(
    channel: Channel, access_token: str, http: httpx.Client
) -> YouTubeSnapshot:
    videos = fetch_videos(channel, access_token, http)
    analytics = fetch_analytics([video.id for video in videos], access_token, http)
    return YouTubeSnapshot(
        handle=channel.handle,
        fetched_at=datetime.now(UTC),
        subscribers=channel.subscribers,
        videos=[
            VideoInsights(**asdict(video), analytics=analytics.get(video.id)) for video in videos
        ],
    )


def fetch_tiktok_insights(
    channel: tiktok.Channel, api_key: str, http: httpx.Client, workspace: Path
) -> TikTokSnapshot:
    """Current metrics, joined with the saved posts that Buffer's history has dropped."""
    posts = {post.id: post for post in _saved_tiktok_posts(workspace)}
    for item in tiktok.fetch_post_metrics(channel, api_key, http):
        if item.metrics is not None or item.id not in posts:
            posts[item.id] = TikTokPostInsights(**asdict(item))
    return TikTokSnapshot(
        username=channel.username,
        fetched_at=datetime.now(UTC),
        posts=sorted(posts.values(), key=lambda post: post.timestamp, reverse=True),
    )


def _saved_tiktok_posts(workspace: Path) -> list[TikTokPostInsights]:
    path = artifacts_directory(workspace) / TIKTOK_FILE
    if not path.exists():
        return []
    try:
        return TikTokSnapshot.model_validate_json(path.read_bytes()).posts
    except ValidationError:
        raise InsightsFileError(
            f"{path.name} is unreadable and may hold posts Buffer has dropped; move it away first"
        ) from None


def save_insights(
    snapshot: InsightsSnapshot | YouTubeSnapshot | TikTokSnapshot, workspace: Path
) -> Path:
    match snapshot:
        case InsightsSnapshot():
            file = INSTAGRAM_FILE
        case YouTubeSnapshot():
            file = YOUTUBE_FILE
        case TikTokSnapshot():
            file = TIKTOK_FILE
    path = artifacts_directory(workspace) / file
    path.parent.mkdir(parents=True, exist_ok=True)
    # An interrupted write must not cost the saved history.
    partial = path.with_suffix(".part")
    partial.write_text(snapshot.model_dump_json(indent=1) + "\n", encoding="utf-8")
    partial.replace(path)
    return path
