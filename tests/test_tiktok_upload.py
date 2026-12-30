"""A post that goes live unasked or twice reaches viewers at once, so both guards are tested."""

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest
from typer.testing import CliRunner

from hikepost.cli import app
from hikepost.platforms import tiktok
from hikepost.platforms.tiktok import Channel, TikTokCredentials, TikTokError

CHANNEL = Channel(id="c", organization_id="o", username="name")
ADDRESS = "https://uploads.buffer.com/uploads/1"
LATER = datetime(2100, 1, 1, 18, tzinfo=timezone(timedelta(hours=1)))


class Buffer:
    def __init__(self, texts: tuple[str, ...] = (), location: str = ADDRESS) -> None:
        self.texts = texts
        self.location = location
        self.channel: dict[str, Any] = {"isDisconnected": False, "isQueuePaused": False}
        self.created: dict[str, Any] = {"post": {"id": "p"}}
        self.requests: list[httpx.Request] = []

    def http(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self._answer))

    def posts(self) -> list[dict[str, Any]]:
        bodies = [json.loads(r.content) for r in self.requests if r.url.host == "api.buffer.com"]
        return [body["variables"]["input"] for body in bodies if "createPost" in body["query"]]

    def _answer(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.method == "PATCH":
            return httpx.Response(200, json={"id": "v", "status": "ready"})
        if request.url.host == "uploads.buffer.com":
            return httpx.Response(201, headers={"Location": self.location})
        body = json.loads(request.content)
        return httpx.Response(200, json={"data": self._data(body["query"], body["variables"])})

    def _data(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        if "createPost" in query:
            return {"createPost": self.created}
        if "posts(" in query:
            page = int(variables["after"] or 0)
            edges = [{"node": {"text": text}} for text in self.texts[page : page + 1]]
            more = page + 1 < len(self.texts)
            return {
                "posts": {
                    "edges": edges,
                    "pageInfo": {"hasNextPage": more, "endCursor": str(page + 1)},
                }
            }
        if "channels(" in query:
            other = {**self.channel, "id": "x", "name": "x", "service": "instagram"}
            own = {**self.channel, "id": "c", "name": "name", "service": "tiktok"}
            return {"channels": [other, own]}
        return {"account": {"organizations": [{"id": "o"}]}}


@pytest.fixture
def video(tmp_path: Path) -> Path:
    path = tmp_path / "reel.mp4"
    path.write_bytes(b"film")
    return path


def test_post_without_a_time_stays_a_draft() -> None:
    buffer = Buffer()
    with buffer.http() as http:
        assert tiktok.create_post(CHANNEL, "v", "Text", None, "key", http) == "p"
    (post,) = buffer.posts()
    assert post["saveToDraft"] is True
    assert "dueAt" not in post


def test_post_goes_live_at_the_given_time() -> None:
    buffer = Buffer()
    with buffer.http() as http:
        tiktok.create_post(CHANNEL, "v", "Text", LATER, "key", http)
    (post,) = buffer.posts()
    assert (post["mode"], post["dueAt"]) == ("customScheduled", "2100-01-01T17:00:00.000Z")


def test_cover_is_the_frame_at_the_given_second() -> None:
    buffer = Buffer()
    with buffer.http() as http:
        tiktok.create_post(CHANNEL, "v", "Text", LATER, "key", http, 19.25)
    (post,) = buffer.posts()
    assert post["assets"] == [{"video": {"id": "v", "metadata": {"thumbnailOffset": 19250}}}]


def test_cover_outside_the_video_is_refused(reel: Path) -> None:
    with pytest.raises(TikTokError, match="cover"):
        tiktok.check_upload(reel, "Text", LATER, 3.5)


def test_refused_post_is_an_error() -> None:
    buffer = Buffer()
    buffer.created = {"message": "Limit reached for key"}
    with buffer.http() as http, pytest.raises(TikTokError, match=r"Limit reached for \[key\]"):
        tiktok.create_post(CHANNEL, "v", "Text", None, "key", http)


def test_past_time_is_refused(video: Path) -> None:
    with pytest.raises(TikTokError, match="passed"):
        tiktok.check_upload(video, "Text", datetime.now(UTC) - timedelta(minutes=1))


def test_video_is_sent_whole_in_parts(video: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tiktok, "UPLOAD_PART_BYTES", 3)
    buffer = Buffer()
    with buffer.http() as http:
        assert tiktok.upload_video(video, CHANNEL, "key", http) == "v"
    parts = [(r.headers["Upload-Offset"], r.content) for r in buffer.requests[1:]]
    assert parts == [("0", b"fil"), ("3", b"m")]


def test_key_and_video_go_to_buffer_only(video: Path) -> None:
    buffer = Buffer(location="https://example.org/uploads/1")
    with buffer.http() as http, pytest.raises(TikTokError, match="upload address"):
        tiktok.upload_video(video, CHANNEL, "key", http)
    assert len(buffer.requests) == 1


def test_captions_of_all_pages_are_read() -> None:
    with Buffer(texts=("new", "old ")).http() as http:
        assert tiktok.fetch_post_texts(CHANNEL, "key", http) == {"new", "old"}


@pytest.mark.parametrize("state", ["isDisconnected", "isQueuePaused"])
def test_channel_that_would_not_publish_is_refused(state: str) -> None:
    buffer = Buffer()
    buffer.channel[state] = True
    with buffer.http() as http, pytest.raises(TikTokError, match="connect|resume"):
        tiktok.fetch_channel("key", http)


def test_failure_with_status_200_is_an_error() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": None, "errors": [{"message": "Not authorized"}]})

    with (
        httpx.Client(transport=httpx.MockTransport(answer)) as http,
        pytest.raises(TikTokError, match="Not authorized"),
    ):
        tiktok.fetch_channel("key", http)


@pytest.fixture
def run(video: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., tuple[int, Buffer]]:
    def upload(*options: str, texts: tuple[str, ...] = ()) -> tuple[int, Buffer]:
        buffer = Buffer(texts)
        client = buffer.http()
        monkeypatch.setattr("hikepost.cli.httpx.Client", lambda **_: client)
        monkeypatch.setattr(
            tiktok, "load_credentials", lambda: TikTokCredentials("key", "c", "name")
        )
        result = CliRunner().invoke(app, ["tiktok", "upload", str(video), *options], input="Text\n")
        return result.exit_code, buffer

    return upload


def test_command_uploads_nothing_without_confirmation(
    run: Callable[..., tuple[int, Buffer]],
) -> None:
    code, buffer = run("--at", "2100-01-01 18:00")
    assert code == 2
    assert {request.url.host for request in buffer.requests} == {"api.buffer.com"}
    assert buffer.posts() == []


def test_command_refuses_a_caption_that_buffer_already_has(
    run: Callable[..., tuple[int, Buffer]],
) -> None:
    code, buffer = run("--confirm", texts=("Text",))
    assert code == 2
    assert buffer.posts() == []


def test_command_creates_one_draft(run: Callable[..., tuple[int, Buffer]]) -> None:
    code, buffer = run("--confirm")
    assert code == 0
    assert [post["saveToDraft"] for post in buffer.posts()] == [True]
