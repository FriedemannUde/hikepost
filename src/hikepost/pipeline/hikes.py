from dataclasses import dataclass
from pathlib import Path

from hikepost.config import HikePaths, artifacts_directory, hike_paths
from hikepost.pipeline.text import clean_notes
from hikepost.storage.posts import PostRepository


@dataclass(frozen=True, slots=True)
class HikeStatus:
    name: str
    input_files: int
    has_notes: bool
    post_state: str | None


def create_hike(paths: HikePaths) -> None:
    paths.input.mkdir(mode=0o700, parents=True, exist_ok=True)


def write_notes(paths: HikePaths, text: str) -> Path:
    notes = clean_notes(text)
    if not notes:
        raise ValueError("Notes are empty")
    create_hike(paths)
    paths.notes.write_text(notes + "\n", encoding="utf-8")
    paths.notes.chmod(0o600)
    return paths.notes


def list_hikes(workspace: Path) -> list[HikeStatus]:
    root = artifacts_directory(workspace)
    if not root.is_dir():
        return []
    statuses: list[HikeStatus] = []
    for directory in sorted(path for path in root.iterdir() if (path / "input").is_dir()):
        paths = hike_paths(workspace, directory.name)
        repository = PostRepository(paths.output)
        statuses.append(
            HikeStatus(
                name=paths.name,
                input_files=sum(1 for path in paths.input.iterdir() if path.is_file()),
                has_notes=paths.notes.is_file(),
                post_state=repository.load().state.value if repository.exists() else None,
            )
        )
    return statuses
