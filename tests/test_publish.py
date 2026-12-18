"""Publishing cannot be undone, so its guards are tested."""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import httpx
import pytest

from hikepost.config import MAX_CAROUSEL_SLIDES
from hikepost.domain.models import PostPackage, PostState, Publication, Slide
from hikepost.hosting.b2 import B2Client
from hikepost.pipeline.publish import PublishError, publish_post
from hikepost.platforms.instagram import (
    CarouselItem,
    InstagramClient,
    InstagramCredentials,
    InstagramError,
)
from hikepost.storage.posts import PostRepository

CREDENTIALS = InstagramCredentials(access_token="secret-token", user_id="1", username="hiker")


class FakeHost:
    @contextmanager
    def staged(self, files: Sequence[Path]) -> Iterator[list[str]]:
        yield [f"https://host.example/{path.name}" for path in files]


class FakeInstagram:
    def __init__(self, repository: PostRepository, status: str = "FINISHED") -> None:
        self.repository = repository
        self.status = status
        self.fail_on_publish = False
        self.published: list[str] = []

    def create_carousel(self, user_id: str, items: Sequence[CarouselItem], caption: str) -> str:
        return "100"

    def container_status(self, container_id: str) -> str:
        return self.status

    def wait_until_ready(self, container_id: str) -> None:
        pass

    def publish(self, user_id: str, container_id: str) -> str:
        saved = self.repository.load().publication
        assert saved is not None and saved.container_id == container_id
        if self.fail_on_publish:
            raise InstagramError("connection lost")
        self.published.append(container_id)
        return "200"

    def permalink(self, media_id: str) -> str | None:
        return "https://instagram.example/p/1"


@pytest.fixture
def repository(tmp_path: Path) -> PostRepository:
    (tmp_path / "rendered").mkdir()
    for ordinal in (1, 2):
        (tmp_path / "rendered" / f"{ordinal:02d}.jpg").touch()
    return PostRepository(tmp_path)


def post(state: PostState, publication: Publication | None = None, slides: int = 2) -> PostPackage:
    return PostPackage(
        post_id="hike-1",
        title="Tour",
        source_folder_name="input",
        source_fingerprint="f",
        created_at=datetime.now(UTC),
        state=state,
        assets=[],
        evidence=[],
        caption="Caption",
        slides=[
            Slide(ordinal=ordinal, asset_id=f"asset-{ordinal}", role="photo", alt_text="Foto")
            for ordinal in range(1, slides + 1)
        ],
        questions=[],
        publication=publication,
    )


def publish(
    package: PostPackage, repository: PostRepository, instagram: FakeInstagram
) -> PostPackage:
    return publish_post(
        package,
        repository,
        cast(B2Client, FakeHost()),
        cast(InstagramClient, instagram),
        CREDENTIALS,
    )


def test_approved_post_is_published_once_its_container_is_recorded(
    repository: PostRepository,
) -> None:
    instagram = FakeInstagram(repository)
    publish(post(PostState.APPROVED), repository, instagram)
    assert instagram.published == ["100"]
    assert repository.load().state == PostState.PUBLISHED


def test_a_full_carousel_is_published(repository: PostRepository) -> None:
    for ordinal in range(3, MAX_CAROUSEL_SLIDES + 1):
        (repository.directory / "rendered" / f"{ordinal:02d}.jpg").touch()
    instagram = FakeInstagram(repository)
    publish(post(PostState.APPROVED, slides=MAX_CAROUSEL_SLIDES), repository, instagram)
    assert instagram.published == ["100"]


@pytest.mark.parametrize("state", [state for state in PostState if state != PostState.APPROVED])
def test_only_approved_posts_are_published(repository: PostRepository, state: PostState) -> None:
    instagram = FakeInstagram(repository)
    with pytest.raises(PublishError, match="only approved"):
        publish(post(state), repository, instagram)
    assert instagram.published == []


def test_rerun_after_a_crash_does_not_post_twice(repository: PostRepository) -> None:
    instagram = FakeInstagram(repository)
    instagram.fail_on_publish = True
    with pytest.raises(InstagramError):
        publish(post(PostState.APPROVED), repository, instagram)

    # The request went through although its response was lost.
    rerun = FakeInstagram(repository, status="PUBLISHED")
    with pytest.raises(PublishError, match="already published"):
        publish(repository.load(), repository, rerun)
    assert rerun.published == []


def test_error_messages_contain_neither_token_nor_url() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        message = "bad secret-token for https://host.example/a?Authorization=x"
        return httpx.Response(400, json={"error": {"code": 1, "message": message}})

    client = InstagramClient(CREDENTIALS.access_token)
    client._http = httpx.Client(
        base_url="https://graph.example", transport=httpx.MockTransport(respond)
    )
    with client, pytest.raises(InstagramError) as error:
        client.username("1")
    assert "secret-token" not in str(error.value)
    assert "host.example" not in str(error.value)
