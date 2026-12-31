"""Buffer forgets posts after a month, so the saved file is their only copy."""

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from hikepost.config import artifacts_directory
from hikepost.pipeline.insights import (
    TIKTOK_FILE,
    InsightsFileError,
    TikTokSnapshot,
    fetch_tiktok_insights,
    save_insights,
)
from hikepost.platforms.tiktok import Channel

CHANNEL = Channel(id="c", organization_id="o", username="name")


def _post(post_id: str, sent: str, read: str | None, views: int) -> dict[str, Any]:
    return {
        "id": post_id,
        "text": post_id,
        "sentAt": f"{sent}T12:00:00.000Z",
        "externalLink": f"https://www.tiktok.com/@name/video/{post_id}?utm_source=1",
        "metricsUpdatedAt": f"{read}T12:00:00.000Z" if read else None,
        "metrics": [{"type": "views", "value": views}],
        "assets": [{"__typename": "VideoAsset", "video": {"durationMs": 11500}}],
    }


def _fetch(workspace: Path, *posts: dict[str, Any]) -> TikTokSnapshot:
    def answer(request: httpx.Request) -> httpx.Response:
        page = int(json.loads(request.content)["variables"]["after"] or 0)
        info = {"hasNextPage": page + 1 < len(posts), "endCursor": str(page + 1)}
        edges = [{"node": post} for post in posts[page : page + 1]]
        return httpx.Response(200, json={"data": {"posts": {"edges": edges, "pageInfo": info}}})

    with httpx.Client(transport=httpx.MockTransport(answer)) as http:
        snapshot = fetch_tiktok_insights(CHANNEL, "key", http, workspace)
    save_insights(snapshot, workspace)
    return snapshot


def test_posts_buffer_has_dropped_stay_and_others_are_updated(tmp_path: Path) -> None:
    old, new = _post("old", "2026-11-01", "2026-11-05", 90), _post("new", "2026-12-01", None, 0)
    _fetch(tmp_path, old, new)
    snapshot = _fetch(tmp_path, _post("new", "2026-12-01", "2026-12-02", 700))
    assert [(post.id, post.metrics) for post in snapshot.posts] == [
        ("new", {"views": 700}),
        ("old", {"views": 90}),
    ]


def test_zeros_from_before_the_first_reading_are_no_metrics(tmp_path: Path) -> None:
    (post,) = _fetch(tmp_path, _post("1", "2026-12-31", "2026-12-30", 0)).posts
    assert post.metrics is None
    assert post.duration_seconds == 11.5
    assert post.permalink == "https://www.tiktok.com/@name/video/1"


def test_unreadable_file_is_not_overwritten(tmp_path: Path) -> None:
    path = artifacts_directory(tmp_path) / TIKTOK_FILE
    path.parent.mkdir(parents=True)
    path.write_text("[]")
    with pytest.raises(InsightsFileError):
        _fetch(tmp_path, _post("1", "2026-12-01", "2026-12-02", 1))
    assert path.read_text() == "[]"
