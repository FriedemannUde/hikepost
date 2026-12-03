import json
import shutil
import webbrowser
from pathlib import Path
from typing import Annotated, NoReturn

import typer

from hikepost.ai.contracts import build_creative_brief
from hikepost.config import paths_for_workspace
from hikepost.domain.models import (
    InvalidPostTransitionError,
    PostPackage,
    PostState,
    transition_post,
)
from hikepost.media.tiles import TileFetchError
from hikepost.pipeline.create import SourceFolderError, create_post
from hikepost.pipeline.render import render_post
from hikepost.storage.posts import PostAlreadyExistsError, PostNotFoundError, PostRepository

app = typer.Typer(no_args_is_help=True, add_completion=False)
post_app = typer.Typer(no_args_is_help=True)
app.add_typer(post_app, name="post")

SourceArgument = Annotated[
    Path,
    typer.Argument(..., exists=True, file_okay=False, dir_okay=True, readable=True),
]
JsonOption = Annotated[bool, typer.Option("--json")]
ResetOutputOption = Annotated[
    bool,
    typer.Option(
        "--reset-output",
        help="Remove existing output files before creating a fresh bundle.",
    ),
]


@post_app.command("create")
def create(
    source: SourceArgument,
    json_output: JsonOption = False,
    reset_output: ResetOutputOption = False,
) -> None:
    repository = _repository_for_source(source)
    if reset_output:
        _reset_output(repository)
    try:
        post = create_post(source, repository)
    except (SourceFolderError, PostAlreadyExistsError, TileFetchError) as error:
        _fail(str(error), json_output)
    _write_post(post, json_output, repository)
    if not json_output:
        _open_review_in_browser(repository.post_directory(post.post_id) / "review" / "index.html")


@post_app.command("inspect")
def inspect(post_id: str, json_output: JsonOption = False) -> None:
    repository = _repository_for_post(post_id)
    post = _load(post_id, json_output, repository)
    _write_post(post, json_output, repository)


@post_app.command("creative-brief")
def creative_brief(post_id: str, json_output: JsonOption = False) -> None:
    repository = _repository_for_post(post_id)
    brief = build_creative_brief(_load(post_id, json_output, repository))
    repository.save_creative_brief(brief)
    if json_output:
        typer.echo(brief.model_dump_json(indent=2))
        return
    typer.echo(_display_path(repository.post_directory(post_id) / "creative-brief.json"))


@post_app.command("render")
def render(post_id: str, json_output: JsonOption = False) -> None:
    repository = _repository_for_post(post_id)
    post = _load(post_id, json_output, repository)
    try:
        rendered = transition_post(post, PostState.RENDERED)
    except InvalidPostTransitionError as error:
        _fail(str(error), json_output)
    try:
        render_post(rendered, repository.post_directory(post_id))
    except TileFetchError as error:
        _fail(str(error), json_output)
    repository.save(rendered)
    _write_post(rendered, json_output, repository)
    if not json_output:
        _open_review_in_browser(repository.post_directory(post_id) / "review" / "index.html")


@post_app.command("review")
def review(post_id: str, json_output: JsonOption = False) -> None:
    repository = _repository_for_post(post_id)
    post = _load(post_id, json_output, repository)
    try:
        reviewed = transition_post(post, PostState.REVIEWED)
    except InvalidPostTransitionError as error:
        _fail(str(error), json_output)
    repository.save(reviewed)
    _write_post(reviewed, json_output, repository)


@post_app.command("approve")
def approve(post_id: str, json_output: JsonOption = False) -> None:
    repository = _repository_for_post(post_id)
    post = _load(post_id, json_output, repository)
    try:
        approved = transition_post(post, PostState.APPROVED)
    except InvalidPostTransitionError as error:
        _fail(str(error), json_output)
    repository.save(approved)
    _write_post(approved, json_output, repository)


def _repository() -> PostRepository:
    return PostRepository(paths_for_workspace(Path.cwd()))


def _repository_for_source(source: Path) -> PostRepository:
    source_root = source.resolve()
    if source_root.name == "input":
        output_root = source_root.parent / "output"
    else:
        output_root = Path.cwd() / "artifacts" / "output"
    return PostRepository(paths_for_workspace(Path.cwd(), output_root=output_root))


def _repository_for_post(post_id: str) -> PostRepository:
    default_repository = _repository()
    for output_root in _candidate_output_roots():
        repository = PostRepository(paths_for_workspace(Path.cwd(), output_root=output_root))
        try:
            if repository.load(post_id).post_id == post_id:
                return repository
        except PostNotFoundError:
            continue
    return default_repository


def _candidate_output_roots() -> list[Path]:
    roots = [Path.cwd() / "artifacts" / "output"]
    artifacts = Path.cwd() / "artifacts"
    if artifacts.is_dir():
        roots.extend(sorted(path for path in artifacts.glob("*/output") if path.is_dir()))
    return roots


def _load(
    post_id: str,
    json_output: bool,
    repository: PostRepository | None = None,
) -> PostPackage:
    target = repository or _repository()
    try:
        return target.load(post_id)
    except PostNotFoundError:
        _fail(f"Post not found: {post_id}", json_output)


def _write_post(
    post: PostPackage,
    json_output: bool,
    repository: PostRepository | None = None,
) -> None:
    target = repository or _repository()
    if json_output:
        typer.echo(json.dumps(post.model_dump(mode="json"), indent=2, sort_keys=True))
        return
    typer.echo(f"{post.post_id} ({post.state})")
    review_path = target.post_directory(post.post_id) / "review" / "index.html"
    typer.echo(f"Review: {_display_path(review_path)}")


def _display_path(path: Path) -> str:
    try:
        return path.relative_to(Path.cwd()).as_posix()
    except ValueError:
        return path.as_posix()


def _open_review_in_browser(path: Path) -> None:
    webbrowser.open_new_tab(path.as_uri())


def _reset_output(repository: PostRepository) -> None:
    target = repository.post_directory("__placeholder__")
    root = target.parent if target.name == "__placeholder__" else target
    if root.exists():
        for child in root.iterdir():
            if child.is_dir():
                shutil.rmtree(child)
            else:
                child.unlink()


def _fail(message: str, json_output: bool) -> NoReturn:
    if json_output:
        typer.echo(json.dumps({"error": message}))
    else:
        typer.echo(f"Error: {message}", err=True)
    raise typer.Exit(code=2)
