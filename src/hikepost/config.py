import unicodedata
from dataclasses import dataclass
from pathlib import Path

LANGUAGE = "de-DE"
NOTES_FILE = "notes.md"
# Optional author-set route totals; see RouteFigures.
ROUTE_FIGURES_FILE = "route.json"
# At the output root: Safari lets a local page load files only from its folder and below.
REVIEW_PAGE_FILE = "review.html"
MAX_HIKE_NAME_LENGTH = 80
# Instagram's carousel limits, for the Graph API as for the app.
MIN_CAROUSEL_SLIDES = 2
MAX_CAROUSEL_SLIDES = 20
# Ascent and descent closer than this mean the route ends near its start height (a loop or
# out-and-back); slide and facts then show one "Höhenmeter" figure instead of both.
ELEVATION_LOOP_TOLERANCE_M = 100
FORBIDDEN_NAME_CHARACTERS = frozenset('/\\:*?"<>|')


class InvalidHikeNameError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class HikePaths:
    name: str
    root: Path

    @property
    def input(self) -> Path:
        return self.root / "input"

    @property
    def output(self) -> Path:
        return self.root / "output"

    @property
    def notes(self) -> Path:
        return self.input / NOTES_FILE


def artifacts_directory(workspace: Path) -> Path:
    return workspace.resolve() / "artifacts"


def hike_paths(workspace: Path, name: str) -> HikePaths:
    clean = unicodedata.normalize("NFC", name).strip()
    if (
        not clean
        or len(clean) > MAX_HIKE_NAME_LENGTH
        or not clean.isprintable()
        or clean.startswith(".")
        or any(character in FORBIDDEN_NAME_CHARACTERS for character in clean)
    ):
        raise InvalidHikeNameError(f"Invalid hike name: {name!r}")
    return HikePaths(name=clean, root=artifacts_directory(workspace) / clean)


def brand_profile_path(workspace: Path) -> Path:
    return workspace.resolve() / "config" / "brand-profile.md"


def edits_media_directory(hike_name: str) -> Path:
    # Edits runs sandboxed and reads files only below ~/Movies.
    return Path.home() / "Movies" / "hikepost" / hike_name


def cache_directory(name: str) -> Path:
    return Path.home() / "Library" / "Caches" / "hikepost" / name
