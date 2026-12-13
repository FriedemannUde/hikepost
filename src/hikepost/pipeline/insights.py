from datetime import UTC, datetime
from pathlib import Path

from hikepost.config import artifacts_directory
from hikepost.domain.models import StrictModel
from hikepost.platforms.instagram import InstagramClient, InstagramCredentials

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


class InsightsSnapshot(StrictModel):
    username: str
    fetched_at: datetime
    media: list[MediaInsights]


def fetch_insights(client: InstagramClient, credentials: InstagramCredentials) -> InsightsSnapshot:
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
        username=credentials.username, fetched_at=datetime.now(UTC), media=media
    )


def save_insights(snapshot: InsightsSnapshot, workspace: Path) -> Path:
    path = artifacts_directory(workspace) / INSIGHTS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(snapshot.model_dump_json(indent=1) + "\n", encoding="utf-8")
    return path
