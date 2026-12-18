import hashlib
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from hikepost.config import (
    ELEVATION_LOOP_TOLERANCE_M,
    MAX_CAROUSEL_SLIDES,
    NOTES_FILE,
    ROUTE_FIGURES_FILE,
)
from hikepost.domain.models import (
    Evidence,
    PostPackage,
    PostState,
    RouteFigures,
    RouteSource,
    Slide,
    SourceAsset,
    transition_post,
)
from hikepost.media.images import inspect_image, normalize_image
from hikepost.media.route import (
    RouteFileError,
    RouteTrack,
    elevation_facts,
    format_distance,
)
from hikepost.media.video import VideoError, inspect_video, normalize_video, write_poster
from hikepost.pipeline.render import CANVAS_SIZE, render_post, route_track
from hikepost.pipeline.text import clean_notes, display_title
from hikepost.storage.posts import PostRepository

SOURCE_IMAGE_TYPES = {
    ".heic": "image/heic",
    ".heif": "image/heif",
    ".jpeg": "image/jpeg",
    ".jpg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}
SOURCE_VIDEO_TYPES = {
    ".m4v": "video/x-m4v",
    ".mov": "video/quicktime",
    ".mp4": "video/mp4",
}
SOURCE_MEDIA_TYPES = SOURCE_IMAGE_TYPES | SOURCE_VIDEO_TYPES
ROUTE_SUFFIX = ".gpx"
NOTES_EVIDENCE_ID = "evidence-notes"

RouteInput = tuple[RouteSource, RouteTrack]


class SourceFolderError(Exception):
    pass


def create_post(source: Path, hike_name: str, repository: PostRepository) -> PostPackage:
    source_root = source.resolve()
    source_files, route_file = _source_files(source_root)
    notes_file = source_root / NOTES_FILE
    figures_file = source_root / ROUTE_FIGURES_FILE
    fingerprint = _source_fingerprint(
        source_root,
        [
            *source_files,
            *([route_file] if route_file else []),
            *([notes_file] if notes_file.is_file() else []),
            *([figures_file] if figures_file.is_file() else []),
        ],
    )
    post_id = f"hike-{fingerprint[:16]}"
    post_directory = repository.create_directory()
    try:
        assets = _snapshot_assets(source_root, source_files, post_directory)
        route = (
            _snapshot_route(source_root, route_file, _route_figures(figures_file), post_directory)
            if route_file
            else None
        )
        notes = _snapshot_notes(notes_file, post_directory) if notes_file.is_file() else None
        title = display_title(hike_name)
        evidence = [
            *_evidence_from_assets(assets),
            *(_evidence_from_route(*route) if route else []),
            *([_notes_evidence(notes)] if notes else []),
        ]
        post = PostPackage(
            post_id=post_id,
            title=title,
            source_folder_name=source_root.name,
            source_fingerprint=fingerprint,
            created_at=datetime.now(UTC),
            assets=assets,
            route=route[0] if route else None,
            evidence=evidence,
            caption=f"Wanderung: {title}. Speichern für eure nächste Tour!",
            slides=_slides_for_assets(assets, title, route),
            questions=review_questions(assets, route[0] if route else None),
        )
        repository.save(post)
        repository.save_evidence(post)
        repository.save_manifest(post)
        rendered_post = transition_post(post, PostState.RENDERED)
        render_post(rendered_post, post_directory)
        repository.save(rendered_post)
        return rendered_post
    except Exception:
        repository.reset()
        raise


def review_questions(assets: list[SourceAsset], route: RouteSource | None) -> list[str]:
    questions = ["Distanz, Höhenmeter und Wegbeschreibung vor dem Veröffentlichen prüfen."]
    if route is None and not any(asset.is_route_screenshot for asset in assets):
        questions.append("Komoot-GPX-Export ergänzen, wenn Routendaten im Post erscheinen sollen.")
    for asset in assets:
        if asset.is_hdr:
            questions.append(
                f"{asset.original_name} ist ein HDR-Video; der Farblook ist für SDR gemacht. "
                "Farben prüfen oder das Video in SDR aufnehmen."
            )
    return questions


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
        raise SourceFolderError("No supported images or videos found")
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
        snapshot = post_directory / snapshot_relative
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, snapshot)
        snapshot.chmod(0o600)
        common = {
            "asset_id": asset_id,
            "original_name": source.name,
            "relative_path": source.relative_to(source_root).as_posix(),
            "snapshot_path": snapshot_relative.as_posix(),
            "sha256": digest,
            "source_media_type": SOURCE_MEDIA_TYPES[suffix],
            "is_route_screenshot": _is_route_screenshot_name(source.name),
        }
        if suffix in SOURCE_VIDEO_TYPES:
            assets.append(_snapshot_video(post_directory, snapshot, common))
        else:
            assets.append(_snapshot_image(post_directory, snapshot, common))
    return assets


