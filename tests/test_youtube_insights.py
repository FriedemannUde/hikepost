"""Decisions about reels rest on these numbers, so each must land on its own video."""

import httpx

from hikepost.pipeline.insights import fetch_youtube_insights
from hikepost.platforms.youtube import Channel

CHANNEL = Channel(id="c", handle="@c", uploads_playlist="p", subscribers=3)


def _video(video_id: str, views: str) -> dict[str, object]:
    return {
        "id": video_id,
        "snippet": {"title": video_id, "publishedAt": "2026-01-01T00:00:00Z"},
        "status": {"privacyStatus": "public"},
        "statistics": {"viewCount": views},
    }


def _answer(request: httpx.Request) -> httpx.Response:
    if request.url.path.endswith("/playlistItems"):
        items = [
            {"snippet": {"title": name}, "contentDetails": {"videoId": name}}
            for name in ("new", "old")
        ]
        return httpx.Response(200, json={"items": items})
    if request.url.path.endswith("/videos"):
        return httpx.Response(200, json={"items": [_video("new", "7"), _video("old", "90")]})
    columns = [{"name": name} for name in ("video", "views", "averageViewPercentage")]
    return httpx.Response(200, json={"columnHeaders": columns, "rows": [["old", 80, 61.5]]})


def test_analytics_join_their_video_and_missing_reports_stay_empty() -> None:
    with httpx.Client(transport=httpx.MockTransport(_answer)) as http:
        new, old = fetch_youtube_insights(CHANNEL, "token", http).videos
    assert (new.id, new.views, new.analytics) == ("new", 7, None)
    assert (old.id, old.views) == ("old", 90)
    assert old.analytics == {"views": 80, "averageViewPercentage": 61.5}
