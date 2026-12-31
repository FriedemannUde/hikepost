import dataclasses
import json
import subprocess
import sys
import webbrowser
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, NoReturn

import httpx
import typer

from hikepost.ai.contracts import InvalidCreativeProposalError
from hikepost.auth.google import GoogleAuthError, OAuthClient, fetch_access_token, sign_in
from hikepost.auth.keychain import SecretStoreError
from hikepost.config import (
    HikePaths,
    InvalidHikeNameError,
    brand_profile_path,
    edits_media_directory,
    hike_paths,
)
from hikepost.domain.models import (
    InvalidPostTransitionError,
    PostPackage,
    PostState,
    transition_post,
)
from hikepost.hosting.b2 import (
    B2Client,
    B2Credentials,
    MediaHostError,
    check_round_trip,
    load_credentials,
    save_credentials,
)
from hikepost.media.beats import SAMPLE_RATE, analyse_beats, cut_frame
from hikepost.media.contact_sheet import ROW_SECONDS
from hikepost.media.look import DEFAULT_LOOK_STRENGTH, MAX_LOOK_STRENGTH
from hikepost.media.speech import model_is_loaded
from hikepost.media.tiles import TileFetchError
from hikepost.media.video import VideoError, read_audio
from hikepost.pipeline.create import SourceFolderError, create_post
from hikepost.pipeline.creative import apply_proposal, load_proposal, prepare_creative_brief
from hikepost.pipeline.export import ExportError, export_tiktok
from hikepost.pipeline.hikes import create_hike, list_hikes, write_notes
from hikepost.pipeline.insights import (
    InsightsFileError,
    fetch_insights,
    fetch_tiktok_insights,
    fetch_youtube_insights,
    save_insights,
)
from hikepost.pipeline.inspiration import (
    InspirationError,
    find_inspiration,
    load_accounts,
    save_report,
)
from hikepost.pipeline.publish import PublishError, publish_post, slide_files
from hikepost.pipeline.reel import ReelMediaError, grade_reel_media
from hikepost.pipeline.render import render_post
from hikepost.pipeline.review import (
    Review,
    ReviewError,
    load_criteria,
    review_directory,
    speech_model_directory,
    write_review,
)
from hikepost.pipeline.watch import watch_account, watch_link
from hikepost.platforms import tiktok
from hikepost.platforms.instagram import (
    INSIGHTS_KEYCHAIN_ACCOUNT,
    InstagramClient,
    InstagramCredentials,
    InstagramError,
)
from hikepost.platforms.instagram import load_credentials as load_instagram_credentials
from hikepost.platforms.instagram import save_credentials as save_instagram_credentials
from hikepost.platforms.shared_post import SharedPostError
from hikepost.platforms.youtube import (
    SCOPES,
    Channel,
    YouTubeCredentials,
    YouTubeError,
    check_thumbnail,
    check_upload,
    fetch_channel,
    fetch_upload_titles,
    load_client,
    save_client,
    set_thumbnail,
    upload_private_video,
)
from hikepost.platforms.youtube import load_credentials as load_youtube_credentials
from hikepost.platforms.youtube import save_credentials as save_youtube_credentials
from hikepost.storage.posts import PostAlreadyExistsError, PostNotFoundError, PostRepository
from hikepost.storage.reels import Reel, ReelLibrary, ReelLibraryError, ReelState

app = typer.Typer(no_args_is_help=True, add_completion=False)
hike_app = typer.Typer(no_args_is_help=True, help="Create hikes and their notes.")
post_app = typer.Typer(no_args_is_help=True, help="Build, refine, and approve a hike's post.")
auth_app = typer.Typer(no_args_is_help=True, help="Store and check credentials.")
media_app = typer.Typer(no_args_is_help=True, help="Stage media on Backblaze B2.")
instagram_app = typer.Typer(
    no_args_is_help=True,
    help="Publish approved posts to Instagram, read insights, find and watch other reels.",
)
tiktok_app = typer.Typer(
    no_args_is_help=True,
    help="Upload reels, export approved posts for TikTok and read insights.",
)
youtube_app = typer.Typer(no_args_is_help=True, help="Upload reels to YouTube and read insights.")
reel_app = typer.Typer(
    no_args_is_help=True, help="Prepare media and cuts for reels, check, watch and file them."
)
app.add_typer(hike_app, name="hike")
app.add_typer(post_app, name="post")
app.add_typer(auth_app, name="auth")
app.add_typer(media_app, name="media")
app.add_typer(instagram_app, name="instagram")
app.add_typer(tiktok_app, name="tiktok")
app.add_typer(youtube_app, name="youtube")
app.add_typer(reel_app, name="reel")

HikeArgument = Annotated[str, typer.Argument(help="Hike title, e.g. 'Höllental'.")]
JsonOption = Annotated[bool, typer.Option("--json")]
ConfirmOption = Annotated[bool, typer.Option("--confirm", help="Allow remote writes.")]
ResetOutputOption = Annotated[
    bool,
    typer.Option(
        "--reset-output",
        help="Rebuild the output; keeps proposal.json and caption.txt and re-applies the proposal.",
    ),
]


@hike_app.command("new")
def hike_new(title: HikeArgument, json_output: JsonOption = False) -> None:
    """Create artifacts/<title>/input and open it for photos and the GPX export."""
    paths = _hike(title, json_output)
    create_hike(paths)
    if json_output:
        typer.echo(json.dumps({"hike": paths.name, "input": _display_path(paths.input)}))
        return
    typer.echo(f"Input folder: {_display_path(paths.input)}")
    subprocess.run(["open", str(paths.input)], check=False)