def _snapshot_image(post_directory: Path, snapshot: Path, common: dict[str, Any]) -> SourceAsset:
    normalized_relative = Path("assets/normalized") / f"{common['asset_id']}.jpg"
    try:
        details = inspect_image(snapshot)
        normalize_image(snapshot, post_directory / normalized_relative)
    except (OSError, ValueError) as error:
        raise SourceFolderError(f"Cannot read image: {common['original_name']}") from error
    return SourceAsset(
        **common,
        normalized_path=normalized_relative.as_posix(),
        width=details.width,
        height=details.height,
        captured_at=details.captured_at,
        latitude=details.latitude,
        longitude=details.longitude,
    )


def _snapshot_video(post_directory: Path, snapshot: Path, common: dict[str, Any]) -> SourceAsset:
    """Encode the slide video once; rendering only copies it. Route videos (Komoot flyovers)
    are fitted, not cropped, so their figures and elevation profile stay visible."""
    normalized_relative = Path("assets/normalized") / f"{common['asset_id']}.mp4"
    poster_relative = Path("assets/normalized") / f"{common['asset_id']}.jpg"
    try:
        details = inspect_video(snapshot)
        duration = normalize_video(
            snapshot,
            post_directory / normalized_relative,
            CANVAS_SIZE,
            fit=common["is_route_screenshot"],
        )
        write_poster(post_directory / normalized_relative, post_directory / poster_relative, 0.5)
    except VideoError as error:
        raise SourceFolderError(f"{error} ({common['original_name']})") from error
    return SourceAsset(
        **common,
        media_kind="video",
        normalized_path=normalized_relative.as_posix(),
        normalized_media_type="video/mp4",
        poster_path=poster_relative.as_posix(),
        width=details.width,
        height=details.height,
        duration_seconds=round(duration, 2),
        is_hdr=details.hdr,
    )


def _route_figures(path: Path) -> RouteFigures:
    if not path.is_file():
        return RouteFigures()
    try:
        return RouteFigures.model_validate_json(path.read_bytes())
    except (OSError, ValueError) as error:
        raise SourceFolderError(f"Cannot read route figures: {path.name}: {error}") from error


def _snapshot_route(
    source_root: Path, source: Path, figures: RouteFigures, post_directory: Path
) -> RouteInput:
    digest = _file_sha256(source)
    route_id = f"route-{digest[:12]}"
    snapshot_relative = Path("assets/source") / f"{route_id}{ROUTE_SUFFIX}"
    snapshot = post_directory / snapshot_relative
    snapshot.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, snapshot)
    snapshot.chmod(0o600)
    route = RouteSource(
        route_id=route_id,
        original_name=source.name,
        relative_path=source.relative_to(source_root).as_posix(),
        snapshot_path=snapshot_relative.as_posix(),
        sha256=digest,
        figures=figures,
    )
    try:
        track = route_track(route, post_directory)
    except (OSError, RouteFileError) as error:
        raise SourceFolderError(f"Cannot read route: {source.name}: {error}") from error
    return route, track


