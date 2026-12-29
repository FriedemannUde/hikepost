"""Links and names come from other accounts: they must not reach other hosts or folders."""

import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import httpx
import pytest

from hikepost.pipeline.watch import watch_account
from hikepost.platforms import instagram
from hikepost.platforms.instagram import (
    InstagramClient,
    InstagramCredentials,
    InstagramError,
    PublicAccount,
    PublicMedia,
    download_media,
)

LINK = "https://scontent.cdninstagram.com/reel.mp4"
NOW = datetime(2030, 5, 20, 8, tzinfo=UTC)


@pytest.mark.parametrize(
    "url",
    [
        "http://scontent.cdninstagram.com/reel.mp4",
        "https://cdninstagram.com.example.org/reel.mp4",
        "https://example.org/reel.mp4?host=.fbcdn.net",
        "file:///etc/hosts",
        "https://scontent.cdninstagram.com:port/reel.mp4",
    ],
)
def test_only_metas_media_hosts_are_fetched(url: str, tmp_path: Path) -> None:
    transport = httpx.MockTransport(lambda request: pytest.fail("contacted a host"))
    with pytest.raises(InstagramError):
        download_media(url, tmp_path / "reel.mp4", transport)


def test_a_download_sends_no_token_and_follows_no_redirect(tmp_path: Path) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        assert "authorization" not in request.headers
        return httpx.Response(302, headers={"location": "https://example.org"})

    with pytest.raises(InstagramError, match="302"):
        download_media(LINK, tmp_path / "reel.mp4", httpx.MockTransport(answer))


def test_a_download_stops_at_the_size_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(instagram, "MAX_DOWNLOAD_BYTES", 10)
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=b"x" * 11))
    with pytest.raises(InstagramError, match="too large"):
        download_media(LINK, tmp_path / "reel.mp4", transport)


@pytest.mark.parametrize(
    ("permalink", "name"),
    [
        ("https://www.instagram.com/reel/DgzX1y-_l/", "DgzX1y-_l"),
        ("https://www.instagram.com/some.name/reel/DgzX1y/", "DgzX1y"),
        ("https://www.instagram.com/reel/../../notes/", None),
        ("https://example.org/reel/DgzX1y/", None),
        (None, None),
    ],
)
def test_a_link_names_a_folder_only_if_it_is_safe(permalink: str | None, name: str | None) -> None:
    media = PublicMedia(media_product_type="REELS", timestamp=NOW, permalink=permalink)
    assert media.shortcode == name


def test_a_signed_link_is_not_shown() -> None:
    media = PublicMedia(media_product_type="REELS", timestamp=NOW, media_url=LINK)
    assert LINK not in repr(media)


class FakeInstagram:
    def public_account(self, user_id: str, username: str) -> PublicAccount:
        reels = [("music", 900, None), ("usual", 100, LINK), ("strong", 500, LINK)]
        return PublicAccount.model_validate(
            {
                "username": username,
                "followers_count": 7,
                "media": {
                    "data": [
                        {
                            "permalink": f"https://www.instagram.com/reel/{code}/",
                            "media_product_type": "REELS",
                            "timestamp": "2030-05-01T08:00:00+0000",
                            "caption": f"caption of {code}",
                            "view_count": views,
                            "media_url": link,
                        }
                        for code, views, link in reels
                    ]
                },
            }
        )


def test_the_most_viewed_reels_with_a_video_become_review_folders(
    reel: Path, tmp_path: Path
) -> None:
    downloads: list[Path] = []

    def download(url: str, destination: Path) -> None:
        shutil.copyfile(reel, destination)
        downloads.append(destination)

    path, watched = watch_account(
        cast(InstagramClient, FakeInstagram()),
        InstagramCredentials("token", "1", "me"),
        " @Hiker",
        1,
        tmp_path,
        NOW,
        download,
    )
    assert path == tmp_path.resolve() / "artifacts/inspiration/@hiker/reels.json"
    assert [(item.views, item.folder) for item in watched.reels] == [(900, None), (500, "strong")]
    assert LINK not in path.read_text(encoding="utf-8")
    folder = path.parent / "strong"
    assert (folder / "caption.txt").read_text(encoding="utf-8") == "caption of strong"
    assert not any("500" in file.read_text(encoding="utf-8") for file in folder.glob("*.json"))
    assert [video.exists() for video in downloads] == [False]