@hike_app.command("notes")
def hike_notes(title: HikeArgument, json_output: JsonOption = False) -> None:
    """Replace the hike's notes.md with text read from stdin."""
    paths = _hike(title, json_output)
    try:
        path = write_notes(paths, sys.stdin.read())
    except ValueError as error:
        _fail(str(error), json_output)
    _echo({"notes": _display_path(path)}, f"Notes: {_display_path(path)}", json_output)


@hike_app.command("list")
def hike_list(json_output: JsonOption = False) -> None:
    hikes = list_hikes(Path.cwd())
    if json_output:
        typer.echo(json.dumps([dataclasses.asdict(hike) for hike in hikes], ensure_ascii=False))
        return
    for hike in hikes:
        notes = "notes" if hike.has_notes else "no notes"
        typer.echo(f"{hike.name}: {hike.input_files} input files, {notes}, post {hike.post_state}")


@post_app.command("create")
def create(
    title: HikeArgument,
    json_output: JsonOption = False,
    reset_output: ResetOutputOption = False,
) -> None:
    """Snapshot the input folder and render a draft carousel."""
    paths = _hike(title, json_output)
    repository = PostRepository(paths.output)
    if reset_output:
        if repository.exists() and _load(repository, json_output).state == PostState.PUBLISHED:
            _fail("This post is already published; its output is kept", json_output)
        repository.reset()
    try:
        post = create_post(paths.input, paths.name, repository)
    except (SourceFolderError, PostAlreadyExistsError, TileFetchError) as error:
        _fail(str(error), json_output)
    if repository.proposal_path.is_file():
        try:
            post = apply_proposal(post, load_proposal(repository.proposal_path), repository)
        except InvalidCreativeProposalError as error:
            typer.echo(f"Warning: existing proposal not applied: {error}", err=True)
    _write_post(post, repository, json_output)


@post_app.command("inspect")
def inspect(title: HikeArgument, json_output: JsonOption = False) -> None:
    repository = _repository(title, json_output)
    _write_post(_load(repository, json_output), repository, json_output, open_review=False)


@post_app.command("creative-brief")
def creative_brief(title: HikeArgument, json_output: JsonOption = False) -> None:
    """Write creative-brief.json and image previews for the model step."""
    repository = _repository(title, json_output)
    post = _load(repository, json_output)
    profile_path = brand_profile_path(Path.cwd())
    if not profile_path.is_file():
        _fail(f"Brand profile not found: {_display_path(profile_path)}", json_output)
    brief = prepare_creative_brief(post, repository, profile_path.read_text(encoding="utf-8"))
    path = repository.save_creative_brief(brief)
    _echo(
        {"brief": _display_path(path), "proposal": _display_path(repository.proposal_path)},
        f"Brief: {_display_path(path)}\nWrite proposal to: "
        f"{_display_path(repository.proposal_path)}",
        json_output,
    )


@post_app.command("apply")
def apply(title: HikeArgument, json_output: JsonOption = False) -> None:
    """Validate proposal.json, render it, and write caption.txt."""
    repository = _repository(title, json_output)
    post = _load(repository, json_output)
    try:
        applied = apply_proposal(post, load_proposal(repository.proposal_path), repository)
    except (InvalidCreativeProposalError, InvalidPostTransitionError, TileFetchError) as error:
        _fail(str(error), json_output)
    _write_post(applied, repository, json_output)


@post_app.command("render")
def render(title: HikeArgument, json_output: JsonOption = False) -> None:
    repository = _repository(title, json_output)
    post = _load(repository, json_output)
    try:
        rendered = transition_post(post, PostState.RENDERED)
        render_post(rendered, repository.directory)
    except (InvalidPostTransitionError, TileFetchError) as error:
        _fail(str(error), json_output)
    repository.save(rendered)
    _write_post(rendered, repository, json_output)


@post_app.command("review")
def review(title: HikeArgument, json_output: JsonOption = False) -> None:
    _transition(title, PostState.REVIEWED, json_output)


@post_app.command("approve")
def approve(title: HikeArgument, json_output: JsonOption = False) -> None:
    _transition(title, PostState.APPROVED, json_output)


@auth_app.command("b2")
def auth_b2() -> None:
    """Prompt for a bucket-restricted B2 application key, verify it, and store it."""
    credentials = B2Credentials(
        key_id=typer.prompt("B2 keyID").strip(),
        application_key=typer.prompt("B2 applicationKey", hide_input=True).strip(),
    )
    try:
        with B2Client(credentials) as client:
            session = client.authorize()
            private = client.bucket_is_private(session)
        save_credentials(credentials)
    except (MediaHostError, SecretStoreError) as error:
        _fail(str(error), json_output=False)
    typer.echo(f"Stored B2 key for bucket {session.bucket_name} in the macOS Keychain.")
    if private is False:
        typer.echo("Warning: the bucket is public; set Files to Private.", err=True)
    elif private is None:
        typer.echo("Note: bucket privacy not checked (key lacks listBuckets).")


