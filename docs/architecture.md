# Architecture

A typed Python CLI. `typer` provides the commands, `pydantic` the schemas at every
boundary, `httpx` the REST calls, Pillow and a bundled `ffmpeg` the rendering. There
is no agent framework and no model API call: the coding agent that runs the CLI is the
creative step, reading and writing JSON files. A second agent
[reviews finished reels](reel-workflow.md#4-review-the-reel).

```text
input folder ─► snapshot ─► brief ─► proposal ─► render ─► review ─► publish
                  code       code     AI agent     code      human     code
```

## Packages

```text
src/hikepost/
  cli.py        commands
  config.py     paths and shared constants
  domain/       post schema and state transitions
  ai/           schemas of the brief and the proposal
  pipeline/     create, apply, render, publish, export, insights, inspiration, watch,
                reel media, reel review
  media/        images, video, colour look, beats, cuts, speech, contact sheets, route map
  platforms/    Instagram, TikTok (through Buffer) and YouTube clients, public video pages
  hosting/      Backblaze B2 staging
  auth/         Keychain access, Google sign-in
  storage/      post bundle and finished reels on disk
```

## Post bundle

Each hike keeps its post in `artifacts/<hike>/output/`, which Git ignores:

```text
post.json                  caption, slides, alt text, questions, state
manifest.json              input files with hashes
facts.json                 evidence
assets/source/             snapshot of the input
assets/normalized/         JPEGs; videos as H.264/AAC MP4 with poster
assets/graded/             videos and posters with the colour look
assets/preview/            small images for the agent
creative-brief.json        the agent's input
proposal.json              the agent's output (kept across --reset-output)
caption.txt                caption with hashtags (kept across --reset-output)
rendered/                  final slides: JPEG, MP4 for videos
review.html                local page to check the post
tiktok.json                optional TikTok selection (kept across --reset-output)
tiktok/                    photos and caption for TikTok
```

A post moves through `draft → rendered → reviewed → approved → published`. An approved
post cannot be changed, only rebuilt with `--reset-output`; a published one not even
that.

## Proposal

The brief lists assets, evidence, brand profile and previews. The proposal is
validated before anything is rendered: known assets, no repeated slides, text limits,
a source for every claim the agent lists. Quantities in public text that no evidence
supports join the agent's own questions as hints for the reviewer. Whether the text is
true is for the reviewer to judge: code cannot spot an invented statement that the agent
does not list.

## Route slide

The track is drawn on a map rendered locally from OpenFreeMap vector tiles and Mapzen
terrain tiles, with markers, figures and an elevation profile. Labels avoid the route;
huts and peaks on it come first. Tiles are cached in `~/Library/Caches/hikepost/tiles`.

## Security

- Credentials live only in the macOS Keychain and travel only in headers. Error
  messages contain neither tokens nor URLs.
- Instagram fetches media by URL, so slides are staged in a private B2 bucket under a
  random prefix with links that expire after an hour, then deleted.
- The container ID is saved before publishing, so a rerun after a crash cannot post
  twice.
- Input is untrusted: symlinks and XML with a DTD are rejected, image size is capped,
  remote responses are parsed into strict models.
- Files in the bundle are readable only by the user, and slides carry no EXIF data.
  Tile requests reveal the map area, nothing else.
- Speech is recognised locally, by a model pinned to one revision; no audio leaves the
  computer.

The Keychain does not protect against other programs or agents running as the same
macOS user; a separate account does.
