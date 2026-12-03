import hashlib
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path

from hikepost.domain.models import (
    Evidence,
    PostPackage,
    PostState,
    RouteSource,
    Slide,
    SourceAsset,
    transition_post,
)
from hikepost.media.images import inspect_image, normalize_image
from hikepost.media.route import (
    RouteFileError,
    RouteTrack,
    format_distance,
    format_duration,
    format_elevation,
    read_route,
)
from hikepost.pipeline.render import render_post
from hikepost.pipeline.text import display_title
from hikepost.storage.posts import PostRepository

SOURCE_MEDIA_TYPES = {
    ".heic": "image/heic",
    ".heif": "image/heif",
    ".jpeg": "image/jpeg",
    ".jpg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}
ROUTE_SUFFIX = ".gpx"

RouteInput = tuple[RouteSource, RouteTrack]


class SourceFolderError(Exception):
    pass


def create_post(source: Path, repository: PostRepository) -> PostPackage:
    source_root = source.resolve()
    source_files, route_file = _source_files(source_root)
    fingerprint = _source_fingerprint(
        source_root, [*source_files, *([route_file] if route_file else [])]
    )
    post_id = f"hike-{fingerprint[:16]}"
    post_directory = repository.create_directory(post_id)
    try:
        assets = _snapshot_assets(source_root, source_files, post_directory)
        route = _snapshot_route(source_root, route_file, post_directory) if route_file else None
        title = display_title(_hike_name(source_root))
        evidence = _evidence_from_assets(assets) + (_evidence_from_route(*route) if route else [])
        post = PostPackage(
            post_id=post_id,
            title=title,
            source_folder_name=source_root.name,
            source_fingerprint=fingerprint,
            created_at=datetime.now(UTC),
            assets=assets,
            route=route[0] if route else None,
            evidence=evidence,
            caption=f"A hike through {title}. Save it for your next outdoor day.",
            slides=_slides_for_assets(assets, title, route),
            questions=_review_questions(assets, has_route=route is not None),
        )
        repository.save(post)
        repository.save_evidence(post)
        repository.save_manifest(post)
        rendered_post = transition_post(post, PostState.RENDERED)
        render_post(rendered_post, repository.post_directory(post_id))
        repository.save(rendered_post)
        return rendered_post
    except Exception:
        shutil.rmtree(post_directory)
        raise


def _hike_name(source_root: Path) -> str:
    # `<hike>/input` is the folder convention that `cli._repository_for_source` also uses.
    return source_root.parent.name if source_root.name == "input" else source_root.name


def _source_files(source_root: Path) -> tuple[list[Path], Path | None]:
    if not source_root.is_dir():
        raise SourceFolderError(f"Not a folder: {source_root}")
    images: list[Path] = []
    routes: list[Path] = []
    for path in sorted(source_root.rglob("*")):
        if path.is_symlink():
            raise SourceFolderError(f"Symlinks are not allowed: {path}")
        if not path.is_file():
            continue
        if path.suffix.lower() in SOURCE_MEDIA_TYPES:
            images.append(path)
        elif path.suffix.lower() == ROUTE_SUFFIX:
            routes.append(path)
    if not images:
        raise SourceFolderError("No supported images found")
    if len(routes) > 1:
        raise SourceFolderError("Expected at most one GPX route file")
    return images, routes[0] if routes else None


def _source_fingerprint(source_root: Path, files: list[Path]) -> str:
    digest = hashlib.sha256()
    for path in files:
        digest.update(path.relative_to(source_root).as_posix().encode("utf-8"))
        digest.update(_file_sha256(path).encode("ascii"))
    return digest.hexdigest()


def _snapshot_assets(
    source_root: Path, files: list[Path], post_directory: Path
) -> list[SourceAsset]:
    assets: list[SourceAsset] = []
    for index, source in enumerate(files, start=1):
        digest = _file_sha256(source)
        asset_id = f"asset-{index:03d}-{digest[:12]}"
        suffix = source.suffix.lower()
        snapshot_relative = Path("assets/source") / f"{asset_id}{suffix}"
        normalized_relative = Path("assets/normalized") / f"{asset_id}.jpg"
        snapshot = post_directory / snapshot_relative
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, snapshot)
        snapshot.chmod(0o600)
        try:
            details = inspect_image(snapshot)
            normalize_image(snapshot, post_directory / normalized_relative)
        except (OSError, ValueError) as error:
            raise SourceFolderError(f"Cannot read image: {source.name}") from error
        relative_path = source.relative_to(source_root).as_posix()
        assets.append(
            SourceAsset(
                asset_id=asset_id,
                original_name=source.name,
                relative_path=relative_path,
                snapshot_path=snapshot_relative.as_posix(),
                normalized_path=normalized_relative.as_posix(),
                sha256=digest,
                source_media_type=SOURCE_MEDIA_TYPES[suffix],
                width=details.width,
                height=details.height,
                captured_at=details.captured_at,
                latitude=details.latitude,
                longitude=details.longitude,
                is_route_screenshot=_is_route_screenshot_name(source.name),
            )
        )
    return assets


def _snapshot_route(source_root: Path, source: Path, post_directory: Path) -> RouteInput:
    digest = _file_sha256(source)
    route_id = f"route-{digest[:12]}"
    snapshot_relative = Path("assets/source") / f"{route_id}{ROUTE_SUFFIX}"
    snapshot = post_directory / snapshot_relative
    snapshot.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, snapshot)
    snapshot.chmod(0o600)
    try:
        track = read_route(snapshot)
    except (OSError, RouteFileError) as error:
        raise SourceFolderError(f"Cannot read route: {source.name}: {error}") from error
    route = RouteSource(
        route_id=route_id,
        original_name=source.name,
        relative_path=source.relative_to(source_root).as_posix(),
        snapshot_path=snapshot_relative.as_posix(),
        sha256=digest,
    )
    return route, track


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_route_screenshot_name(filename: str) -> bool:
    normalized = filename.casefold()
    return any(token in normalized for token in ("komoot", "komot", "kommot"))


