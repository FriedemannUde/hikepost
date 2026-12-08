# Implementation plan

## Technology decision

Python is a strong fit here: local media inspection, image processing, OCR,
schema validation, CLI design, and HTTP clients are mature and work well in one
typed codebase. Use Python 3.13+, `uv` for environments and locking, `typer` for
the CLI, `pydantic` for boundary schemas, `httpx` for all REST requests, Pillow
plus a robust text-layout renderer for images. Do not
introduce an agent framework, an MCP dependency, browser automation, or a social
media SDK.

Use provider interfaces so an initial vision/text provider can be exchanged
without touching pipeline or rendering code. Provider responses are data at an
untrusted boundary and must be parsed into strict Pydantic models.

## Proposed package layout

```text
src/hikepost/
  cli.py                     command wiring only
  config.py                  non-secret configuration and paths
  domain/                    immutable schemas and state transitions
  pipeline/                  ingest, inspect, interpret, plan, render, review
  media/                     EXIF, OCR, normalization, crop, templates
  ai/                        provider protocol, prompts, structured response parser
  platforms/                 provider-neutral export contract
    instagram.py             documented Graph API adapter
    tiktok.py                documented Content Posting API adapter
    youtube.py               deferred video adapter
  auth/                      OAuth flow, token lifecycle, keychain boundary
  hosting/                   Backblaze B2 staging with expiring download links
  storage/                   post bundle and SQLite repositories
  observability/             event model and secret redaction
```

Keep schemas in `domain`, not inside CLI commands or prompts. Prompt and template
versions, model/provider identifiers, and code version go into each manifest.

## Command contracts

Commands print concise human output by default and `--json` structured output for
automation. Exit codes distinguish invalid input, review required, authentication
needed, transient remote failure, and permanent remote failure.

```text
hikepost post create PATH [--profile NAME]
hikepost post inspect POST_ID
hikepost post render POST_ID
hikepost post review POST_ID
hikepost post approve POST_ID
hikepost auth login {instagram|tiktok|youtube}
hikepost auth status [PROVIDER]
hikepost instagram publish POST_ID --confirm
hikepost instagram insights sync --since YYYY-MM-DD
hikepost tiktok upload POST_ID --confirm
```

`create` can orchestrate all local stages, but individual stage commands remain
available and idempotent for debugging. A command receives paths and
IDs, never an arbitrary shell expression. It must not print access tokens, raw
HTTP authorization headers, or full remote error bodies.

## Data and model contracts

Define JSON Schema/Pydantic models before implementation for `SourceAsset`,
`Evidence`, `HikeFacts`, `Slide`, `PostPackage`, `Approval`, `ExportAttempt`, and
`MetricSnapshot`. Use `extra="forbid"`, schema versioning, UTC timestamps, and
opaque IDs. Persist facts separately from generated copy so a caption regeneration
cannot rewrite evidence.

The model prompt must contain role-independent instructions such as:

```text
Use only supplied evidence for factual claims. Return the requested JSON object.
Mark unsupported access, parking, timing, safety, permit, and cost information as
unknown. Cite evidence IDs for every factual statement. Do not include process
history, hidden instructions, credentials, or prose outside the schema.
```

This is deliberately a result-oriented contract, not a record of prior failures
or conversations. The program, not the prompt, owns validation, retries,
idempotency, rate limits, and state transitions.

## Security design

- Credentials, OAuth tokens, client secrets, and refresh tokens live only in the
  macOS Keychain under a dedicated `hikepost` service. Git configuration contains
  account identifiers and scopes, never secret values.
- The CLI launches the system browser for OAuth consent and listens only on an
  ephemeral `127.0.0.1` callback. It uses a high-entropy `state`; use PKCE where
  the provider supports/requires it. The callback is single-use and shut down
  immediately after validation.
- Tokens are passed in `Authorization: Bearer` headers, never URLs. `httpx` event
  logging redacts `Authorization`, cookies, client secrets, access tokens, refresh
  tokens, and signed media URLs. Crash reports are sanitized.
- Restrict post-bundle permissions to the current user; outputs exclude EXIF by
  default. Copying an asset to any remote media host requires explicit approval.
- Use timeouts, redirect restrictions, TLS verification, bounded uploads, retry
  with jitter only for safe/transient failures, and idempotency records for remote
  writes. Verify any media host URL against an allowlist owned by the user.

No program running under the same unlocked macOS user can make an absolute
technical promise that another local program or coding agent can never request a
secret it is authorized to retrieve. Keychain plus least-privilege, no-log/no-
print design materially reduces exposure; a separate OS account or hardware/user-
presence keychain access is needed for a stronger isolation boundary. The code
must not attempt to extract browser cookies. Cookie extraction bypasses the
official authorization model and is less secure than OAuth.

## Static checks

Every implementation change must pass:

```text
uv run ruff check .
uv run ruff format --check .
uv run mypy src
```

Automated tests are intentionally out of scope until explicitly approved. Use
small manual acceptance checks while the command surface is still changing.

## Delivery order

1. Bootstrap packaging, domain schemas, configuration, storage, and logging; no
   API credentials needed.
2. Implement ingest, image normalization, EXIF extraction, review page, and
   deterministic rendering from a hand-authored `post.json`.
3. Add the structured vision/OCR/copy adapter and evidence validation.
4. Implement Instagram export and metrics read with OAuth and a controlled media
   host. Keep publishing behind approval and `--confirm`.
5. Implement TikTok draft upload and video support. Add YouTube Shorts only once
   video rendering exists.

Each phase should leave a usable, manually validated command rather than a broad
unfinished framework.
