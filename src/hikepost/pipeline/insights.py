from datetime import UTC, datetime, timedelta
from pathlib import Path

from hikepost.config import artifacts_directory
from hikepost.domain.models import StrictModel
from hikepost.platforms.instagram import (
    MAX_ACCOUNT_INSIGHT_DAYS,
    InstagramClient,
    InstagramCredentials,
)

INSIGHTS_FILE = "instagram-insights.json"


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


def save_insights(snapshot: InsightsSnapshot, workspace: Path) -> Path:
    path = artifacts_directory(workspace) / INSIGHTS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(snapshot.model_dump_json(indent=1) + "\n", encoding="utf-8")
    return path
