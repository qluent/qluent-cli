# `@qluent/cli`

This npm package installs the platform-specific `qluent` binary.
Downloads must use HTTPS by default, and the installer verifies each binary against a `.sha256` checksum file before installation.

## Install

```bash
npm install -g @qluent/cli --allow-scripts=@qluent/cli
```

`--allow-scripts` lets the package download the `qluent` binary for your
platform when it is installed. npm 12 and later skip that step without it,
and `qluent` then reports that its binary is missing. Earlier npm versions
accept the flag and run the step either way.

## First run

Navigate to your project directory and log in:

```bash
qluent login
```

This opens your browser for SSO authentication, saves your credentials, and writes a
`CLAUDE.md` file with Claude Code instructions in the current directory.

For local backend development, use:

```bash
qluent login --local
```

Alternatively, `qluent setup` provides an interactive flow where you paste your API key manually.

## Distribution host

By default the installer downloads binaries from:

```text
https://github.com/qluent/qluent-cli/releases/download/v<VERSION>/
```

Override for testing or private staging:

```bash
QLUENT_CLI_DIST_BASE_URL=https://your-staging-host npm install -g @qluent/cli --allow-scripts=@qluent/cli
```

Or point directly at one binary:

```bash
QLUENT_CLI_BIN_URL=https://your-host/qluent-darwin-arm64 npm install -g @qluent/cli --allow-scripts=@qluent/cli
```

For local development only, you can allow insecure `http://` download URLs with:

```bash
QLUENT_CLI_ALLOW_INSECURE_DOWNLOAD=1 npm install -g @qluent/cli --allow-scripts=@qluent/cli
```

## Troubleshooting: `qluent --version` shows an older version

`npm install -g @qluent/cli` can succeed while a different `qluent` earlier on
`PATH` (a `uv tool` install, a distro package) keeps winning. The installer
warns when it detects this and prints both paths and versions. To confirm:

```bash
which -a qluent
```

Two common causes:

- **Shell command hashing.** bash/zsh cache the resolved path, so a shell that
  ran `qluent` before the install keeps using the old one. Run `hash -r`
  (bash) or `rehash` (zsh), or start a new shell.
- **Node version managers.** With fnm/nvm/volta, npm's global bin lives under
  the *active node version* and is injected per shell, so the CLI disappears
  from `PATH` after a node upgrade or in shells started without that
  environment.

Set `QLUENT_SKIP_PATH_CHECK=1` to skip the check during install.
