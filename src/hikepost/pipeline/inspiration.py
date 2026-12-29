"""Reels of other accounts that did far better than those accounts usually do."""

from collections.abc import Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import chain
from pathlib import Path
from statistics import median

from hikepost.config import artifacts_directory
from hikepost.platforms.instagram import (
    InstagramClient,
    InstagramCredentials,
    PublicAccount,
    PublicMedia,
)

ACCOUNTS_FILE = "inspiration-accounts.txt"
REPORT_DIRECTORY = "inspiration"
# Views of a younger reel still climb too fast to compare.
SETTLED_AFTER = timedelta(days=2)
MIN_BASELINE_REELS = 5
MIN_FACTOR = 3.0
MIN_VIEWS = 10_000
# Views include paid ones. Promoted reels show in likes that stay far behind the views.
MIN_LIKE_RATE_SHARE = 0.25
MAX_PER_ACCOUNT = 2
MAX_OUTLIERS = 10
PARALLEL_REQUESTS = 4
MAX_CAPTION_LENGTH = 160
REEL_URL_PREFIX = "https://www.instagram.com/"


class InspirationError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class Outlier:
    username: str
    followers: int
    reel: PublicMedia
    views: int
    usual_views: float
    # Likes per view; None where the owner hides them.
    like_rate: float | None
    usual_like_rate: float | None

    @property
    def factor(self) -> float:
        return self.views / self.usual_views

    @property
    def probably_promoted(self) -> bool:
        return (
            self.like_rate is not None
            and self.usual_like_rate is not None
            and self.like_rate < MIN_LIKE_RATE_SHARE * self.usual_like_rate
        )


@dataclass(frozen=True, slots=True)
class Inspiration:
    outliers: list[Outlier]
    probably_promoted: list[Outlier]
    # Accounts with too few reels that carry views, so nothing to compare.
    unmeasured: list[str]
    # Accounts Meta does not show: personal, renamed or mistyped.
    unavailable: list[str]


def accounts_path(workspace: Path) -> Path:
    return artifacts_directory(workspace) / ACCOUNTS_FILE


def load_accounts(workspace: Path) -> list[str]:
    """One username per line; `#` starts a comment."""
    path = accounts_path(workspace)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        raise InspirationError(f"List one Instagram username per line in {path}") from None
    names = [line.split("#", 1)[0].strip().removeprefix("@").lower() for line in lines]
    accounts = list(dict.fromkeys(name for name in names if name))
    if not accounts:
        raise InspirationError(f"{path} lists no accounts")
    return accounts


def find_inspiration(
    client: InstagramClient,
    credentials: InstagramCredentials,
    usernames: Sequence[str],
    now: datetime,
    days: int,
) -> Inspiration:
    with ThreadPoolExecutor(PARALLEL_REQUESTS) as pool:
        accounts = list(
            pool.map(lambda name: client.public_account(credentials.user_id, name), usernames)
        )
    shown = [account for account in accounts if account is not None]
    found = [account_outliers(account, now, days) for account in shown]
    organic = [
        [outlier for outlier in outliers if not outlier.probably_promoted][:MAX_PER_ACCOUNT]
        for outliers in found
    ]
    return Inspiration(
        outliers=_strongest_first(chain.from_iterable(organic))[:MAX_OUTLIERS],
        probably_promoted=_strongest_first(
            outlier for outliers in found for outlier in outliers if outlier.probably_promoted
        ),
        unmeasured=[
            account.username
            for account in shown
            if len(settled_reels(account, now)) <= MIN_BASELINE_REELS
        ],
        unavailable=[
            name for name, account in zip(usernames, accounts, strict=True) if account is None
        ],
    )


