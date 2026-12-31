# Project rules

The [engineering rules](https://github.com/FriedemannUde/engineering-rules/blob/main/ENGINEERING.md)
apply; this file adds what is specific to this project.

Read [the concept](docs/concept.md) and [the architecture](docs/architecture.md)
before changing this project.

## Technology

- Declare dependencies in `pyproject.toml` and install them with `uv` into the
  project's `.venv`; prefer a package that bundles a needed binary.
- Use official OAuth and JSON REST. Do not add MCP, browser automation, cookie
  extraction, social-media SDKs, or implicit publishing. Public pages are read only by
  `hikepost reel watch`, one link at a time.
- Credentials live in the macOS Keychain. Signed URLs are secrets too.

## Product

- Create and refine posts through [the post workflow](docs/post-workflow.md), reels
  through [the reel workflow](docs/reel-workflow.md).
- Keep post versions immutable. Remote writes require an approved post and
  `--confirm`.
- Never invent route, access, parking, safety, permit, or weather facts.