@auth_app.command("instagram")
def auth_instagram() -> None:
    """Prompt for the portfolio system-user token, verify publishing access, and store it."""
    user_id = typer.prompt("Instagram account ID (Business settings > Instagram accounts)")
    token = typer.prompt("Instagram access token", hide_input=True).strip()
    try:
        with InstagramClient(token) as client:
            username = client.username(user_id.strip())
            quota = client.publishing_quota(user_id.strip())
        save_instagram_credentials(
            InstagramCredentials(access_token=token, user_id=user_id.strip(), username=username)
        )
    except (InstagramError, SecretStoreError) as error:
        _fail(str(error), json_output=False)
    typer.echo(
        f"Stored Instagram token for @{username} in the macOS Keychain "
        f"(published today via API: {quota.used}/{quota.total})."
    )


@auth_app.command("instagram-insights")
def auth_instagram_insights() -> None:
    """Prompt for a read-only Unified Login token, verify insights access, and store it."""
    user_id = typer.prompt("Instagram account ID (Business settings > Instagram accounts)")
    token = typer.prompt("Instagram insights access token", hide_input=True).strip()
    try:
        with InstagramClient(token) as client:
            username = client.username(user_id.strip())
            client.check_insights(user_id.strip())
        save_instagram_credentials(
            InstagramCredentials(access_token=token, user_id=user_id.strip(), username=username),
            INSIGHTS_KEYCHAIN_ACCOUNT,
        )
    except (InstagramError, SecretStoreError) as error:
        _fail(str(error), json_output=False)
    typer.echo(f"Stored Instagram insights token for @{username} in the macOS Keychain.")


@auth_app.command("tiktok")
def auth_tiktok() -> None:
    """Prompt for a Buffer API key, look up its TikTok channel, and store it."""
    api_key = typer.prompt("Buffer API key", hide_input=True).strip()
    try:
        with httpx.Client(timeout=30.0) as http:
            channel = tiktok.fetch_channel(api_key, http)
        tiktok.save_credentials(
            tiktok.TikTokCredentials(
                api_key=api_key, channel_id=channel.id, username=channel.username
            )
        )
    except (tiktok.TikTokError, SecretStoreError) as error:
        _fail(str(error), json_output=False)
    typer.echo(f"Stored the Buffer key for TikTok's @{channel.username} in the macOS Keychain.")


@auth_app.command("youtube")
def auth_youtube(
    new_client: Annotated[
        bool, typer.Option("--new-client", help="Enter another Google OAuth client.")
    ] = False,
) -> None:
    """Sign in to a YouTube channel in the browser, verify access, and store it."""
    try:
        client = None if new_client else load_client()
        if client is None:
            client = OAuthClient(
                client_id=typer.prompt("Google OAuth client ID").strip(),
                client_secret=typer.prompt("Google OAuth client secret", hide_input=True).strip(),
            )
        with httpx.Client(timeout=30.0) as http:
            refresh_token = sign_in(client, SCOPES, http, _open_sign_in)
            channel = fetch_channel(fetch_access_token(client, refresh_token, http), http)
        save_client(client)
        save_youtube_credentials(
            YouTubeCredentials(
                refresh_token=refresh_token, channel_id=channel.id, handle=channel.handle
            )
        )
    except (GoogleAuthError, YouTubeError, SecretStoreError) as error:
        _fail(str(error), json_output=False)
    typer.echo(f"Stored YouTube access for {channel.handle} in the macOS Keychain.")


def _open_sign_in(url: str) -> None:
    typer.echo(f"Sign in to Google in the browser. If none opens, visit:\n{url}")
    webbrowser.open(url)


@auth_app.command("status")
def auth_status(json_output: JsonOption = False) -> None:
    """Show which credentials are stored, without contacting any service."""
    try:
        b2_configured = load_credentials() is not None
        instagram = load_instagram_credentials()
        insights = load_instagram_credentials(INSIGHTS_KEYCHAIN_ACCOUNT)
        tiktok_credentials = tiktok.load_credentials()
        youtube = load_youtube_credentials()
    except (
        MediaHostError,
        InstagramError,
        tiktok.TikTokError,
        YouTubeError,
        SecretStoreError,
    ) as error:
        _fail(str(error), json_output)
    b2_text = "configured" if b2_configured else "missing (run `hikepost auth b2`)"
    instagram_text = (
        f"@{instagram.username}" if instagram else "missing (run `hikepost auth instagram`)"
    )
    insights_text = (
        f"@{insights.username}" if insights else "missing (run `hikepost auth instagram-insights`)"
    )
    tiktok_text = (
        f"@{tiktok_credentials.username}"
        if tiktok_credentials
        else "missing (run `hikepost auth tiktok`)"
    )
    youtube_text = youtube.handle if youtube else "missing (run `hikepost auth youtube`)"
    _echo(
        {
            "b2": "configured" if b2_configured else "missing",
            "instagram": instagram.username if instagram else "missing",
            "instagram_insights": insights.username if insights else "missing",
            "tiktok": tiktok_credentials.username if tiktok_credentials else "missing",
            "youtube": youtube.handle if youtube else "missing",
        },
        f"B2: {b2_text}\nInstagram: {instagram_text}\nInstagram insights: {insights_text}\n"
        f"TikTok: {tiktok_text}\nYouTube: {youtube_text}",
        json_output,
    )


@media_app.command("test")
def media_test(confirm: ConfirmOption = False, json_output: JsonOption = False) -> None:
    """Upload a tiny image, fetch it via its expiring link, and delete it."""
    if not confirm:
        _fail("This uploads to B2 and deletes again; rerun with --confirm", json_output)
    try:
        credentials = load_credentials()
        if credentials is None:
            _fail("No B2 credentials; run `hikepost auth b2`", json_output)
        with B2Client(credentials) as client:
            check_round_trip(client)
    except (MediaHostError, SecretStoreError) as error:
        _fail(str(error), json_output)
    _echo(
        {"b2": "ok"},
        "B2 OK: upload, anonymous fetch via expiring link, delete.",
        json_output,
    )


