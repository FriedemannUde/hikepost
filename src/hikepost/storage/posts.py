import json
import os
import tempfile
from pathlib import Path

from hikepost.ai.contracts import CreativeBrief
from hikepost.config import AppPaths
from hikepost.domain.models import PostPackage


class PostAlreadyExistsError(Exception):
    pass


class PostNotFoundError(Exception):
    pass


class PostRepository:
    def __init__(self, paths: AppPaths) -> None:
        self._paths = paths

    def post_directory(self, post_id: str) -> Path:
        direct_root = self._paths.posts
        if (direct_root / "post.json").exists():
            return direct_root
        for root in self._candidate_output_roots():
            if (root / post_id / "post.json").exists():
                return root / post_id
        return direct_root

    def create_directory(self, post_id: str) -> Path:
        self._paths.create()
        directory = self._paths.posts
        if (directory / "post.json").exists():
            raise PostAlreadyExistsError(post_id)
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        return directory

    def load(self, post_id: str) -> PostPackage:
        path = self.post_directory(post_id) / "post.json"
        if not path.is_file():
            raise PostNotFoundError(post_id)
        return PostPackage.model_validate_json(path.read_text(encoding="utf-8"))

    def save(self, post: PostPackage) -> None:
        path = self.post_directory(post.post_id) / "post.json"
        self._write_json(path, post.model_dump(mode="json"))

    def save_evidence(self, post: PostPackage) -> None:
        self._write_json(
            self.post_directory(post.post_id) / "facts.json",
            {
                "schema_version": post.schema_version,
                "evidence": [item.model_dump() for item in post.evidence],
            },
        )

    def save_manifest(self, post: PostPackage) -> None:
        self._write_json(
            self.post_directory(post.post_id) / "manifest.json",
            {
                "schema_version": post.schema_version,
                "post_id": post.post_id,
                "source_fingerprint": post.source_fingerprint,
                "created_at": post.created_at.isoformat(),
                "assets": [asset.model_dump() for asset in post.assets],
                "route": post.route.model_dump() if post.route else None,
            },
        )

    def save_creative_brief(self, brief: CreativeBrief) -> None:
        self._write_json(
            self.post_directory(brief.post_id) / "creative-brief.json",
            brief.model_dump(mode="json"),
        )

    def _candidate_output_roots(self) -> list[Path]:
        roots: list[Path] = []
        if self._paths.output_root is not None:
            roots.append(self._paths.output_root)
        artifacts = self._paths.workspace / "artifacts"
        if artifacts.is_dir():
            roots.extend(sorted(path for path in artifacts.glob("*/output") if path.is_dir()))
        return roots

    def _write_json(self, path: Path, value: object) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
        temporary_path = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                json.dump(value, stream, indent=2, sort_keys=True)
                stream.write("\n")
            temporary_path.chmod(0o600)
            os.replace(temporary_path, path)
        finally:
            temporary_path.unlink(missing_ok=True)
