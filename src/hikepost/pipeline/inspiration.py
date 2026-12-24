"""Reels of other accounts that did far better than those accounts usually do."""

from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta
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

    @property
    def factor(self) -> float:
        return self.views / self.usual_views


@dataclass(frozen=True, slots=True)
class Inspiration:
    outliers: list[Outlier]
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
    outliers = [
        outlier
        for account in accounts
        if account is not None
        for outlier in account_outliers(account, now, days)
    ]
    return Inspiration(
        outliers=sorted(outliers, key=lambda item: item.factor, reverse=True)[:MAX_OUTLIERS],
        unavailable=[
            name for name, account in zip(usernames, accounts, strict=True) if account is None
        ],
    )


def account_outliers(account: PublicAccount, now: datetime, days: int) -> list[Outlier]:
    """The account's best reels of the `days` before the settling time, so that runs `days`
    apart cover every reel once."""
    newest = now - SETTLED_AFTER
    oldest = newest - timedelta(days=days)
    settled = [
        (reel, reel.view_count)
        for reel in account.media.data
        if reel.view_count is not None and reel.timestamp <= newest
    ]
    outliers = []
    for reel, views in settled:
        others = [count for other, count in settled if other is not reel]
        if reel.timestamp <= oldest or views < MIN_VIEWS or len(others) < MIN_BASELINE_REELS:
            continue
        usual = max(median(others), 1)
        if views >= MIN_FACTOR * usual:
            outliers.append(Outlier(account.username, account.followers_count, reel, views, usual))
    return sorted(outliers, key=lambda item: item.factor, reverse=True)[:MAX_PER_ACCOUNT]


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
        count = item.reel.like_count
        likes = "Likes verborgen" if count is None else f"{_number(count)} Likes"
        lines += [
            f"## {rank}. {item.factor:.0f}× mehr Aufrufe als üblich: @{item.username}",
            "",
            f"- {_number(item.views)} Aufrufe (üblich {_number(item.usual_views)}), "
            f"{likes}, {_number(item.followers)} Follower, {item.reel.timestamp:%d.%m.%Y}",
            f"- {_link(item.reel)}",
            f"- Caption: {_plain(item.reel.caption) or 'keine'}",
            "",
        ]
    if inspiration.unavailable:
        lines += ["Nicht abrufbar: " + ", ".join(inspiration.unavailable), ""]
    return "\n".join(lines)


def _number(value: float) -> str:
    return f"{value:,.0f}".replace(",", ".")


def _link(reel: PublicMedia) -> str:
    link = reel.permalink or ""
    return f"<{link}>" if link.startswith(REEL_URL_PREFIX) and ">" not in link else "kein Link"


def _plain(caption: str) -> str:
    """Captions are foreign text: one short line without Markdown or HTML syntax."""
    text = " ".join(caption.split()).translate(str.maketrans("", "", "<>[]`*\\"))
    return text if len(text) <= MAX_CAPTION_LENGTH else text[:MAX_CAPTION_LENGTH] + "…"