@instagram_app.command("insights")
def instagram_insights(json_output: JsonOption = False) -> None:
    """Read follower counts, 30-day account totals and lifetime insights of all posts into
    artifacts/instagram-insights.json."""
    try:
        credentials = load_instagram_credentials(INSIGHTS_KEYCHAIN_ACCOUNT)
        if credentials is None:
            _fail("No insights token; run `hikepost auth instagram-insights`", json_output)
        with InstagramClient(credentials.access_token) as client:
            snapshot = fetch_insights(client, credentials)
    except (InstagramError, SecretStoreError) as error:
        _fail(str(error), json_output)
    path = save_insights(snapshot, Path.cwd())
    missing = sum(1 for item in snapshot.media if item.metrics is None)
    followers = snapshot.account.followers
    _echo(
        {
            "path": _display_path(path),
            "followers": str(followers),
            "posts": str(len(snapshot.media)),
            "without": str(missing),
        },
        f"{followers} followers. Read insights of the account and {len(snapshot.media)} posts "
        f"({missing} without data) into {_display_path(path)}.",
        json_output,
    )


@instagram_app.command("inspiration")
def instagram_inspiration(
    days: Annotated[
        int, typer.Option(min=1, max=90, help="Days to cover; reels younger than two are left out.")
    ] = 7,
    json_output: JsonOption = False,
) -> None:
    """List reels that did far better than usual for their account, from the accounts in
    artifacts/inspiration-accounts.txt, into artifacts/inspiration/<date>.md."""
    now = datetime.now(UTC)
    try:
        usernames = load_accounts(Path.cwd())
        credentials = load_instagram_credentials(INSIGHTS_KEYCHAIN_ACCOUNT)
        if credentials is None:
            _fail("No insights token; run `hikepost auth instagram-insights`", json_output)
        with InstagramClient(credentials.access_token) as client:
            inspiration = find_inspiration(client, credentials, usernames, now, days)
    except (InspirationError, InstagramError, SecretStoreError) as error:
        _fail(str(error), json_output)
    path = save_report(inspiration, Path.cwd(), now, days)
    _echo(
        {
            "path": _display_path(path),
            "accounts": str(len(usernames)),
            "outliers": str(len(inspiration.outliers)),
            "unavailable": ",".join(inspiration.unavailable),
        },
        f"{len(inspiration.outliers)} outliers from {len(usernames)} accounts "
        f"({len(inspiration.unavailable)} unavailable) in {_display_path(path)}.",
        json_output,
    )


@instagram_app.command("watch")
def instagram_watch(
    username: Annotated[str, typer.Argument(help="A professional account, e.g. '@name'.")],
    reels: Annotated[int, typer.Option("--reels", min=1, max=10, help="Reels to look at.")] = 3,
    json_output: JsonOption = False,
) -> None:
    """Turn the most viewed among an account's 50 latest posts into review folders below
    artifacts/inspiration/@<account>/, with their numbers in reels.json."""
    _announce_speech_model()
    try:
        credentials = load_instagram_credentials(INSIGHTS_KEYCHAIN_ACCOUNT)
        if credentials is None:
            _fail("No insights token; run `hikepost auth instagram-insights`", json_output)
        with InstagramClient(credentials.access_token) as client:
            path, watched = watch_account(
                client, credentials, username, reels, Path.cwd(), datetime.now(UTC)
            )
    except (InstagramError, SecretStoreError, VideoError) as error:
        _fail(str(error), json_output)
    if json_output:
        typer.echo(watched.model_dump_json())
        return
    typer.echo(
        f"@{watched.username}: {watched.followers} followers, usually {watched.usual_views:.0f} "
        f"views per reel. Numbers in {_display_path(path)}."
    )
    for reel in watched.reels:
        if reel.folder:
            likes = "hidden" if reel.likes is None else reel.likes
            folder = _display_path(path.parent / reel.folder)
            typer.echo(f"  {reel.views:>12} views, {likes} likes  {folder}")
    without_video = sum(1 for reel in watched.reels if reel.folder is None)
    if without_video:
        typer.echo(f"  {without_video} more viewed reels come without a video.")


@instagram_app.command("publish")
def instagram_publish(
    title: HikeArgument, confirm: ConfirmOption = False, json_output: JsonOption = False
) -> None:
    """Publish an approved post as a carousel. Goes live immediately; without --confirm only
    checks."""
    repository = _repository(title, json_output)
    post = _load(repository, json_output)
    try:
        files = slide_files(post, repository)
        instagram = load_instagram_credentials()
        b2 = load_credentials()
    except (PublishError, InstagramError, MediaHostError, SecretStoreError) as error:
        _fail(str(error), json_output)
    if instagram is None or b2 is None:
        _fail("Credentials missing; see `hikepost auth status`", json_output)
    if not confirm:
        _fail(
            f"Would publish {len(files)} slides to @{instagram.username}, visible immediately. "
            "Rerun with --confirm",
            json_output,
        )
    try:
        with B2Client(b2) as host, InstagramClient(instagram.access_token) as client:
            published = publish_post(post, repository, host, client, instagram)
    except (PublishError, InstagramError, MediaHostError, SecretStoreError) as error:
        _fail(str(error), json_output)
    link = published.publication.permalink if published.publication else None
    _echo(
        {"state": published.state, "permalink": link or ""},
        f"Published to @{instagram.username}: {link or 'link unavailable, check Instagram'}\n"
        "Next: add music and the location in the Instagram app (edit post); the API sets neither.",
        json_output,
    )


