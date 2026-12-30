"""A reel goes live at once and cannot be recalled, so its guards are tested."""

from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from typer.testing import CliRunner

from hikepost.cli import app
from hikepost.hosting.b2 import B2Credentials, MediaHostError
from hikepost.media.video import inspect_video
from hikepost.platforms.instagram import InstagramClient, InstagramCredentials

Run = Callable[..., tuple[int, "Remote"]]


class Remote:
    """Instagram and the media host in one; keeps what they receive."""

    def __init__(self, captions: tuple[str, ...], cleanup_fails: bool) -> None:
        self.captions = captions
        self.cleanup_fails = cleanup_fails
        self.staged_files: list[str] = []
        self.staged_size: tuple[int, int] | None = None
        self.posts: list[tuple[str, dict[str, str]]] = []

    @contextmanager
    def staged(self, files: Sequence[Path]) -> Iterator[list[str]]:
        self.staged_files = [path.name for path in files]
        details = inspect_video(files[0])
        self.staged_size = (details.width, details.height)
        yield [f"https://host.example/{path.name}" for path in files]
        if self.cleanup_fails:
            raise MediaHostError("Could not delete")

    def answer(self, request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            fields = dict(httpx.QueryParams(request.content.decode()))
            self.posts.append((request.url.path, fields))
            return httpx.Response(200, json={"id": "100"})
        if request.url.path == "/1/media":
            entry = {"id": "5", "media_type": "VIDEO", "media_product_type": "REELS"}
            data = [{**entry, "timestamp": "t", "caption": text} for text in self.captions]
            return httpx.Response(200, json={"data": data})
        return httpx.Response(
            200, json={"status_code": "FINISHED", "permalink": "https://instagram.example/1"}
        )


@pytest.fixture
def run(reel: Path, monkeypatch: pytest.MonkeyPatch) -> Run:
    def publish(
        *options: str, captions: tuple[str, ...] = (), cleanup_fails: bool = False
    ) -> tuple[int, Remote]:
        remote = Remote(captions, cleanup_fails)

        class Host:
            def __init__(self, credentials: B2Credentials) -> None: ...
            def __enter__(self) -> Remote:
                return remote

            def __exit__(self, *_: Any) -> None: ...

        def client(token: str) -> InstagramClient:
            instagram = InstagramClient(token)
            instagram._http = httpx.Client(
                base_url="https://graph.example", transport=httpx.MockTransport(remote.answer)
            )
            return instagram

        monkeypatch.setattr("hikepost.cli.B2Client", Host)
        monkeypatch.setattr("hikepost.cli.InstagramClient", client)
        monkeypatch.setattr("hikepost.cli.load_credentials", lambda: B2Credentials("k", "a"))
        monkeypatch.setattr(
            "hikepost.cli.load_instagram_credentials",
            lambda: InstagramCredentials("token", "1", "hiker"),
        )
        arguments = ["instagram", "publish-reel", str(reel), *options]
        return CliRunner().invoke(app, arguments, input="Text #a\n").exit_code, remote

    return publish


def test_nothing_is_uploaded_without_confirmation(run: Run) -> None:
    code, remote = run()
    assert code == 2
    assert (remote.staged_files, remote.posts) == ([], [])


def test_caption_that_is_already_posted_is_refused(run: Run) -> None:
    code, remote = run("--confirm", captions=("Text  #a",))
    assert code == 2
    assert (remote.staged_files, remote.posts) == ([], [])


def test_reel_goes_live_once_with_caption_and_cover(run: Run, tmp_path: Path) -> None:
    cover = tmp_path / "cover.jpg"
    cover.touch()
    code, remote = run("--confirm", "--cover", str(cover))
    assert code == 0
    assert remote.staged_size == (1080, 1920)
    (_, container), (path, published) = remote.posts
    assert container == {
        "media_type": "REELS",
        "video_url": "https://host.example/reel.mp4",
        "cover_url": "https://host.example/cover.jpg",
        "caption": "Text #a",
        "share_to_feed": "true",
    }
    assert (path, published) == ("/1/media_publish", {"creation_id": "100"})


def test_failed_cleanup_does_not_report_a_live_reel_as_failed(run: Run) -> None:
    code, remote = run("--confirm", cleanup_fails=True)
    assert code == 0
    assert len(remote.posts) == 2
