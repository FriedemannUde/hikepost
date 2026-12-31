"""Finished reels on disk: `artifacts/reels/<state>/<number> <title>/`.

The state is the folder a reel lies in, so changing it is a single rename and no file name
carries a state, number or title.
"""

import re
import unicodedata
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from hikepost.config import artifacts_directory

CAPTION_FILE = "caption.txt"
# The chosen one of several covers.
COVER_FILE = "cover.jpg"
VIDEO_FILES = ("reel.mp4", "reel.mov")
EXTRAS_DIRECTORY = "extras"
_KNOWN_FILE = re.compile(r"(caption|tiktok|youtube)\.txt|cover( \(.+\))?\.jpg|reel\.(mp4|mov)")
_NUMBER = re.compile(r"(\d{2,}[a-z]?) ")


class ReelLibraryError(Exception):
    pass


class ReelState(StrEnum):
    OPEN = "open"
    POSTED = "posted"
    SHELVED = "shelved"


@dataclass(frozen=True, slots=True)
class Reel:
    state: ReelState
    folder: Path

    @property
    def name(self) -> str:
        # Finder and other apps store umlauts decomposed.
        return unicodedata.normalize("NFC", self.folder.name)

    @property
    def number(self) -> str | None:
        match = _NUMBER.match(self.name)
        return match[1] if match else None

    @property
    def edits_project(self) -> str:
        """The name its project in Edits should have: Edits has no folders to file it in."""
        return f"{self.state} {self.name}"

    def missing(self) -> list[str]:
        """What a complete reel has and this one lacks; a shelved one needs nothing."""
        if self.state is ReelState.SHELVED:
            return []
        present = {path.name for path in self.folder.iterdir()}
        return [
            names[0]
            for names in ((CAPTION_FILE,), (COVER_FILE,), VIDEO_FILES)
            if present.isdisjoint(names)
        ]

    def misplaced(self) -> list[str]:
        """Files and folders outside the fixed names, which belong into `extras/`."""
        return sorted(
            path.name
            for path in self.folder.iterdir()
            if not path.name.startswith(".")
            and path.name != EXTRAS_DIRECTORY
            and not _KNOWN_FILE.fullmatch(path.name)
        )


class ReelLibrary:
    def __init__(self, workspace: Path) -> None:
        self._root = artifacts_directory(workspace) / "reels"

    def reels(self) -> list[Reel]:
        return [
            Reel(state, folder)
            for state in ReelState
            if (self._root / state).is_dir()
            for folder in sorted((self._root / state).iterdir())
            if folder.is_dir() and not folder.name.startswith(".")
        ]

    def find(self, reference: str) -> Reel:
        """The reel with this number or full name."""
        wanted = unicodedata.normalize("NFC", reference).strip()
        found = [reel for reel in self.reels() if wanted in (reel.number, reel.name)]
        if not found:
            raise ReelLibraryError(f"No reel {wanted!r}; see `hikepost reel list`")
        if len(found) > 1:
            listed = ", ".join(f"{reel.state}/{reel.name}" for reel in found)
            raise ReelLibraryError(f"{wanted!r} names several reels: {listed}")
        return found[0]

    def mark(self, reference: str, state: ReelState) -> Reel:
        reel = self.find(reference)
        if reel.state is state:
            return reel
        target = self._root / state / reel.folder.name
        target.parent.mkdir(exist_ok=True)
        reel.folder.rename(target)
        return Reel(state, target)
