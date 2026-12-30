import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from hikepost.config import MAX_CAROUSEL_SLIDES, MIN_CAROUSEL_SLIDES
from hikepost.domain.models import PostPackage, PostState, Publication, transition_post
from hikepost.hosting.b2 import B2Client, MediaHostError
from hikepost.media.video import check_reel, encode_reel
from hikepost.pipeline.render import slide_file_name
from hikepost.platforms.instagram import (
    CarouselItem,
    InstagramClient,
    InstagramCredentials,
    InstagramError,
)
from hikepost.storage.posts import PostRepository

MAX_CAPTION_LENGTH = 2200
MAX_HASHTAGS = 30
HASHTAG_PATTERN = re.compile(r"#\w+")
COVER_SUFFIXES = frozenset({".jpg", ".jpeg"})


class PublishError(Exception):
    pass


def slide_files(post: PostPackage, repository: PostRepository) -> list[Path]:
    """Rendered slides in display order; checks what Instagram accepts for a carousel."""
    if post.state != PostState.APPROVED:
        raise PublishError(f"Post is {post.state}; only approved posts can be published")
    if not MIN_CAROUSEL_SLIDES <= len(post.slides) <= MAX_CAROUSEL_SLIDES:
        raise PublishError(
            f"A carousel needs {MIN_CAROUSEL_SLIDES}–{MAX_CAROUSEL_SLIDES} slides, "
            f"the post has {len(post.slides)}"
        )
    files = [
        repository.directory / "rendered" / slide_file_name(post, slide)
        for slide in sorted(post.slides, key=lambda slide: slide.ordinal)
    ]
    missing = [path.name for path in files if not path.is_file()]
    if missing:
        raise PublishError(f"Rendered slides missing: {', '.join(missing)}; run `post render`")
    return files


def publish_post(
    post: PostPackage,
    repository: PostRepository,
    media_host: B2Client,
    instagram: InstagramClient,
    credentials: InstagramCredentials,
) -> PostPackage:
    files = slide_files(post, repository)
    _refuse_if_possibly_published(post, instagram)
    alt_texts = [slide.alt_text for slide in sorted(post.slides, key=lambda slide: slide.ordinal)]
    published: PostPackage | None = None
    try:
        with media_host.staged(files) as links:
            items = [
                CarouselItem(url=link, alt_text=alt_text, is_video=path.suffix == ".mp4")
                for link, alt_text, path in zip(links, alt_texts, files, strict=True)
            ]
            container_id = instagram.create_carousel(credentials.user_id, items, post.caption)
            # Recorded before publishing: a crash after publish must not lead to a second post.
            pending = post.model_copy(
                update={
                    "publication": Publication(
                        account=credentials.username, container_id=container_id
                    )
                }
            )
            repository.save(pending)
            instagram.wait_until_ready(container_id)
            media_id = instagram.publish(credentials.user_id, container_id)
            publication = Publication(
                account=credentials.username,
                container_id=container_id,
                media_id=media_id,
                permalink=_permalink(instagram, media_id),
                published_at=datetime.now(UTC),
            )
            published = transition_post(pending, PostState.PUBLISHED).model_copy(
                update={"publication": publication}
            )
            repository.save(published)
    except MediaHostError:
        if published is None:
            raise
        # Only the staging cleanup failed; the bucket lifecycle rule removes leftovers.
    return published


def check_reel_upload(
    video: Path,
    cover: Path | None,
    caption: str,
    instagram: InstagramClient,
    credentials: InstagramCredentials,
) -> None:
    """Everything that can fail before a reel is encoded and uploaded."""
    if not video.is_file():
        raise PublishError(f"No such file: {video.name}")
    if cover and (not cover.is_file() or cover.suffix.lower() not in COVER_SUFFIXES):
        raise PublishError(f"The cover must be a JPEG file: {cover.name}")
    if not 0 < len(caption) <= MAX_CAPTION_LENGTH:
        raise PublishError(f"The caption needs 1 to {MAX_CAPTION_LENGTH} characters")
    if len(HASHTAG_PATTERN.findall(caption)) > MAX_HASHTAGS:
        raise PublishError(f"Instagram takes at most {MAX_HASHTAGS} hashtags")
    check_reel(video)
    # Also stops a rerun after a publish whose response was lost.
    posted = {" ".join(media.caption.split()) for media in instagram.media(credentials.user_id)}
    if " ".join(caption.split()) in posted:
        raise PublishError(f"@{credentials.username} already has a post with this caption")


def publish_reel(
    video: Path,
    cover: Path | None,
    caption: str,
    media_host: B2Client,
    instagram: InstagramClient,
    credentials: InstagramCredentials,
) -> str | None:
    """Make a reel public and return its link. This cannot be undone here."""
    check_reel_upload(video, cover, caption, instagram, credentials)
    media_id: str | None = None
    with tempfile.TemporaryDirectory() as directory:
        encoded = Path(directory) / "reel.mp4"
        encode_reel(video, encoded)
        try:
            with media_host.staged([encoded, *([cover] if cover else [])]) as links:
                container_id = instagram.create_reel(
                    credentials.user_id, links[0], links[1] if cover else None, caption
                )
                instagram.wait_until_ready(container_id)
                media_id = instagram.publish(credentials.user_id, container_id)
        except MediaHostError:
            if media_id is None:
                raise
            # Only the staging cleanup failed; the bucket lifecycle rule removes leftovers.
    return _permalink(instagram, media_id)


def _permalink(instagram: InstagramClient, media_id: str) -> str | None:
    # The post is live at this point; a failed lookup must not lose the media ID.
    try:
        return instagram.permalink(media_id)
    except InstagramError:
        return None


def _refuse_if_possibly_published(post: PostPackage, instagram: InstagramClient) -> None:
    """An earlier run stopped after creating its carousel; publish only if it never went live."""
    if post.publication is None:
        return
    try:
        status = instagram.container_status(post.publication.container_id)
    except InstagramError as error:
        raise PublishError(
            f"Cannot tell whether an earlier run published this post ({error}); "
            "check Instagram before retrying"
        ) from None
    if status == "PUBLISHED":
        raise PublishError(
            "An earlier run already published this post; check Instagram before retrying"
        )
