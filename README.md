# PydanticAI Codex OAuth

Importable Python package for using Codex OAuth credentials with PydanticAI.

It provides a reusable `CodexOAuthModel` so other agents can do:

```python
from pydantic_ai import Agent
from pydanticai_codex_oauth import CodexOAuthModel

agent = Agent(
    model=CodexOAuthModel(),
    instructions="You are a helpful coding assistant.",
)
```

## What It Handles

- browser OAuth login with PKCE and a localhost callback
- remote/manual paste-back OAuth
- importing an existing Codex CLI auth file
- importing a compatible auth store JSON file
- automatic token refresh before requests
- Codex-specific OpenAI Responses settings and headers
- the streaming-only Codex transport quirk, even for normal `Agent.run(...)`

## Install

```bash
uv sync
```

## Library Usage

Login once:

```bash
uv run pydanticai-codex-oauth login
```

Then use the model in your own code:

```python
from pydantic_ai import Agent
from pydanticai_codex_oauth import CodexOAuthModel

agent = Agent(
    model=CodexOAuthModel(),
    instructions="You are a concise security tutor.",
)

result = agent.run_sync("Explain PKCE in one paragraph.")
print(result.output)
```

You can also build the agent through the convenience helper:

```python
from pydanticai_codex_oauth import create_codex_agent

agent = create_codex_agent(instructions="You are a helpful coding assistant.")
result = agent.run_sync("Reply with exactly: Codex OAuth works")
print(result.output)
```

## CLI

Run browser OAuth:

```bash
uv run pydanticai-codex-oauth login
```

Run manual paste-back OAuth:

```bash
uv run pydanticai-codex-oauth login --remote
```

Import an existing Codex CLI login:

```bash
uv run pydanticai-codex-oauth login --from codex-cli
```

Import a specific auth file or auth store:

```bash
uv run pydanticai-codex-oauth login --from file --file /path/to/auth.json
```

Show the current stored profile:

```bash
uv run pydanticai-codex-oauth whoami
```

Run a prompt:

```bash
uv run pydanticai-codex-oauth prompt "Reply with exactly: Codex OAuth works"
```

Run a streaming prompt:

```bash
uv run pydanticai-codex-oauth prompt "Count from 1 to 5, one per line" --stream
```

## Storage

By default, credentials are stored in:

- `~/.pydanticai-codex-oauth/auth-store.json`

Override that location with:

- `PYDANTICAI_CODEX_OAUTH_HOME`
- `--store-dir` on the CLI

## Notes

- Codex requires instructions. Supply agent instructions or use the CLI `--system` flag.
- This package resolves or refreshes the OAuth credential before each request.
- The wrapper uses the streaming request path internally because Codex rejects the plain non-stream OpenAI Responses path in this setup.
- The auth-file import path accepts either the Codex CLI `auth.json` format or a compatible auth store JSON file that contains `access`, `refresh`, and `expires`.
