from datetime import UTC, datetime
from pathlib import Path

from hikepost.config import MAX_CAROUSEL_SLIDES, MIN_CAROUSEL_SLIDES
from hikepost.domain.models import PostPackage, PostState, Publication, transition_post
from hikepost.hosting.b2 import B2Client, MediaHostError
from hikepost.pipeline.render import slide_file_name
from hikepost.platforms.instagram import (
    CarouselItem,
    InstagramClient,
    InstagramCredentials,
    InstagramError,
)
from hikepost.storage.posts import PostRepository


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