@tiktok_app.command("export")
def tiktok_export(title: HikeArgument, json_output: JsonOption = False) -> None:
    """Write an approved post as photos and a caption to upload in the TikTok app."""
    repository = _repository(title, json_output)
    post = _load(repository, json_output)
    try:
        export = export_tiktok(post, repository)
    except (ExportError, TileFetchError, VideoError) as error:
        _fail(str(error), json_output)
    folder = _display_path(export.folder)
    if json_output:
        result = {"folder": folder, "stills": export.stills}
        typer.echo(json.dumps(result, ensure_ascii=False))
        return
    typer.echo(f"TikTok folder: {folder}")
    if export.stills:
        typer.echo(f"Video stills, consider real photos: {', '.join(export.stills)}")
    typer.echo(
        "Next: AirDrop it to your phone, upload the photos in order, paste the caption, "
        "and add music and the location."
    )
    subprocess.run(["open", str(export.folder)], check=False)


@tiktok_app.command("upload")
def tiktok_upload(
    video: Annotated[Path, typer.Argument(help="Finished reel, MP4 or MOV.")],
    at: Annotated[
        datetime | None,
        typer.Option(
            "--at",
            formats=["%Y-%m-%d %H:%M"],
            help="Local time to go live; without it or --now the post stays a draft in Buffer.",
        ),
    ] = None,
    now: Annotated[bool, typer.Option("--now", help="Go live at once and wait for it.")] = False,
    cover_at: Annotated[
        float | None,
        typer.Option(
            "--cover-at", help="Second of the video to show as cover; without it the first frame."
        ),
    ] = None,
    confirm: ConfirmOption = False,
    json_output: JsonOption = False,
) -> None:
    """Hand a reel to Buffer, which posts it to TikTok; its caption is read from stdin."""
    caption = sys.stdin.read().strip()
    due_at = at.astimezone() if at else None
    if at and now:
        _fail("Choose --at or --now", json_output)
    plan = _tiktok_plan(due_at, now) or "as a draft"
    try:
        tiktok.check_upload(video, caption, due_at, cover_at)
        with httpx.Client(timeout=30.0) as http:
            api_key, channel = _tiktok_access(http, json_output)
            posts = tiktok.fetch_posts(channel, api_key, http)
            if caption in {post.text.strip() for post in posts}:
                _fail(
                    f"Buffer already has a post for @{channel.username} with this caption",
                    json_output,
                )
            if not confirm:
                megabytes = video.stat().st_size / 1e6
                typer.echo(
                    f"Would hand {video.name} ({megabytes:.1f} MB) to Buffer {plan} for "
                    f"@{channel.username}, cover at {cover_at or 0:.1f} s:\n\n{caption}\n",
                    err=json_output,
                )
                _fail("Nothing uploaded; rerun with --confirm", json_output)
            video_id = tiktok.upload_video(video, channel, api_key, http)
            post_id = tiktok.create_post(
                channel, video_id, caption, due_at, api_key, http, cover_at, now
            )
            if now:
                _echo_tiktok_live(post_id, api_key, http, json_output)
                return
    except (tiktok.TikTokError, SecretStoreError, VideoError) as error:
        _fail(str(error), json_output)
    _echo(
        {"id": post_id, "live_at": due_at.isoformat() if due_at else ""},
        f"Handed to Buffer {plan} for @{channel.username}.",
        json_output,
    )


@tiktok_app.command("update")
def tiktok_update(
    at: Annotated[
        datetime | None,
        typer.Option("--at", formats=["%Y-%m-%d %H:%M"], help="New local time to go live."),
    ] = None,
    now: Annotated[bool, typer.Option("--now", help="Go live at once and wait for it.")] = False,
    cover_at: Annotated[
        float | None, typer.Option("--cover-at", help="Second of the video to show as cover.")
    ] = None,
    confirm: ConfirmOption = False,
    json_output: JsonOption = False,
) -> None:
    """Change time or cover of the scheduled reel whose caption is read from stdin."""
    caption = sys.stdin.read().strip()
    due_at = at.astimezone() if at else None
    if at and now:
        _fail("Choose --at or --now", json_output)
    changes = [
        _tiktok_plan(due_at, now),
        f"with its cover at {cover_at:.1f} s" if cover_at is not None else "",
    ]
    plan = " ".join(change for change in changes if change)
    if not plan:
        _fail("Nothing to change; give --at, --now or --cover-at", json_output)
    try:
        with httpx.Client(timeout=30.0) as http:
            api_key, channel = _tiktok_access(http, json_output)
            post = tiktok.find_scheduled(tiktok.fetch_posts(channel, api_key, http), caption)
            tiktok.check_update(post, due_at, cover_at)
            if not confirm:
                typer.echo(
                    f"Would set the post for @{channel.username} {plan}:\n\n{caption}\n",
                    err=json_output,
                )
                _fail("Nothing changed; rerun with --confirm", json_output)
            tiktok.update_post(post, due_at, cover_at, now, api_key, http)
            if now:
                _echo_tiktok_live(post.id, api_key, http, json_output)
                return
    except (tiktok.TikTokError, SecretStoreError) as error:
        _fail(str(error), json_output)
    _echo({"id": post.id}, f"Set the post for @{channel.username} {plan}.", json_output)


