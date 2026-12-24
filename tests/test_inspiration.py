"""A wrong baseline or window would silently hide or repeat reels, so both are tested."""

from datetime import UTC, datetime, timedelta

import pytest

from hikepost.pipeline.inspiration import MAX_PER_ACCOUNT, account_outliers
from hikepost.platforms.instagram import InstagramClient, InstagramError, PublicAccount

NOW = datetime(2030, 5, 20, 8, tzinfo=UTC)


def account(*reels: tuple[float, int | None]) -> PublicAccount:
    """Reels as (age in days, views)."""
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
                    }
                    for age, views in reels
                ]
            },
        }
    )


USUAL: list[tuple[float, int | None]] = [(20 + day, 1_000) for day in range(6)]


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
    reels = account((3, 50_000), (4, 60_000), (5, 70_000), *USUAL)
    assert len(account_outliers(reels, NOW, 7)) == MAX_PER_ACCOUNT


def test_username_cannot_change_the_query() -> None:
    with InstagramClient("token") as client, pytest.raises(InstagramError):
        client.public_account("1", "a){id},x(b")
