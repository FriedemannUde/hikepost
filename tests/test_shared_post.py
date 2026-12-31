"""Links and pages come from strangers: they must not reach other hosts or folders."""

import json
import shutil
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from hikepost.pipeline.watch import watch_link
from hikepost.platforms import shared_post
from hikepost.platforms.shared_post import SharedPost, SharedPostError, download_shared_video

REEL = "https://www.instagram.com/reel/DgzX1y-_l/"
REEL_VIDEO = "https://scontent.cdninstagram.com/reel.mp4?signature=secret"
TIKTOK = "https://www.tiktok.com/@some.hiker/video/77250901"
TIKTOK_VIDEO = "https://v16.tiktok.com/video.mp4?signature=secret"

type Answer = Callable[[httpx.Request], httpx.Response]


def page(item: dict[str, object]) -> str:
    """The post deep inside one of several scripts, next to another post, as on both sites."""
    other = {"code": "other", "id": "1", "video_versions": [], "author": {}}
    nested = json.dumps({"require": [[other, {"result": {"data": item}}]]})
    kind = 'type="application/json"'
    return f"<script {kind}>not json</script><script id='x' {kind} data-sjs>{nested}</script>"


def instagram_page(username: str = "some.hiker", video: str = REEL_VIDEO) -> str:
    return page(
        {
            "id": "internal",
            "code": "DgzX1y-_l",
            "user": {"username": username},
            "taken_at": 1796391131,
            "caption": {"text": "Zu früh bewertet"},
            "like_count": 15,
            "comment_count": 3,
            "video_versions": [{"type": 101, "url": video}],
        }
    )


def tiktok_page() -> str:
    return page(
        {
            "id": "77250901",
            "desc": "Nur Steine",
            "createTime": "1798637678",
            "author": {"uniqueId": "some.hiker"},
            "stats": {"playCount": 239, "diggCount": 19, "commentCount": 0, "shareCount": 1},
            "video": {"id": "77250901", "playAddr": TIKTOK_VIDEO},
        }
    )


def fetch(link: str, answer: Answer, folder: Path) -> SharedPost:
    return download_shared_video(link, folder / "video.mp4", httpx.MockTransport(answer))


@pytest.mark.parametrize("form", ["reel", "reels", "p"])
def test_an_instagram_link_gives_the_video_and_its_numbers(form: str, tmp_path: Path) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.host == "www.instagram.com":
            assert request.url.query == b"", "tells Instagram who shared the link"
            assert request.headers["accept"] == "text/html"
            return httpx.Response(200, text=instagram_page())
        assert str(request.url) == REEL_VIDEO
        return httpx.Response(200, content=b"video")

    post = fetch(REEL.replace("reel", form) + "?igsh=me", answer, tmp_path)
    assert (post.username, post.id, post.caption) == ("some.hiker", "DgzX1y-_l", "Zu früh bewertet")
    assert (post.views, post.likes, post.comments) == (None, 15, 3)
    assert (tmp_path / "video.mp4").read_bytes() == b"video"
    assert "secret" not in repr(post) + post.model_dump_json()


def test_a_short_tiktok_link_leads_to_the_video(tmp_path: Path) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.host == "vm.tiktok.com":
            return httpx.Response(301, headers={"location": f"{TIKTOK}?_t=me"})
        if request.url.host == "www.tiktok.com":
            cookie = {"set-cookie": "visitor=1; Domain=.tiktok.com; Path=/"}
            return httpx.Response(200, text=tiktok_page(), headers=cookie)
        assert request.headers["cookie"] == "visitor=1", "TikTok refuses the video without it"
        return httpx.Response(200, content=b"video")

    post = fetch("https://vm.tiktok.com/ZNabc/", answer, tmp_path)
    assert (post.id, post.link, post.caption) == ("77250901", TIKTOK, "Nur Steine")
    assert (post.views, post.likes, post.comments, post.shares) == (239, 19, 0, 1)


@pytest.mark.parametrize(
    "link",
    [
        "https://example.org/reel/DgzX1y/",
        "https://instagram.com.example.org/reel/DgzX1y/",
        "https://notinstagram.com/reel/DgzX1y/",
        "http://www.instagram.com/reel/DgzX1y/",
        "file:///etc/hosts",
        "no link",
    ],
)
def test_no_other_host_is_contacted(link: str, tmp_path: Path) -> None:
    with pytest.raises(SharedPostError):
        fetch(link, lambda request: pytest.fail("contacted a host"), tmp_path)


@pytest.mark.parametrize("target", ["https://example.org/x", "http://localhost/x"])
def test_neither_redirect_nor_page_leads_to_another_host(target: str, tmp_path: Path) -> None:
    def redirect(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "vm.tiktok.com"
        return httpx.Response(302, headers={"location": target})

    def foreign_video(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "www.instagram.com"
        return httpx.Response(200, text=instagram_page(video=target))

    for link, answer in (("https://vm.tiktok.com/ZNabc/", redirect), (REEL, foreign_video)):
        with pytest.raises(SharedPostError, match="outside"):
            fetch(link, answer, tmp_path)


@pytest.mark.parametrize(
    "text",
    [
        instagram_page(username="../../notes"),
        page({"code": "DgzX1y-_l", "user": {"username": "hiker"}, "taken_at": 1}),
        "<title>Login</title>",
    ],
    ids=["unsafe name", "photo", "login page"],
)
def test_a_page_without_a_usable_video_is_refused(text: str, tmp_path: Path) -> None:
    with pytest.raises(SharedPostError, match="no video"):
        fetch(REEL, lambda request: httpx.Response(200, text=text), tmp_path)


def test_a_download_stops_at_the_size_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(shared_post, "MAX_PAGE_BYTES", 10)
    with pytest.raises(SharedPostError, match="too large"):
        fetch(REEL, lambda request: httpx.Response(200, content=b"x" * 11), tmp_path)


def test_a_link_becomes_a_review_folder_with_the_numbers_beside_it(
    reel: Path, tmp_path: Path
) -> None:
    def download(link: str, destination: Path) -> SharedPost:
        shutil.copyfile(reel, destination)
        return fetch(link, lambda request: httpx.Response(200, text=instagram_page()), tmp_path)

    _, review = watch_link(REEL, tmp_path, download)
    assert review.folder == tmp_path / "artifacts/inspiration/@some.hiker/DgzX1y-_l"
    assert (review.folder / "caption.txt").read_text(encoding="utf-8") == "Zu früh bewertet"
    assert not list(review.folder.glob("*.mp4"))
    numbers = json.loads(review.folder.with_suffix(".json").read_text(encoding="utf-8"))
    assert numbers["likes"] == 15
    assert "secret" not in str(numbers)