def account_outliers(account: PublicAccount, now: datetime, days: int) -> list[Outlier]:
    """The account's outliers of the `days` before the settling time, strongest first, so that
    runs `days` apart cover every reel once."""
    oldest = now - SETTLED_AFTER - timedelta(days=days)
    settled = settled_reels(account, now)
    outliers = []
    for reel, views in settled:
        others = [(other, count) for other, count in settled if other is not reel]
        if reel.timestamp <= oldest or views < MIN_VIEWS or len(others) < MIN_BASELINE_REELS:
            continue
        usual = max(median(count for _, count in others), 1)
        if views < MIN_FACTOR * usual:
            continue
        rates = [rate for other, count in others if (rate := _like_rate(other, count)) is not None]
        outliers.append(
            Outlier(
                username=account.username,
                followers=account.followers_count,
                reel=reel,
                views=views,
                usual_views=usual,
                like_rate=_like_rate(reel, views),
                usual_like_rate=median(rates) if rates else None,
            )
        )
    return _strongest_first(outliers)


def settled_reels(account: PublicAccount, now: datetime) -> list[tuple[PublicMedia, int]]:
    """Reels old enough to compare, with their views."""
    return [
        (reel, reel.view_count)
        for reel in account.media.data
        if reel.view_count is not None and reel.timestamp <= now - SETTLED_AFTER
    ]


def _like_rate(reel: PublicMedia, views: int) -> float | None:
    return reel.like_count / views if reel.like_count is not None and views else None


def _strongest_first(outliers: Iterable[Outlier]) -> list[Outlier]:
    return sorted(outliers, key=lambda item: item.factor, reverse=True)


def save_report(inspiration: Inspiration, workspace: Path, now: datetime, days: int) -> Path:
    path = artifacts_directory(workspace) / REPORT_DIRECTORY / f"{now.date().isoformat()}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_report(inspiration, now, days), encoding="utf-8")
    return path


def _report(inspiration: Inspiration, now: datetime, days: int) -> str:
    newest = now - SETTLED_AFTER
    oldest = newest - timedelta(days=days)
    lines = [f"# Reel-Ausreißer {oldest:%d.%m.} bis {newest:%d.%m.%Y}", ""]
    if not inspiration.outliers:
        lines += ["Kein Reel lief deutlich besser als für sein Konto üblich.", ""]
    for rank, item in enumerate(inspiration.outliers, start=1):
        lines += [
            f"## {rank}. {item.factor:.0f}× mehr Aufrufe als üblich: @{item.username}",
            "",
            f"- {_number(item.views)} Aufrufe (üblich {_number(item.usual_views)}), "
            f"{_number(item.followers)} Follower, {item.reel.timestamp:%d.%m.%Y}",
            f"- {_likes(item)}, {_number(item.reel.comments_count or 0)} Kommentare",
            f"- {_link(item.reel)}",
            f"- Caption: {_plain(item.reel.caption) or 'keine'}",
            "",
        ]
    if inspiration.probably_promoted:
        lines += ["## Vermutlich beworben, deshalb nicht gewertet", ""]
        lines += [
            f"- @{item.username}: {_number(item.views)} Aufrufe, {_likes(item)}, {_link(item.reel)}"
            for item in inspiration.probably_promoted
        ]
        lines += [""]
    if inspiration.unmeasured:
        lines += ["Zu wenige Reels mit Aufrufzahlen: " + ", ".join(inspiration.unmeasured), ""]
    if inspiration.unavailable:
        lines += ["Nicht abrufbar: " + ", ".join(inspiration.unavailable), ""]
    return "\n".join(lines)


def _number(value: float) -> str:
    return f"{value:,.0f}".replace(",", ".")


def _likes(item: Outlier) -> str:
    if item.reel.like_count is None or item.like_rate is None:
        return "Likes verborgen"
    usual = "" if item.usual_like_rate is None else f", üblich {_percent(item.usual_like_rate)}"
    return f"{_number(item.reel.like_count)} Likes ({_percent(item.like_rate)}{usual})"


def _percent(share: float) -> str:
    return f"{share * 100:.1f} %".replace(".", ",")


def _link(reel: PublicMedia) -> str:
    link = reel.permalink or ""
    return f"<{link}>" if link.startswith(REEL_URL_PREFIX) and ">" not in link else "kein Link"


def _plain(caption: str) -> str:
    """Captions are foreign text: one short line without Markdown or HTML syntax."""
    text = " ".join(caption.split()).translate(str.maketrans("", "", "<>[]`*\\"))
    return text if len(text) <= MAX_CAPTION_LENGTH else text[:MAX_CAPTION_LENGTH] + "…"
