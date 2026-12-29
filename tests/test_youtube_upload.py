"""A public or repeated upload reaches viewers at once, so both guards are tested."""

import json
from pathlib import Path

import httpx
import pytest

from hikepost.platforms.youtube import (
    Channel,
    YouTubeError,
    fetch_upload_titles,
    set_thumbnail,
    upload_private_video,
)

SESSION = "https://www.googleapis.com/upload/youtube/v3/videos?upload_id=1"


class YouTube:
    def __init__(self, location: str = SESSION, privacy: str = "private") -> None:
        self.location = location
        self.privacy = privacy
        self.requests: list[httpx.Request] = []

    def http(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self._answer))

    def _answer(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.method == "POST":
            return httpx.Response(200, headers={"Location": self.location})
        return httpx.Response(200, json={"id": "v1", "status": {"privacyStatus": self.privacy}})


@pytest.fixture
def video(tmp_path: Path) -> Path:
    path = tmp_path / "reel.mp4"
    path.write_bytes(b"film")
    return path


def test_video_is_sent_whole_and_private(video: Path) -> None:
    youtube = YouTube()
    with youtube.http() as http:
        assert upload_private_video(video, "Titel", "Text", "token", http) == "v1"
    start, content = youtube.requests
    assert json.loads(start.content)["status"]["privacyStatus"] == "private"
    assert content.content == b"film"


def test_token_and_video_go_to_google_only(video: Path) -> None:
    youtube = YouTube(location="https://example.org/upload")
    with youtube.http() as http, pytest.raises(YouTubeError, match="upload address"):
        upload_private_video(video, "Titel", "Text", "token", http)
    assert len(youtube.requests) == 1


def test_video_that_is_not_private_is_reported(video: Path) -> None:
    with YouTube(privacy="public").http() as http, pytest.raises(YouTubeError, match="not private"):
        upload_private_video(video, "Titel", "Text", "token", http)


def test_titles_of_all_pages_are_read() -> None:
    def item(title: str) -> dict[str, object]:
        return {"snippet": {"title": title}, "contentDetails": {"videoId": title}}

    def answer(request: httpx.Request) -> httpx.Response:
        if "pageToken" in request.url.params:
            return httpx.Response(200, json={"items": [item("old")]})
        return httpx.Response(200, json={"items": [item("new")], "nextPageToken": "2"})

    channel = Channel(id="c", handle="@c", uploads_playlist="u", subscribers=0)
    with httpx.Client(transport=httpx.MockTransport(answer)) as http:
        assert fetch_upload_titles(channel, "token", http) == {"new", "old"}


def test_thumbnail_waits_for_processing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    states = iter(["processing", "succeeded"])
    calls: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            calls.append("thumbnail")
            return httpx.Response(200, json={})
        state = next(states)
        calls.append(state)
        return httpx.Response(
            200, json={"items": [{"processingDetails": {"processingStatus": state}}]}
        )

    monkeypatch.setattr("hikepost.platforms.youtube.time.sleep", lambda seconds: None)
    image = tmp_path / "cover.jpg"
    image.write_bytes(b"cover")
    with httpx.Client(transport=httpx.MockTransport(answer)) as http:
        set_thumbnail("v1", image, "token", http)
    assert calls == ["processing", "succeeded", "thumbnail"]