def _tiktok_plan(due_at: datetime | None, now: bool) -> str:
    if now:
        return "to go live now"
    return f"to go live at {due_at:%Y-%m-%d %H:%M}" if due_at else ""


def _echo_tiktok_live(post_id: str, api_key: str, http: httpx.Client, json_output: bool) -> None:
    link = tiktok.wait_until_live(post_id, api_key, http)
    text = "Buffer is still sending the post; look there, do not send it again."
    if link is not None:
        text = f"Live on TikTok: {link}"
    _echo({"id": post_id, "link": link or ""}, text, json_output)


@tiktok_app.command("insights")
def tiktok_insights(json_output: JsonOption = False) -> None:
    """Read lifetime insights of recent posts through Buffer and add them to
    artifacts/tiktok-insights.json, which keeps older posts."""
    try:
        with httpx.Client(timeout=30.0) as http:
            api_key, channel = _tiktok_access(http, json_output)
            snapshot = fetch_tiktok_insights(channel, api_key, http, Path.cwd())
    except (tiktok.TikTokError, InsightsFileError, SecretStoreError) as error:
        _fail(str(error), json_output)
    path = save_insights(snapshot, Path.cwd())
    missing = sum(1 for post in snapshot.posts if post.metrics is None)
    _echo(
        {
            "path": _display_path(path),
            "posts": str(len(snapshot.posts)),
            "without": str(missing),
        },
        f"{len(snapshot.posts)} posts of @{snapshot.username} ({missing} without data yet) "
        f"in {_display_path(path)}.",
        json_output,
    )


def _tiktok_access(http: httpx.Client, json_output: bool) -> tuple[str, tiktok.Channel]:
    credentials = tiktok.load_credentials()
    if credentials is None:
        _fail("No TikTok access; run `hikepost auth tiktok`", json_output)
    channel = tiktok.fetch_channel(credentials.api_key, http)
    if channel.id != credentials.channel_id:
        raise tiktok.TikTokError("Buffer returned a different TikTok channel")
    return credentials.api_key, channel


@youtube_app.command("upload")
def youtube_upload(
    video: Annotated[Path, typer.Argument(help="Finished reel, MP4 or MOV.")],
    title: Annotated[str, typer.Option("--title", help="Title of the video.")],
    thumbnail: Annotated[
        Path | None, typer.Option("--thumbnail", help="Cover, JPEG or PNG in 9:16.")
    ] = None,
    confirm: ConfirmOption = False,
    json_output: JsonOption = False,
) -> None:
    """Upload a reel as a private video; its description is read from stdin."""
    description = sys.stdin.read().strip()
    title = title.strip()
    try:
        check_upload(video, title, description)
        if thumbnail:
            check_thumbnail(thumbnail)
        with httpx.Client(timeout=30.0) as http:
            access_token, channel = _youtube_access(http, json_output)
            if title in fetch_upload_titles(channel, access_token, http):
                _fail(f"{channel.handle} already has a video titled: {title}", json_output)
            if not confirm:
                megabytes = video.stat().st_size / 1e6
                typer.echo(
                    f"Would upload {video.name} ({megabytes:.1f} MB) as private to "
                    f"{channel.handle}:\n\n{title}\n\n{description}\n\n"
                    f"Thumbnail: {thumbnail.name if thumbnail else 'chosen by YouTube'}\n",
                    err=json_output,
                )
                _fail("Nothing uploaded; rerun with --confirm", json_output)
            video_id = upload_private_video(video, title, description, access_token, http)
            url = f"https://studio.youtube.com/video/{video_id}/edit"
            typer.echo(f"Uploaded as private: {url}", err=json_output)
            if thumbnail:
                set_thumbnail(video_id, thumbnail, access_token, http)
    except (GoogleAuthError, YouTubeError, SecretStoreError) as error:
        _fail(str(error), json_output)
    if json_output:
        typer.echo(json.dumps({"id": video_id, "url": url}))
    elif thumbnail:
        typer.echo("Thumbnail set.")


@youtube_app.command("thumbnail")
def youtube_thumbnail(
    video_id: Annotated[str, typer.Argument(help="ID of a video on the channel.")],
    image: Annotated[Path, typer.Argument(help="Cover, JPEG or PNG in 9:16.")],
    confirm: ConfirmOption = False,
    json_output: JsonOption = False,
) -> None:
    """Replace the thumbnail of an uploaded video."""
    try:
        check_thumbnail(image)
        if not confirm:
            _fail(f"Would set {image.name} on {video_id}; rerun with --confirm", json_output)
        with httpx.Client(timeout=30.0) as http:
            access_token, _ = _youtube_access(http, json_output)
            set_thumbnail(video_id, image, access_token, http)
    except (GoogleAuthError, YouTubeError, SecretStoreError) as error:
        _fail(str(error), json_output)
    _echo({"id": video_id}, f"Thumbnail set on {video_id}.", json_output)


@youtube_app.command("insights")
def youtube_insights(json_output: JsonOption = False) -> None:
    """Read subscribers, current counters and lifetime analytics of all videos into
    artifacts/youtube-insights.json."""
    try:
        with httpx.Client(timeout=30.0) as http:
            access_token, channel = _youtube_access(http, json_output)
            snapshot = fetch_youtube_insights(channel, access_token, http)
    except (GoogleAuthError, YouTubeError, SecretStoreError) as error:
        _fail(str(error), json_output)
    path = save_insights(snapshot, Path.cwd())
    missing = sum(1 for video in snapshot.videos if video.analytics is None)
    _echo(
        {
            "path": _display_path(path),
            "subscribers": str(snapshot.subscribers),
            "videos": str(len(snapshot.videos)),
            "without": str(missing),
        },
        f"{snapshot.subscribers} subscribers. Read {len(snapshot.videos)} videos "
        f"({missing} without analytics) into {_display_path(path)}.",
        json_output,
    )


