# Qluent CLI

`qluent` is a client-facing CLI for business querying and deterministic
metric-tree analysis. Querying is the default workflow; metric trees add
advanced governed RCA, trend, and lever analysis.
This README is written for the standalone `qluent-cli` repository layout.

## Client Install

The intended client install path is npm:

```bash
npm install -g @qluent/cli --allow-scripts=@qluent/cli
```

`--allow-scripts` lets the package download the `qluent` binary for your
platform when it is installed. npm 12 and later skip that step without it,
and `qluent` then reports that its binary is missing. Earlier npm versions
accept the flag and run the step either way.

Or without a global install:

```bash
npx @qluent/cli login
```

After install, authenticate via browser-based SSO:

```bash
qluent login
```

That opens your browser for SSO authentication and stores credentials locally.

Alternatively, `qluent setup` provides an interactive flow where you paste your API key manually.

For local backend development, run:

```bash
qluent login --local
```

Hosted API URLs default to client-safe mode automatically. Localhost URLs default to full-access mode for development.

## Agent Setup (Claude Code, Codex CLI, Cursor, Continue, Zed)

The easiest path is:

```bash
qluent login
```

Or, if config is already present:

```bash
qluent agents init                # writes AGENTS.md (default — read by Codex CLI, Cursor, Continue, Zed)
qluent agents init --as claude    # writes CLAUDE.md instead
qluent agents init --as both      # writes AGENTS.md + a tiny CLAUDE.md importer
```

The bundled instructions are agent-neutral and explain how to call the qluent
CLI and interpret its JSON output. `qluent claude init` is kept as a thin alias
for `qluent agents init --as claude` for back-compat.

### Local override

If a project needs to customize the bundled instructions without forking the
CLI, drop an `AGENTS.override.md` in the same directory. Codex CLI (and other
clients that follow the convention) prefer it over `AGENTS.md` for that run.
`qluent agents init` never writes to or overwrites `AGENTS.override.md`.

## First Commands

```bash
qluent status
qluent suggestions --json-output
qluent catalog --json-output
qluent query "Show revenue by region last month" --json-output
qluent trees list
qluent trees trend revenue --periods 4 --grain week
qluent trees investigate revenue --period "last week" --json-output
qluent rca analyze revenue --period "last week"
qluent elasticity revenue --outcome net_revenue --lever voucher_cost --dimension region --period "last week" --json-output
```

For Claude Code, start with `qluent suggestions --json-output` and the query
workflow. Catalog-covered questions use deterministic composed plans; the
NL-to-SQL query is the fallback. When the user explicitly requests governed
KPI movement analysis and a matching tree is configured, run `qluent trees
investigate <tree_id> --period "<period>" --json-output`. The bundle includes
`agent.status`, `agent.top_findings`, `agent.gaps`, and
`agent.recommended_next_steps` so the model can continue RCA without manually
inventing the next command.

For deterministic agent workflows, `qluent trees evaluate <tree_id> --contract-output`
emits the documented JSON contract in `docs/tree_query_contract.schema.json`. The
contract separates returned metric facts from agent interpretation and attaches
unit, grain, window, and provenance metadata to every metric value.

## Catalog as a file

A project owner can change the query catalog as a file: on their own machine,
or kept in a repository, reviewed in pull requests and deployed from CI:

```bash
qluent catalog pull       # write the live catalog to query_catalog.yml
qluent catalog status     # is the file the live catalog?
qluent catalog gaps       # what is the file missing or has wrong?
qluent catalog propose ID # how the catalog assistant would close one gap
qluent catalog validate   # check the file; exits 1 when it has problems
qluent catalog push       # make the file the live catalog
```

See [docs/catalog-without-a-repository.md](docs/catalog-without-a-repository.md)
for working from your own machine, and
[docs/catalog-in-git.md](docs/catalog-in-git.md) for a repository and a GitHub
Actions workflow.

## MCP Server (Codex CLI, Cursor, Continue, Zed, Claude Code)

`qluent mcp serve` runs an MCP stdio server that exposes the qluent client as
typed tools. Any agent that speaks the [Model Context Protocol](https://modelcontextprotocol.io)
can call qluent without per-agent forks. See [docs/mcp.md](docs/mcp.md) for the
full tool reference.

Available tools: `qluent_list_trees`, `qluent_get_tree`, `qluent_evaluate`,
`qluent_investigate`, `qluent_deep_dive`, `qluent_rca_analyze`,
`qluent_elasticity`, `qluent_query`, `qluent_compose_catalog`,
`qluent_compose_query`, `qluent_suggestions`.

The server reuses your `~/.qluent/config.json`, so log in first via
`qluent login`. Tool outputs are the same JSON contracts the CLI emits with
`--json-output`.

`qluent setup` and `qluent login` configure API access; register the MCP server
separately in your agent using the examples below. The agent must be able to find
`qluent` on its PATH; use an absolute executable path if necessary. Restart or
reconnect the agent after changing its MCP configuration. Allow a tool timeout
long enough for multi-minute queries and investigations.

### Codex CLI (`~/.codex/config.toml`)

```toml
[mcp_servers.qluent]
command = "qluent"
args = ["mcp", "serve"]
```

### Cursor (`~/.cursor/mcp.json`)

```json
{
  "mcpServers": {
    "qluent": {
      "command": "qluent",
      "args": ["mcp", "serve"]
    }
  }
}
```

### Claude Code (project `.mcp.json`)

Register the server using the [Claude Code MCP CLI](https://code.claude.com/docs/en/mcp):

```bash
claude mcp add --transport stdio --scope project qluent -- qluent mcp serve
```

This creates the following configuration in `.mcp.json` at the project root:

```json
{
  "mcpServers": {
    "qluent": {
      "command": "qluent",
      "args": ["mcp", "serve"]
    }
  }
}
```

The existing Claude Code plugin (`qluent claude init`) continues to work
unchanged; the MCP server is a parallel integration path for non-Claude agents.

## Internal / Direct Python Install

If you are installing from source instead of the npm distribution, run these commands from the
CLI repo root:

```bash
uv build
pipx install dist/qluent_cli-*.whl
```

## Building Release Binaries

For the npm installer, build a standalone binary on each target platform from the CLI repo root:

```bash
uv run --extra build python -m qluent_cli.build_binary
```

That writes a platform-specific artifact to:

```text
dist/binaries/
```

Examples:

```text
qluent-darwin-arm64
qluent-linux-x64
qluent-windows-x64.exe
```

It also writes a matching SHA-256 sidecar file for each artifact:

```text
qluent-darwin-arm64.sha256
```

PyInstaller builds for the current OS/architecture, so run the build once per target platform or use CI runners for each platform.

## Local End-To-End Smoke Test

To build the current-platform binary and smoke-test it in an isolated temp home directory:

```bash
scripts/local_smoke_test.sh
```

To also test the npm wrapper locally:

```bash
QLUENT_SMOKE_NPM=1 scripts/local_smoke_test.sh
```

To include a real API smoke test:

```bash
QLUENT_TEST_API_KEY=qk_... \
QLUENT_TEST_PROJECT_UUID=<PROJECT_UUID> \
QLUENT_TEST_USER_EMAIL=you@example.com \
QLUENT_TEST_URL=https://api.app-development.qluent.com \
QLUENT_TEST_TREE_ID=revenue \
scripts/local_smoke_test.sh
```

## Publishing

The npm wrapper lives in [npm](./npm). It is designed to download platform-specific release binaries from your distribution host.
It requires HTTPS downloads by default and verifies each binary against its `.sha256` sidecar before installation.
The default distribution host is the GitHub Releases page for `qluent/qluent-cli`.