def _snapshot_notes(source: Path, post_directory: Path) -> str | None:
    try:
        notes = clean_notes(source.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as error:
        raise SourceFolderError(f"Cannot read notes: {source.name}: {error}") from error
    snapshot = post_directory / "assets" / "source" / NOTES_FILE
    snapshot.parent.mkdir(parents=True, exist_ok=True)
    snapshot.write_text(notes + "\n", encoding="utf-8")
    snapshot.chmod(0o600)
    return notes or None


def _notes_evidence(notes: str) -> Evidence:
    return Evidence(
        evidence_id=NOTES_EVIDENCE_ID,
        value=notes,
        source_asset_id="notes",
        source_kind="user_notes",
        confidence="high",
    )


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
    # Walking time is left out on purpose: captions and slides never state it.
    values = {
        "distance": format_distance(track.distance_m),
        **dict(elevation_facts(track, ELEVATION_LOOP_TOLERANCE_M)),
    }
    figures = route.figures
    set_by_author = {
        "distance": figures.distance_km,
        "elevation": figures.ascent_m,
        "ascent": figures.ascent_m,
        "descent": figures.descent_m,
    }
    evidence = [
        Evidence(
            evidence_id=f"evidence-{route.route_id}-{name}",
            value=value,
            source_asset_id=route.route_id,
            source_kind="gpx" if set_by_author[name] is None else "author",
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
    roles = [(asset.asset_id, slide_role(asset)) for asset in _ordered_assets(assets)]
    entries = [(asset_id, role, default_alt_text(role, title)) for asset_id, role in roles]
    # A route video (Komoot flyover) closes the carousel, after the highlight.
    route_video_ids = {
        asset.asset_id for asset in assets if asset.is_video and asset.is_route_screenshot
    }
    closing = [entry for entry in entries if entry[0] in route_video_ids]
    entries = [entry for entry in entries if entry[0] not in route_video_ids]
    if route is not None:
        entries = _with_route_slide(
            entries, (route[0].route_id, "route", _route_alt_text(title, route[1]))
        )
    entries = [*entries[: MAX_CAROUSEL_SLIDES - len(closing)], *closing]
    return [
        Slide(ordinal=ordinal, asset_id=asset_id, role=role, overlay_text=None, alt_text=alt_text)
        for ordinal, (asset_id, role, alt_text) in enumerate(entries[:MAX_CAROUSEL_SLIDES], start=1)
    ]


def _with_route_slide(
    entries: list[tuple[str, str, str]], route_entry: tuple[str, str, str]
) -> list[tuple[str, str, str]]:
    """Put the GPX route slide where the first screenshot was, or after the lead photo."""
    photos = [entry for entry in entries if entry[1] != "route"]
    screenshot_positions = [index for index, entry in enumerate(entries) if entry[1] == "route"]
    position = screenshot_positions[0] if screenshot_positions else min(1, len(photos))
    return [*photos[:position], route_entry, *photos[position:]]


def slide_role(asset: SourceAsset) -> str:
    if asset.is_route_screenshot:
        return "route"
    return "video" if asset.is_video else "photo"


def default_alt_text(role: str, title: str) -> str:
    labels = {"route": "Route", "video": "Video", "photo": "Foto"}
    return f"{labels.get(role, 'Foto')}: {title}"


def _route_alt_text(title: str, track: RouteTrack) -> str:
    labels = {"elevation": "Höhenmeter", "ascent": "Aufstieg", "descent": "Abstieg"}
    facts = [format_distance(track.distance_m)]
    facts += [
        f"{value} {labels[key]}"
        for key, value in elevation_facts(track, ELEVATION_LOOP_TOLERANCE_M)
    ]
    return f"Routenkarte und Höhenprofil: {title}, {', '.join(facts)}"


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