def _youtube_access(http: httpx.Client, json_output: bool) -> tuple[str, Channel]:
    client, credentials = load_client(), load_youtube_credentials()
    if client is None or credentials is None:
        _fail("No YouTube access; run `hikepost auth youtube`", json_output)
    access_token = fetch_access_token(client, credentials.refresh_token, http)
    channel = fetch_channel(access_token, http)
    if channel.id != credentials.channel_id:
        raise YouTubeError("YouTube returned a different channel")
    return access_token, channel


@reel_app.command("media")
def reel_media(
    title: HikeArgument,
    files: Annotated[list[str], typer.Argument(help="File names in the hike's input folder.")],
    look_strength: Annotated[
        float, typer.Option("--look-strength", min=0, max=MAX_LOOK_STRENGTH)
    ] = DEFAULT_LOOK_STRENGTH,
    json_output: JsonOption = False,
) -> None:
    """Grade input photos and videos with the colour look into ~/Movies, where Edits reads them."""
    paths = _hike(title, json_output)
    try:
        graded = grade_reel_media(
            paths.input, files, look_strength, edits_media_directory(paths.name)
        )
    except (ReelMediaError, VideoError, OSError) as error:
        _fail(str(error), json_output)
    if json_output:
        listed = [
            {"path": media.path.as_posix(), "hdr_source": media.hdr_source} for media in graded
        ]
        typer.echo(json.dumps({"files": listed}, ensure_ascii=False))
        return
    for media in graded:
        typer.echo(media.path.as_posix())
        if media.hdr_source:
            typer.echo(
                f"Warning: {media.path.name} comes from an HDR video; the look is made for SDR, "
                "so check its colours.",
                err=True,
            )


@reel_app.command("beats")
def reel_beats(
    media: Annotated[Path, typer.Argument(help="An export with the music alone, or a song.")],
    fps: Annotated[int, typer.Option("--fps", min=1, help="Frame rate of the reel.")] = 30,
    beats_per_bar: Annotated[int, typer.Option("--beats-per-bar", min=1)] = 4,
    json_output: JsonOption = False,
) -> None:
    """Measure beats and bar starts, with the frame to cut on, where Edits' markers are wrong."""
    try:
        analysis = analyse_beats(read_audio(media, SAMPLE_RATE), beats_per_bar)
    except (VideoError, ValueError) as error:
        _fail(str(error), json_output)
    rows = [
        {
            "seconds": beat.seconds,
            "frame": cut_frame(beat.seconds, fps),
            "cut_seconds": round(cut_frame(beat.seconds, fps) / fps, 4),
            "bar_start": beat.bar_start,
            "strength": beat.strength,
        }
        for beat in analysis.beats
    ]
    if json_output:
        typer.echo(json.dumps({"bpm": analysis.bpm, "fps": fps, "beats": rows}))
        return
    typer.echo(f"{analysis.bpm} BPM; cut at 'cut', the last frame at or before the beat.")
    for row in rows:
        bar = "bar" if row["bar_start"] else ""
        typer.echo(
            f"{row['seconds']:8.3f} s  frame {row['frame']:5d}  cut {row['cut_seconds']:8.3f} s"
            f"  {bar:3}  strength {row['strength']}"
        )


@reel_app.command("check")
def reel_check(
    video: Annotated[Path, typer.Argument(help="The finished reel, exported with its music.")],
    caption: Annotated[
        Path | None, typer.Option("--caption", help="Text file with the caption.")
    ] = None,
    sound: Annotated[
        Path | None,
        typer.Option("--sound", help="Corrected sound.txt of an export that sounds the same."),
    ] = None,
    json_output: JsonOption = False,
) -> None:
    """Write artifacts/reviews/<video>/ for the reel-reviewer agent: frames with time stamps and
    heard words, cuts, overlays that miss a cut, black gaps, loudness, caption and
    artifacts/reel-criteria.md."""
    _announce_speech_model()
    try:
        review = write_review(
            video,
            review_directory(Path.cwd(), video),
            caption=caption.read_text(encoding="utf-8") if caption else None,
            criteria=load_criteria(Path.cwd()),
            sound=sound.read_text(encoding="utf-8") if sound else None,
        )
    except (ReviewError, VideoError, OSError) as error:
        _fail(str(error), json_output)
    if json_output:
        typer.echo(json.dumps(_review_result(review), ensure_ascii=False))
        return
    facts = review.facts
    typer.echo(f"Review folder: {_display_path(review.folder)}")
    typer.echo(f"{facts.seconds} s, cuts at {', '.join(map(str, facts.cuts)) or 'none'}")
    if facts.late_overlays:
        late = ", ".join(map(str, facts.late_overlays))
        typer.echo(f"Appears just after a cut: {late} s. Start it on the cut or clearly later.")
    if facts.black:
        typer.echo(f"Black from {', '.join(f'{start} to {end} s' for start, end in facts.black)}")
    _echo_heard(review)
    typer.echo("Correct sound.txt, add the song and sounds that matter, and run again.")


