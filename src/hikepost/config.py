from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class AppPaths:
    workspace: Path
    output_root: Path | None = None

    @property
    def posts(self) -> Path:
        if self.output_root is not None:
            return self.output_root
        return self.workspace / "artifacts" / "output"

    def create(self) -> None:
        self.posts.mkdir(parents=True, exist_ok=True)
        self.posts.chmod(0o700)


def tile_cache_directory() -> Path:
    return Path.home() / "Library" / "Caches" / "hikepost" / "tiles"


def paths_for_workspace(workspace: Path, output_root: Path | None = None) -> AppPaths:
    resolved_workspace = workspace.resolve()
    if output_root is not None:
        return AppPaths(
            workspace=resolved_workspace,
            output_root=output_root.resolve(),
        )
    return AppPaths(
        workspace=resolved_workspace,
        output_root=resolved_workspace / "artifacts" / "output",
    )
