"""Reels of other accounts as review folders, to see how they work."""

import tempfile
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from statistics import median

from hikepost.config import artifacts_directory
from hikepost.domain.models import StrictModel
from hikepost.pipeline.inspiration import REPORT_DIRECTORY, settled_reels
from hikepost.pipeline.review import Review, ReviewError, write_review
from hikepost.platforms.instagram import (
    InstagramClient,
    InstagramCredentials,
    InstagramError,
    PublicMedia,
    download_media,
)
from hikepost.platforms.shared_post import SharedPost, download_shared_video

SUMMARY_FILE = "reels.json"


class WatchedReel(StrictModel):
    permalink: str | None
    published: datetime
    views: int
    likes: int | None
    comments: int | None
    # Relative to the summary; None where Meta gives no video or it is too long to review.
    folder: str | None


class WatchedAccount(StrictModel):
    """Numbers stay in this summary, outside the review folders, so a reviewer judges unswayed."""

    username: str
    followers: int
    usual_views: float
    fetched_at: datetime
    reels: list[WatchedReel]


def watch_account(
    client: InstagramClient,
    credentials: InstagramCredentials,
    username: str,
    count: int,
    workspace: Path,
    now: datetime,
    download: Callable[[str, Path], None] = download_media,
) -> tuple[Path, WatchedAccount]:
    """Review folders of the account's `count` most viewed reels that come with a video.

    More viewed reels without one are listed too. The videos themselves are not kept.
    """
    name = username.strip().removeprefix("@").lower()
    account = client.public_account(credentials.user_id, name)
    if account is None:
        raise InstagramError(f"Meta does not show @{name}: personal, age-gated or unknown")
    ranked = sorted(settled_reels(account, now), key=lambda item: item[1], reverse=True)
    if not ranked:
        raise InstagramError(f"@{name} has no recent reels with view counts")
    directory = artifacts_directory(workspace) / REPORT_DIRECTORY / f"@{name}"
    reels: list[WatchedReel] = []
    for reel, views in ranked:
        if sum(1 for item in reels if item.folder) == count:
            break
        reels.append(
            WatchedReel(
                permalink=reel.permalink,
                published=reel.timestamp,
                views=views,
                likes=reel.like_count,
                comments=reel.comments_count,
                folder=_write_folder(reel, directory, download),
            )
        )
    if not any(reel.folder for reel in reels):
        raise InstagramError(f"Meta gives no video for the reels of @{name}")
    watched = WatchedAccount(
        username=name,
        followers=account.followers_count,
        usual_views=median(views for _, views in ranked),
        fetched_at=now,
        reels=reels,
    )
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / SUMMARY_FILE
    path.write_text(watched.model_dump_json(indent=2), encoding="utf-8")
    return path, watched


def watch_link(
    link: str,
    workspace: Path,
    download: Callable[[str, Path], SharedPost] = download_shared_video,
) -> tuple[SharedPost, Review]:
    """Review folder of the video behind a link, with its numbers in a file of the same name.

    The video itself is not kept.
    """
    with tempfile.TemporaryDirectory() as temporary:
        video = Path(temporary) / "video.mp4"
        post = download(link, video)
        directory = artifacts_directory(workspace) / REPORT_DIRECTORY / f"@{post.username}"
        review = write_review(video, directory / post.id, caption=post.caption)
    (directory / f"{post.id}.json").write_text(post.model_dump_json(indent=2), encoding="utf-8")
    return post, review


def _write_folder(
    reel: PublicMedia, directory: Path, download: Callable[[str, Path], None]
) -> str | None:
    name = reel.shortcode
    if reel.media_url is None or name is None:
        return None
    with tempfile.TemporaryDirectory() as temporary:
        video = Path(temporary) / f"{name}.mp4"
        download(reel.media_url, video)
        try:
            write_review(video, directory / name, caption=reel.caption)
        except ReviewError:
            return None
    return name