@reel_app.command("watch")
def reel_watch(
    link: Annotated[str, typer.Argument(help="Link to a public Instagram reel or TikTok video.")],
    json_output: JsonOption = False,
) -> None:
    """Turn the reel behind a link into a review folder below artifacts/inspiration/@<account>/:
    frames with time stamps and heard words, cuts, loudness and caption. Its numbers go to
    <id>.json next to the folder."""
    _announce_speech_model()
    try:
        post, review = watch_link(link, Path.cwd())
    except (SharedPostError, ReviewError, VideoError) as error:
        _fail(str(error), json_output)
    if json_output:
        result = {"post": post.model_dump(mode="json"), **_review_result(review)}
        typer.echo(json.dumps(result, ensure_ascii=False))
        return
    counts = {"views": post.views, "likes": post.likes, "comments": post.comments}
    known = ", ".join(f"{count} {name}" for name, count in counts.items() if count is not None)
    typer.echo(f"@{post.username} on {post.platform}, {post.published:%Y-%m-%d}: {known}")
    typer.echo(f"Review folder: {_display_path(review.folder)}, {review.facts.seconds} s")
    _echo_heard(review)


@reel_app.command("list")
def reel_list(json_output: JsonOption = False) -> None:
    """List the reels in artifacts/reels/ by state, with missing and misplaced files."""
    reels = ReelLibrary(Path.cwd()).reels()
    if json_output:
        typer.echo(
            json.dumps({"reels": [_reel_result(reel) for reel in reels]}, ensure_ascii=False)
        )
        return
    for state in ReelState:
        listed = [reel for reel in reels if reel.state is state]
        typer.echo(f"{state} ({len(listed)})")
        for reel in listed:
            typer.echo(f"  {reel.name}{_reel_gaps(reel)}")


@reel_app.command("mark")
def reel_mark(
    reel: Annotated[str, typer.Argument(help="Its number, e.g. 43b, or its full name.")],
    state: Annotated[ReelState, typer.Argument(help="Where it belongs now.")],
    json_output: JsonOption = False,
) -> None:
    """Move a reel with all its files to artifacts/reels/<state>/ and name its Edits project."""
    try:
        marked = ReelLibrary(Path.cwd()).mark(reel, state)
    except (ReelLibraryError, OSError) as error:
        _fail(str(error), json_output)
    if json_output:
        typer.echo(json.dumps(_reel_result(marked), ensure_ascii=False))
        return
    typer.echo(f"{marked.name}: {marked.state}{_reel_gaps(marked)}")
    typer.echo(f"Rename its project in Edits to: {marked.edits_project}")


def _reel_result(reel: Reel) -> dict[str, object]:
    return {
        "name": reel.name,
        "state": reel.state,
        "folder": _display_path(reel.folder),
        "edits_project": reel.edits_project,
        "missing": reel.missing(),
        "misplaced": reel.misplaced(),
    }


def _reel_gaps(reel: Reel) -> str:
    gaps = {"missing": reel.missing(), "belongs into extras": reel.misplaced()}
    return "".join(f" · {gap}: {', '.join(names)}" for gap, names in gaps.items() if names)


def _review_result(review: Review) -> dict[str, object]:
    return {
        "folder": _display_path(review.folder),
        "facts": review.facts.model_dump(),
        "heard": {row * ROW_SECONDS: words for row, words in review.heard.items()},
    }


def _echo_heard(review: Review) -> None:
    for row, words in sorted(review.heard.items()):
        typer.echo(f"  {row * ROW_SECONDS:3} s  {words}")


def _announce_speech_model() -> None:
    if not model_is_loaded(speech_model_directory()):
        typer.echo("Downloading the speech model once, about 480 MB.", err=True)


def _transition(title: str, target: PostState, json_output: bool) -> None:
    repository = _repository(title, json_output)
    post = _load(repository, json_output)
    try:
        updated = transition_post(post, target)
    except InvalidPostTransitionError as error:
        _fail(str(error), json_output)
    repository.save(updated)
    _write_post(updated, repository, json_output, open_review=False)


def _hike(title: str, json_output: bool) -> HikePaths:
    try:
        return hike_paths(Path.cwd(), title)
    except InvalidHikeNameError as error:
        _fail(str(error), json_output)


def _repository(title: str, json_output: bool) -> PostRepository:
    return PostRepository(_hike(title, json_output).output)


def _load(repository: PostRepository, json_output: bool) -> PostPackage:
    try:
        return repository.load()
    except PostNotFoundError as error:
        _fail(str(error), json_output)


def _write_post(
    post: PostPackage,
    repository: PostRepository,
    json_output: bool,
    open_review: bool = True,
) -> None:
    if json_output:
        typer.echo(json.dumps(post.model_dump(mode="json"), indent=2, ensure_ascii=False))
        return
    typer.echo(f"{post.title}: {post.post_id} ({post.state})")
    for question in post.questions:
        typer.echo(f"  ? {question}")
    typer.echo(f"Review: {_display_path(repository.review_page)}")
    if open_review:
        webbrowser.open_new_tab(repository.review_page.as_uri())


def _echo(value: dict[str, str], text: str, json_output: bool) -> None:
    typer.echo(json.dumps(value, ensure_ascii=False) if json_output else text)


def _display_path(path: Path) -> str:
    try:
        return path.relative_to(Path.cwd()).as_posix()
    except ValueError:
        return path.as_posix()


def _fail(message: str, json_output: bool) -> NoReturn:
    if json_output:
        typer.echo(json.dumps({"error": message}, ensure_ascii=False))
    else:
        typer.echo(f"Error: {message}", err=True)
    raise typer.Exit(code=2)
