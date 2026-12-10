# hikepost

`hikepost` is a local-first Python CLI for turning a folder of hiking photos and a
Komoot GPX export into a reviewable social-media carousel. It will prepare
assets and copy for a human to approve; it will not publish anything by default.

This repository currently contains the approved product and engineering blueprint
for the first implementation. See [the concept](docs/concept.md) and [the
implementation plan](docs/implementation-plan.md). See [local coding-agent
setup](docs/agent-tooling.md) for Codex, Copilot, and Claude Code.

## First proof of concept

Input: `artifacts/<hike>/input/` with hike photos and optional short videos (e.g. a
Komoot flyover export), at most one Komoot GPX export,
and `notes.md` with the author's facts and tips. A Komoot screenshot is the fallback
route source when no GPX file is present.

Output: a versioned post bundle containing up to ten rendered carousel images,
caption candidates, alt text, an evidence ledger, a review page, and a
machine-readable manifest. The user reviews it before it can be handed to any
social platform.

## Principles

- Local media is never changed in place.
- Deterministic work is ordinary Python code; models only perform interpretation
  and creative generation through schema-constrained calls.
- Claims about route access, parking, safety, or conditions require evidence or
  are explicitly marked for review.
- Official OAuth and documented JSON REST APIs are used for platform integrations.
  Browser-driven posting, HTML scraping, and session-cookie extraction are out of
  scope.
- Secrets are kept out of the repository, artifacts, logs, and model context.

## Current command surface

```text
hikepost hike new "Höllental"
hikepost hike notes "Höllental" < notes.txt
hikepost hike list
hikepost post create "Höllental" [--reset-output]
hikepost post creative-brief "Höllental"
hikepost post apply "Höllental"
hikepost post review "Höllental"
hikepost post approve "Höllental"
hikepost auth b2                 # once, in your own terminal
hikepost auth instagram          # once, in your own terminal
hikepost auth status
hikepost media test --confirm
hikepost instagram publish "Höllental" --confirm
```

The coding agent (Claude Code) is the creative step: it reads the brief and writes
`output/proposal.json`, which `post apply` validates and renders. See
[the post workflow](docs/post-workflow.md). `--reset-output` keeps the
model-written `proposal.json` and `caption.txt`.

## Planned platform commands

```text
hikepost tiktok upload "Höllental" --confirm
hikepost instagram insights sync --since 2026-01-01
```

Platform commands require user-owned OAuth app configuration and media hosting.

## Development

Target Python version is 3.13 or newer. The project uses `uv`, `ruff`, and
`mypy`; automated tests are deliberately deferred. See
[contributing](CONTRIBUTING.md). Do not put credentials in `.env`, source files,
fixtures, or committed configuration.

## Data and license

Route maps are drawn locally from free, keyless sources:
[OpenFreeMap](https://openfreemap.org/) vector tiles (© OpenStreetMap
contributors, ODbL; © OpenMapTiles schema) and
[Mapzen Terrain Tiles](https://registry.opendata.aws/terrain-tiles/) on AWS Open
Data for hillshade and contour lines (sources such as SRTM and EU-DEM; see its
[attribution](https://github.com/tilezen/joerd/blob/master/docs/attribution.md)).
The attribution is drawn on each map slide. Code: [MIT](LICENSE).