def _evidence_from_assets(assets: list[SourceAsset]) -> list[Evidence]:
    evidence: list[Evidence] = []
    for asset in assets:
        if asset.captured_at:
            evidence.append(
                Evidence(
                    evidence_id=f"evidence-{asset.asset_id}-captured-at",
                    value=asset.captured_at,
                    source_asset_id=asset.asset_id,
                    source_kind="exif",
                    confidence="high",
                )
            )
        if asset.latitude is not None and asset.longitude is not None:
            evidence.append(
                Evidence(
                    evidence_id=f"evidence-{asset.asset_id}-coordinates",
                    value=f"{asset.latitude:.6f}, {asset.longitude:.6f}",
                    source_asset_id=asset.asset_id,
                    source_kind="exif_gps",
                    confidence="high",
                    review_required=True,
                )
            )
    return evidence


def _evidence_from_route(route: RouteSource, track: RouteTrack) -> list[Evidence]:
    values = {"distance": format_distance(track.distance_m)}
    if track.ascent_m is not None and track.descent_m is not None:
        values["ascent"] = format_elevation(track.ascent_m)
        values["descent"] = format_elevation(track.descent_m)
    if track.duration is not None:
        values["duration"] = f"{format_duration(track.duration)} (elapsed, including breaks)"
    evidence = [
        Evidence(
            evidence_id=f"evidence-{route.route_id}-{name}",
            value=value,
            source_asset_id=route.route_id,
            source_kind="gpx",
            confidence="high",
        )
        for name, value in values.items()
    ]
    start = track.points[0]
    evidence.append(
        Evidence(
            evidence_id=f"evidence-{route.route_id}-start",
            value=f"{start.latitude:.6f}, {start.longitude:.6f}",
            source_asset_id=route.route_id,
            source_kind="gpx",
            confidence="high",
            review_required=True,
        )
    )
    return evidence


def _slides_for_assets(
    assets: list[SourceAsset], title: str, route: RouteInput | None
) -> list[Slide]:
    roles = [
        (asset.asset_id, "route" if asset.is_route_screenshot else "photo")
        for asset in _ordered_assets(assets)
    ]
    entries = [(asset_id, role, f"{role.title()} from {title}") for asset_id, role in roles]
    if route is not None:
        entries = _with_route_slide(
            entries, (route[0].route_id, "route", _route_alt_text(title, route[1]))
        )
    return [
        Slide(ordinal=ordinal, asset_id=asset_id, role=role, overlay_text=None, alt_text=alt_text)
        for ordinal, (asset_id, role, alt_text) in enumerate(entries[:10], start=1)
    ]


def _with_route_slide(
    entries: list[tuple[str, str, str]], route_entry: tuple[str, str, str]
) -> list[tuple[str, str, str]]:
    """Put the GPX route slide where the first screenshot was, or after the lead photo."""
    photos = [entry for entry in entries if entry[1] != "route"]
    screenshot_positions = [index for index, entry in enumerate(entries) if entry[1] == "route"]
    position = screenshot_positions[0] if screenshot_positions else min(1, len(photos))
    return [*photos[:position], route_entry, *photos[position:]]


def _route_alt_text(title: str, track: RouteTrack) -> str:
    facts = [format_distance(track.distance_m)]
    if track.ascent_m is not None:
        facts.append(f"{format_elevation(track.ascent_m)} ascent")
    return f"Route map and elevation profile of {title}: {', '.join(facts)}"


def _ordered_assets(assets: list[SourceAsset]) -> list[SourceAsset]:
    explicit = [
        (asset, _explicit_order_index(asset))
        for asset in assets
        if _explicit_order_index(asset) is not None
    ]
    if explicit:
        ordered = [
            asset
            for asset, _ in sorted(
                explicit,
                key=lambda item: (item[1], item[0].asset_id),
            )
        ]
        remaining = [asset for asset in assets if _explicit_order_index(asset) is None]
        if remaining:
            route_assets = [asset for asset in remaining if asset.is_route_screenshot]
            photo_assets = [asset for asset in remaining if not asset.is_route_screenshot]
            photo_assets.sort(
                key=lambda asset: (asset.width * asset.height, asset.asset_id),
                reverse=True,
            )
            fallback = (
                [photo_assets[0], *route_assets, *photo_assets[1:]]
                if photo_assets
                else route_assets
            )
            ordered.extend(fallback)
        return ordered

    route_assets = [asset for asset in assets if asset.is_route_screenshot]
    photo_assets = [asset for asset in assets if not asset.is_route_screenshot]
    photo_assets.sort(key=lambda asset: (asset.width * asset.height, asset.asset_id), reverse=True)
    if photo_assets:
        return [photo_assets[0], *route_assets, *photo_assets[1:]]
    return route_assets


def _explicit_order_index(asset: SourceAsset) -> int | None:
    match = re.match(r"^\s*(\d+)", Path(asset.original_name).stem)
    if match is None:
        return None
    return int(match.group(1))


def _review_questions(assets: list[SourceAsset], has_route: bool) -> list[str]:
    questions = ["Verify route distance, elevation, and directions before publishing."]
    if not has_route and not any(asset.is_route_screenshot for asset in assets):
        questions.append("Add a Komoot GPX export if route facts should appear in the post.")
    return questions
