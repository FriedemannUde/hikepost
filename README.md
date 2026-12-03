# hikepost

`hikepost` is a local-first Python CLI for turning a folder of hiking photos and a
Komoot GPX export into a reviewable social-media carousel. It will prepare
assets and copy for a human to approve; it will not publish anything by default.

This repository currently contains the approved product and engineering blueprint
for the first implementation. See [the concept](docs/concept.md) and [the
implementation plan](docs/implementation-plan.md). See [local coding-agent
setup](docs/agent-tooling.md) for Codex, Copilot, and Claude Code.

## First proof of concept

Input: a local folder, conventionally `artifacts/<hike>/input/`, containing hike
photos and at most one Komoot GPX export. A Komoot screenshot is the fallback route
source when no GPX file is present.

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
hikepost post create /Volumes/Media/Dolomites/tre-cime
hikepost post creative-brief <post-id>
hikepost post review <post-id>
hikepost post approve <post-id>
```

These commands safely snapshot and normalize still images, produce a deterministic
carousel draft, and create a local review page. The creative AI layer is next.
`creative-brief` writes the schema-validated, injection-safe input for that
future provider call.

## Planned platform commands

```text
hikepost instagram publish <post-id> --confirm
hikepost tiktok upload <post-id> --confirm
hikepost instagram insights sync --since 2026-01-01
```

Platform commands require user-owned OAuth app configuration and media hosting.

## Development

Target Python version is 3.12 or newer. The project uses `uv`, `ruff`, and
`mypy`; automated tests are deliberately deferred. See
[contributing](CONTRIBUTING.md). Do not put credentials in `.env`, source files,
fixtures, or committed configuration.
