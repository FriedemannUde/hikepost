"""Wrong baselines, windows or filters would silently hide or repeat reels, so they are tested."""

from datetime import UTC, datetime, timedelta
from typing import cast

import pytest

from hikepost.pipeline.inspiration import (
    MAX_PER_ACCOUNT,
    Inspiration,
    account_outliers,
    find_inspiration,
)
from hikepost.platforms.instagram import (
    InstagramClient,
    InstagramCredentials,
    InstagramError,
    PublicAccount,
)

NOW = datetime(2030, 5, 20, 8, tzinfo=UTC)


def account(
    *reels: tuple[float, int | None], likes: dict[float, int | None] | None = None
) -> PublicAccount:
    """Reels as (age in days, views), liked by 4 % of viewers unless `likes` says otherwise."""
    return PublicAccount.model_validate(
        {
            "username": "hiker",
            "followers_count": 100,
            "media": {
                "data": [
                    {
                        "media_product_type": "REELS",
                        "timestamp": (NOW - timedelta(days=age)).isoformat(),
                        "view_count": views,
                        "like_count": (likes or {}).get(age, (views or 0) // 25),
                    }
                    for age, views in reels
                ]
            },
        }
    )


USUAL: list[tuple[float, int | None]] = [(20 + day, 1_000) for day in range(6)]


class FakeInstagram:
    def __init__(self, shown: PublicAccount) -> None:
        self.shown = shown

    def public_account(self, user_id: str, username: str) -> PublicAccount | None:
        return self.shown if username == self.shown.username else None


def inspiration(shown: PublicAccount) -> Inspiration:
    client = cast(InstagramClient, FakeInstagram(shown))
    return find_inspiration(
        client, InstagramCredentials("token", "1", "me"), ["hiker", "private"], NOW, 7
    )


def test_outlier_is_measured_against_the_other_reels() -> None:
    (outlier,) = account_outliers(account((4, 50_000), *USUAL), NOW, 7)
    assert outlier.usual_views == 1_000
    assert outlier.factor == 50


def test_weekly_runs_cover_each_reel_once() -> None:
    reels = account((4, 50_000), *USUAL)
    runs = [account_outliers(reels, NOW + timedelta(weeks=week), 7) for week in range(-1, 3)]
    assert [len(run) for run in runs] == [0, 1, 0, 0]


def test_young_ordinary_and_unmeasured_reels_are_left_out() -> None:
    assert account_outliers(account((1, 90_000), (4, 2_000), (5, None), *USUAL), NOW, 7) == []
    assert account_outliers(account((4, 50_000), *USUAL[:4]), NOW, 7) == []


def test_one_account_cannot_fill_the_list() -> None:
    found = inspiration(account((3, 50_000), (4, 60_000), (5, 70_000), *USUAL))
    assert len(found.outliers) == MAX_PER_ACCOUNT


def test_promoted_reels_are_listed_apart() -> None:
    found = inspiration(account((4, 50_000), (5, 90_000), *USUAL, likes={5: 90}))
    assert [item.views for item in found.outliers] == [50_000]
    assert [item.views for item in found.probably_promoted] == [90_000]


def test_hidden_likes_do_not_count_as_promotion() -> None:
    found = inspiration(account((4, 50_000), *USUAL, likes={4: None}))
    assert len(found.outliers) == 1


def test_accounts_without_a_result_are_named() -> None:
    found = inspiration(account(*[(age, None) for age, _ in USUAL]))
    assert (found.unmeasured, found.unavailable) == (["hiker"], ["private"])


def test_username_cannot_change_the_query() -> None:
    with InstagramClient("token") as client, pytest.raises(InstagramError):
        client.public_account("1", "a){id},x(b")
