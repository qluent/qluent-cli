"""Claude Code plugin install + sync.

Wraps `claude plugin marketplace add` / `install` so `qluent login` can offer a
one-time install of the qluent Claude Code plugin, and `claude plugin
marketplace update` / `claude plugin update` so each subsequent login pulls the
latest published plugin version. Plugin lifecycle is owned by Claude Code's
marketplace flow — this module never inspects, caches, or compares plugin
versions; it just shells out to Claude Code's idempotent commands.
"""

from __future__ import annotations

import re
import shutil
import subprocess

import click

from qluent_cli.output import echo_status

MARKETPLACE_SOURCE = "qluent/qluent-plugin-cc"
PLUGIN_NAME = "qluent"
MARKETPLACE_NAME = "qluent"
PLUGIN_ID = f"{PLUGIN_NAME}@{MARKETPLACE_NAME}"

# The marketplace was called this until it was renamed. Claude Code keeps a
# marketplace under the name it had when it was added, so an install made
# before the rename is still `qluent@qluent-metric-trees` and is updated under
# that name. Both are the same plugin from the same repository.
LEGACY_MARKETPLACE_NAME = "qluent-metric-trees"
LEGACY_PLUGIN_ID = f"{PLUGIN_NAME}@{LEGACY_MARKETPLACE_NAME}"

# The plugin id as a whole word: `qluent@qluent` is also how the legacy id
# starts, so a plain substring test would take one for the other.
_INSTALLED_ID = re.compile(
    rf"(?<![\w@.-]){re.escape(PLUGIN_NAME)}@"
    rf"({re.escape(LEGACY_MARKETPLACE_NAME)}|{re.escape(MARKETPLACE_NAME)})(?![\w.-])"
)


def claude_cli_available() -> bool:
    return shutil.which("claude") is not None


_STEP_TIMEOUT_SECONDS = 180
_LIST_TIMEOUT_SECONDS = 10


def _exec(cmd: list[str], *, timeout: int = _STEP_TIMEOUT_SECONDS) -> tuple[int, str, str]:
    """Run cmd and return (returncode, stdout, stderr).

    Returncode is -1 with the error in stderr when the call timed out or the
    binary was missing.
    """
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return -1, "", f"timed out after {timeout}s"
    except OSError as exc:
        return -1, "", str(exc)
    return result.returncode, result.stdout, result.stderr


def _run(cmd: list[str]) -> tuple[bool, str]:
    rc, stdout, stderr = _exec(cmd)
    if rc == 0:
        return True, ""
    message = (stderr or stdout or "").strip()
    return False, message or f"exit {rc}"


def _run_steps(steps: tuple[list[str], ...]) -> bool:
    for cmd in steps:
        ok, message = _run(cmd)
        if not ok:
            echo_status(f"  Failed: {' '.join(cmd[1:])}")
            if message:
                echo_status(f"  {message}")
            return False
    return True


def _capture(cmd: list[str], *, timeout: int = _LIST_TIMEOUT_SECONDS) -> str | None:
    rc, stdout, _ = _exec(cmd, timeout=timeout)
    if rc != 0:
        return None
    return stdout or ""


def installed_plugin_id() -> str | None:
    """The id the qluent plugin is installed under, or None when it is not.

    Read from `claude plugin list`. It is the legacy id for an install made
    before the marketplace was renamed.
    """
    output = _capture(["claude", "plugin", "list"])
    if output is None:
        return None
    found = _INSTALLED_ID.search(output)
    return found.group(0) if found else None


def is_claude_plugin_installed() -> bool:
    """Return True if `claude plugin list` mentions the qluent plugin."""
    return installed_plugin_id() is not None


def install_claude_plugin() -> str | None:
    """Add the marketplace and install the plugin.

    Both subcommands are idempotent — they exit 0 with an "already installed"
    message when the marketplace/plugin is already on disk.

    Returns the id it was installed under, or None when it failed. That is
    the legacy id when the marketplace is on this machine under its old name:
    Claude Code then has no marketplace called `qluent` to install from.
    """
    add = ["claude", "plugin", "marketplace", "add", MARKETPLACE_SOURCE]
    if not _run_steps((add,)):
        return None
    ok, message = _run(["claude", "plugin", "install", PLUGIN_ID])
    if ok:
        return PLUGIN_ID
    legacy_ok, legacy_message = _run(["claude", "plugin", "install", LEGACY_PLUGIN_ID])
    if legacy_ok:
        return LEGACY_PLUGIN_ID
    # Both were tried, so both are shown: the reason the second failed is not
    # always the reason the first did.
    for plugin_id, why in ((PLUGIN_ID, message), (LEGACY_PLUGIN_ID, legacy_message)):
        echo_status(f"  Failed: plugin install {plugin_id}")
        if why:
            echo_status(f"  {why}")
    return None


def sync_claude_plugin(plugin_id: str = PLUGIN_ID) -> bool:
    """Refresh marketplace metadata and pull the latest plugin version.

    Idempotent — no-ops cleanly when nothing has changed upstream. Run from the
    login path on every successful login so users don't have to remember to
    invoke `/plugin marketplace update` manually (third-party marketplaces
    have auto-update off by default in Claude Code).

    ``plugin_id`` is the id the plugin is installed under; its marketplace is
    the one that is refreshed.
    """
    marketplace = plugin_id.partition("@")[2]
    return _run_steps((
        ["claude", "plugin", "marketplace", "update", marketplace],
        ["claude", "plugin", "update", plugin_id],
    ))


def _manual_hint() -> str:
    return (
        "Install Claude Code (https://claude.ai/code), then run:\n"
        f"  claude plugin marketplace add {MARKETPLACE_SOURCE}\n"
        f"  claude plugin install {PLUGIN_ID}"
    )


def _refresh_tip(plugin_id: str = PLUGIN_ID) -> str:
    marketplace = plugin_id.partition("@")[2]
    return (
        f"Tip: in Claude Code, run /plugin marketplace update {marketplace} "
        "to refresh the qluent plugin."
    )


def offer_claude_plugin_install(install_plugin: bool | None) -> None:
    """Install or sync the qluent Claude Code plugin.

    install_plugin:
      - True  : install/sync without prompting
      - False : skip silently
      - None  : prompt for install if missing; sync silently if already present

    When the plugin is already installed, runs `sync_claude_plugin()` to pull
    any newer published version. On sync failure, falls back to a static tip
    pointing at Claude Code's own `/plugin marketplace update` flow so the
    user has a recourse without blocking login.
    """
    if install_plugin is False:
        return

    if not claude_cli_available():
        if install_plugin is True:
            echo_status(_manual_hint())
        else:
            echo_status("Claude Code CLI not detected. " + _manual_hint())
        return

    installed = installed_plugin_id()
    if installed is not None:
        if sync_claude_plugin(installed):
            echo_status(f"Claude Code plugin synced: {installed}")
        else:
            echo_status(_refresh_tip(installed))
        return

    if install_plugin is None and not click.confirm(
        "Install the qluent plugin in Claude Code?", default=True
    ):
        return
    ready = install_claude_plugin()
    if ready:
        echo_status(f"Claude Code plugin ready: {ready}")
