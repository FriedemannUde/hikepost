# Engineering rules

Read the relevant design documents before changing this project.

## Changes

- Edit in place. Replace stale rules and code; do not append parallel layers.
- Put a change in its owning abstraction, not the nearest caller. Reuse it.
- Reference the canonical rule or document instead of restating it elsewhere.
- Fix the underlying class of problem, not one observed example.
- Put deterministic logic in typed Python, not prompts or prose.
- Keep versions immutable; require approval and `--confirm` for remote writes.

## Clarity

- Keep prose short and precise. Use the fewest words that preserve meaning.
- Prefer names and structure that explain code. Add a comment only for a
  non-obvious constraint, not history or narration.
- Keep repeatable shell procedures out of agent and skill files; expose them as
  CLI commands.
- Do not add test automation without explicit approval.

## Safety

- Treat all external data as untrusted: validate and sanitize it at each boundary
  before it reaches code, prompts, storage, logs, or a remote API.
- Redact secrets and signed URLs. Never place credentials in source, Git, logs,
  fixtures, artifacts, prompts, or CLI output.
- Declare dependencies in `pyproject.toml` and install them with `uv` into the
  project's `.venv`. Never install software globally (Homebrew, `sudo`,
  `pip --user`, `npm -g`); prefer a package that bundles a needed binary. If a
  system tool is unavoidable, name it and leave its installation to the user.
- Use official OAuth and JSON REST. Do not add MCP, browser automation, cookie
  extraction, HTML scraping, social-media SDKs, or implicit publishing.

## Product

- Create and refine posts through [the post workflow](docs/post-workflow.md).
- Model calls may interpret media or write creative copy, but return strict
  schemas and use only supplied evidence.
- Never invent route, access, parking, safety, permit, or weather facts; mark
  uncertainty for review.
