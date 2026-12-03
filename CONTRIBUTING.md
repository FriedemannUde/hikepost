# Contributing

Keep changes narrow, typed, and documented. Update the data contract before its
implementation.

Run the static checks in `docs/implementation-plan.md`. Test automation is
deferred and must not be added without explicit approval. Do not commit source
media, rendered posts, tokens, client secrets, OAuth callbacks, production API
responses, or local configuration.

For a new remote integration, provide: the official documentation URL, minimal
scopes, request/response models, redaction behavior, retry/idempotency behavior,
and an explicit human confirmation point for writes.
