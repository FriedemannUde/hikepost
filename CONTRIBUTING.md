# Contributing

Follow the [project rules](AGENTS.md). Every change must pass:

```text
uv run ruff check .
uv run ruff format --check .
uv run mypy src tests
uv run pytest
```

Do not commit source media, rendered posts, credentials, production API responses or
local configuration.

A new remote integration documents its official API and minimal scopes, and defines
typed requests and responses, redaction, retries and the confirmation before writes.
