import json
import os
import shutil
import tempfile
from pathlib import Path

from hikepost.ai.contracts import CreativeBrief
from hikepost.config import REVIEW_PAGE_FILE
from hikepost.domain.models import PostPackage

CAPTION_FILE = "caption.txt"
PROPOSAL_FILE = "proposal.json"
TIKTOK_PLAN_FILE = "tiktok.json"
# Model-written files cost tokens to regenerate, so resets keep them.
PRESERVED_OUTPUT_FILES = frozenset({CAPTION_FILE, PROPOSAL_FILE, TIKTOK_PLAN_FILE})


class PostAlreadyExistsError(Exception):
    pass


class PostNotFoundError(Exception):
    pass


class PostRepository:
    def __init__(self, directory: Path) -> None:
        self._directory = directory

    @property
    def directory(self) -> Path:
        return self._directory

    @property
    def proposal_path(self) -> Path:
        return self._directory / PROPOSAL_FILE

    @property
    def tiktok_plan_path(self) -> Path:
        return self._directory / TIKTOK_PLAN_FILE

    @property
    def review_page(self) -> Path:
        return self._directory / REVIEW_PAGE_FILE

    def exists(self) -> bool:
        return (self._directory / "post.json").is_file()

    def create_directory(self) -> Path:
        if self.exists():
            raise PostAlreadyExistsError(
                f"A post already exists in {self._directory}; use --reset-output to rebuild it"
            )
        self._directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        return self._directory

    def reset(self) -> None:
        if not self._directory.exists():
            return
        for child in self._directory.iterdir():
            if child.name in PRESERVED_OUTPUT_FILES:
                continue
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child)
            else:
                child.unlink()

    def load(self) -> PostPackage:
        path = self._directory / "post.json"
        if not path.is_file():
            raise PostNotFoundError(f"No post in {self._directory}; run `hikepost post create`")
        return PostPackage.model_validate_json(path.read_text(encoding="utf-8"))

    def save(self, post: PostPackage) -> None:
        self._write_json(self._directory / "post.json", post.model_dump(mode="json"))

    def save_evidence(self, post: PostPackage) -> None:
        self._write_json(
            self._directory / "facts.json",
            {
                "schema_version": post.schema_version,
                "evidence": [item.model_dump() for item in post.evidence],
            },
        )

    def save_manifest(self, post: PostPackage) -> None:
        self._write_json(
            self._directory / "manifest.json",
            {
                "schema_version": post.schema_version,
                "post_id": post.post_id,
                "source_fingerprint": post.source_fingerprint,
                "created_at": post.created_at.isoformat(),
                "assets": [asset.model_dump() for asset in post.assets],
                "route": post.route.model_dump() if post.route else None,
            },
        )

    def save_creative_brief(self, brief: CreativeBrief) -> Path:
        path = self._directory / "creative-brief.json"
        self._write_json(path, brief.model_dump(mode="json"))
        return path

    def save_caption(self, caption: str) -> Path:
        path = self._directory / CAPTION_FILE
        self._write_text(path, caption + "\n")
        return path

    def _write_json(self, path: Path, value: object) -> None:
        self._write_text(
            path, json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
        )

    def _write_text(self, path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
        temporary_path = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                stream.write(text)
            temporary_path.chmod(0o600)
            os.replace(temporary_path, path)
        finally:
            temporary_path.unlink(missing_ok=True)
