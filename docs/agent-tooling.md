# Local coding-agent setup

The repository deliberately uses portable, file-based guidance rather than a
provider-specific agent server:

- `AGENTS.md` is the canonical project contract for Codex and supported VS Code
  agent workflows.
- `CLAUDE.md` gives Claude Code the same short project entry point.
- `.github/copilot-instructions.md` is the repository-wide instruction location
  for GitHub Copilot in VS Code.
- `.claude/skills/hike-post/` lets Claude Code start
  [the post workflow](post-workflow.md) from a chat request.

Open this repository folder in VS Code, install the extension/CLI for the agent
you want to use, and let it read the files above. Do not configure an MCP server
for this project. Instructions guide an agent but are not a security boundary, so
the codebase itself also validates schemas, writes, paths, and secrets.

GitHub documents VS Code repository instructions at
[Adding repository custom instructions](https://docs.github.com/en/copilot/how-tos/configure-custom-instructions-in-your-ide/add-repository-instructions-in-your-ide?tool=visualstudio).
OpenAI documents that Codex reads `AGENTS.md` in its
[prompting guide](https://developers.openai.com/cookbook/examples/gpt-5/codex_prompting_guide).
