"""Catalog source commands: `qluent catalog pull`, `status`, `gaps`,
`propose`, `validate` and `push`.

`qluent catalog` on its own shows the vocabulary an agent authors plans
against. These work on the catalog itself -- the document a project owner
edits -- as a file: pull it, change it, check it, push it. That file can be a
working copy on an owner's machine, or live in a repository and be checked in
CI and pushed on merge.

A push names the catalog version the file was edited from, and the backend
refuses it when that is no longer the live one. `pull` notes that version
beside the CLI's config, so a push made later cannot undo a change someone
saved in the app in between.

The file is opaque here. The backend parses and validates it, so what a check
in CI accepts is exactly what a push will accept.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
from pathlib import Path
from typing import Any

import click
import httpx

from qluent_cli.client import QluentClient
from qluent_cli.config import CONFIG_DIR, load_config
from qluent_cli.rendering import Result, render

DEFAULT_CATALOG_FILE = "query_catalog.yml"
CONTRACT_KIND = "catalog_source"

# The backend stores the summary in a 54-character column.
MAX_SUMMARY_LENGTH = 54
FALLBACK_SUMMARY = "Push from qluent CLI"

_REMEDIATION_HINTS = {
    "OWNER_REQUIRED": (
        "The catalog source is for project owners: set QLUENT_USER_EMAIL (or "
        "`qluent config`) to an owner of this project."
    ),
    "CATALOG_NOT_MANAGED_FROM_REPOSITORY": (
        "See docs/catalog-in-git.md, \"Getting started\", for handing the "
        "catalog over. `qluent catalog pull` and `validate` work without it."
    ),
    "CATALOG_CONFLICT": (
        "Someone saved the catalog after the version this push was based on. "
        "Run `qluent catalog pull --output <another file>` to see what is "
        "live without overwriting yours, bring that change into your file, "
        "and push again with `--base-version <the version pull reported>`."
    ),
    "CATALOG_GAP_NOT_FOUND": (
        "Run `qluent catalog gaps --json-output` for the gaps the file has "
        "now and their ids."
    ),
    "CATALOG_INVALID": (
        "Run `qluent catalog validate` for the full list. To push it anyway, "
        "pass --allow-invalid."
    ),
}


def _fail(payload: dict[str, Any], default_message: str) -> click.ClickException:
    code = payload.get("error_code") or "CATALOG_SOURCE_ERROR"
    message = f"{code}: {payload.get('error') or default_message}"
    hint = _REMEDIATION_HINTS.get(code)
    if hint:
        message = f"{message}\n{hint}"
    return click.ClickException(message)


def _call(
    request,
    *args,
    not_served: str = "the catalog source",
    not_understood: str | None = None,
    **kwargs,
) -> dict[str, Any]:
    """Run a client call, turning transport and server failures into one
    readable error. Refusals the backend explains come back as payloads."""
    try:
        return request(*args, **kwargs)
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if status in (404, 405):
            raise click.ClickException(
                f"This Qluent backend does not serve {not_served} yet "
                f"(HTTP {status})."
            ) from exc
        if status == 422 and not_understood:
            # A request the backend's schema turns down outright, as an older
            # one does with a field it does not know.
            raise click.ClickException(not_understood) from exc
        raise click.ClickException(
            f"API error {status}: {exc.response.text[:500]}"
        ) from exc
    except httpx.HTTPError as exc:
        raise click.ClickException(f"Could not reach the Qluent API: {exc}") from exc


def _read_catalog_file(path: str) -> str:
    file = Path(path)
    if not file.is_file():
        raise click.ClickException(
            f"{path} does not exist. Run `qluent catalog pull` to create it."
        )
    text = file.read_text(encoding="utf-8")
    if not text.strip():
        raise click.ClickException(f"{path} is empty.")
    return text


def _git_summary(path: str) -> str | None:
    """`git <sha>: <subject>` for the commit checked out around ``path``.

    The summary is what the catalog's history shows for this version, so the
    commit is the most useful thing to put there. ``None`` outside a
    repository, or when git is not installed.
    """
    directory = Path(path).resolve().parent
    try:
        result = subprocess.run(
            ["git", "-C", str(directory), "log", "-1", "--format=%h%x09%s"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0 or "\t" not in result.stdout:
        return None
    sha, subject = result.stdout.strip().split("\t", 1)
    return f"git {sha}: {subject}" if subject else f"git {sha}"


def _fit_summary(summary: str) -> str:
    summary = " ".join(summary.split())
    if len(summary) <= MAX_SUMMARY_LENGTH:
        return summary
    return summary[: MAX_SUMMARY_LENGTH - 1].rstrip() + "…"


def _base_file(project_uuid: str, file: str) -> Path:
    """Where the catalog version a file was edited from is kept.

    Per project and per file: the same path can hold another project's
    catalog after `qluent config`, and its version says nothing about this
    one's.
    """
    key = f"{project_uuid}\n{Path(file).resolve()}"
    name = hashlib.sha256(key.encode()).hexdigest()[:32]
    return CONFIG_DIR / "catalog-base" / f"{name}.txt"


def _remember_base(project_uuid: str, file: str, version_id: Any) -> None:
    """Note that ``file`` holds catalog version ``version_id``, or forget
    what was noted when there is no version to name.

    Best effort, like the proposals: a pull whose version cannot be kept is
    still a pull. A push then finds no version and says so, which is safe;
    finding the one before it would not be, so that one is removed.
    """
    path = _base_file(project_uuid, file)
    if not isinstance(version_id, int) or isinstance(version_id, bool):
        try:
            path.unlink()
        except OSError:
            pass
        return
    _remember_proposal(path, str(version_id))


def _recall_base(project_uuid: str, file: str) -> int | None:
    """The catalog version ``file`` was last known to hold, or ``None``."""
    text = _recall_proposal(_base_file(project_uuid, file))
    try:
        return int(text) if text is not None else None
    except ValueError:
        return None


@click.command("pull")
@click.option(
    "--output",
    "-o",
    "output",
    default=DEFAULT_CATALOG_FILE,
    show_default=True,
    help="File to write the catalog to. Use - for stdout.",
)
@click.option("--json-output", "as_json", is_flag=True, help="Output raw JSON")
def pull(output: str, as_json: bool) -> None:
    """Write the project's live catalog to a file.

    The file is the catalog as the editor shows it. Change it and make it
    live with `qluent catalog push`. The version pulled is noted, so that the
    push is refused if the catalog was changed somewhere else in between.

    This overwrites the file: do not pull onto one that has changes you have
    not pushed.
    """
    config = load_config()
    client = QluentClient(config)
    payload = _call(client.get_catalog_source)
    if not payload.get("success", False):
        raise _fail(payload, "could not read the catalog")

    section = payload.get("section") or ""
    if not section.strip():
        raise click.ClickException("This project has no catalog yet.")

    version_id = payload.get("version_id")
    if output == "-":
        click.echo(section, nl=not section.endswith("\n"))
        return

    try:
        Path(output).write_text(section, encoding="utf-8")
    except OSError as exc:
        raise click.ClickException(f"Could not write {output}: {exc}") from exc
    _remember_base(str(config.project_uuid), output, version_id)
    contract = {
        "status": "ok",
        "contract_kind": CONTRACT_KIND,
        "file": output,
        "version_id": version_id,
        "from_build_config": bool(payload.get("from_build_config")),
        # Whether the catalog is deployed from a repository. A file pulled
        # outside that repository should then not be pushed: the next deploy
        # would undo it.
        "managed_from_repository": bool(payload.get("managed_from_repository")),
    }
    version = f"version {version_id}" if version_id is not None else "no version yet"
    human = f"Wrote {output} (catalog {version})."
    if contract["managed_from_repository"]:
        human += (
            " This catalog is deployed from a repository: change it there, "
            "not from this copy."
        )
    render(Result(json_payload=contract, human=human), as_json=as_json)


@click.command("status")
@click.argument("file", default=DEFAULT_CATALOG_FILE)
@click.option("--json-output", "as_json", is_flag=True, help="Output raw JSON")
def status(file: str, as_json: bool) -> None:
    """Say whether a catalog file is the project's live catalog.

    Compared as content, by the backend: the order of the catalog's items,
    comments and layout do not count. Run it before changing the file. When it
    differs and you have changed nothing, the live catalog was changed
    somewhere else, and pushing the file would undo that.

    Use this rather than comparing the file with a pulled copy. The two can
    read differently while being the same catalog, because the order of
    items, comments and layout are not stored.
    """
    section = _read_catalog_file(file)
    config = load_config()
    client = QluentClient(config)
    payload = _call(client.validate_catalog_source, section)
    if not payload.get("success", False):
        raise _fail(payload, "could not compare the catalog")
    if "matches_live" not in payload:
        raise click.ClickException(
            "This Qluent backend does not say whether a catalog is the live "
            "one yet; it needs a newer backend. Nothing was compared."
        )

    matches = bool(payload["matches_live"])
    version_id = payload.get("live_version_id")
    if matches:
        # The file is that version, however it got here (a clone, a copy), so
        # a change made to it from now on is a change to that version.
        _remember_base(str(config.project_uuid), file, version_id)
    contract = {
        "status": "ok",
        "contract_kind": CONTRACT_KIND,
        "file": file,
        "matches_live": matches,
        "live_version_id": version_id,
    }
    version = f"version {version_id}" if version_id is not None else "no version yet"
    human = (
        f"{file} is the live catalog ({version})."
        if matches
        else f"{file} differs from the live catalog ({version})."
    )
    render(Result(json_payload=contract, human=human), as_json=as_json)


@click.command("gaps")
@click.argument("file", default=DEFAULT_CATALOG_FILE)
@click.option("--json-output", "as_json", is_flag=True, help="Output raw JSON")
def gaps(file: str, as_json: bool) -> None:
    """List what a catalog file is missing or has wrong.

    The list the catalog assistant in the app works through: broken items,
    enabled tables no base reads, measures the project's validated queries use
    that no metric defines, saved metrics with no catalog metric, dated bases
    with no time breakdowns, and metrics another base could offer too.

    Read-only, and it changes nothing: each gap says what to change, and the
    change is made in the file. A gap marked blocked cannot be closed in the
    catalog as things stand.
    """
    section = _read_catalog_file(file)
    client = QluentClient(load_config())
    payload = _call(client.catalog_gaps, section, not_served="catalog gaps")
    if not payload.get("success", False):
        raise _fail(payload, "could not list the catalog's gaps")

    found = list(payload.get("gaps") or [])
    contract = {
        "status": "ok",
        "contract_kind": CONTRACT_KIND,
        "file": file,
        "gaps": found,
    }

    def human() -> str:
        if not found:
            return f"{file} has no gaps."
        lines = [f"{file} has {len(found)} gap(s):"]
        for gap in found:
            line = f"  - [{gap.get('kind')}] {gap.get('title')}"
            if gap.get("uses"):
                line += f" (used by {gap['uses']} validated queries)"
            if gap.get("blocked"):
                line += f" -- blocked: {gap['blocked']}"
            lines.append(line)
        lines.append(
            "Pass --json-output for each gap's id and what to change. "
            "`qluent catalog propose <id>` asks the catalog assistant for the "
            "change."
        )
        return "\n".join(lines)

    render(Result(json_payload=contract, human=human), as_json=as_json)


def _proposal_file(project_uuid: str, file: str, gap_id: str) -> Path:
    """Where the last proposal for a gap is kept, so asking again can say
    what it is asking about. The backend keeps nothing between calls.

    Kept per catalog file as well as per gap: two files of one project can
    have the same gap, and a proposal made for one says nothing about the
    other.
    """
    key = f"{project_uuid}\n{Path(file).resolve()}\n{gap_id}"
    name = hashlib.sha256(key.encode()).hexdigest()[:32]
    return CONFIG_DIR / "proposals" / f"{name}.txt"


def _proposal_text(changes: list[dict[str, Any]]) -> str:
    """The proposed items as text: what is printed, and what is sent back as
    the earlier proposal when the assistant is asked again."""
    blocks = []
    for change in changes:
        head = f"{change.get('verb')} {change.get('kind')} {change.get('name')}"
        fields = change.get("fields_changed") or []
        if fields:
            # An update prints the whole item; this says which parts are new.
            head += f" (changed: {', '.join(fields)})"
        body = change.get("after")
        lines = [f"{head}:"]
        if body:
            lines.extend(f"    {line}" for line in str(body).splitlines())
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def _remember_proposal(path: Path, text: str) -> None:
    """Keep ``text`` as the last proposal, or keep none.

    Best effort: a proposal that cannot be kept is still a proposal. But what
    is kept must be the last one whole. It is written beside the file and
    moved into place, so a write that fails part-way leaves no half of it; and
    when it fails, the proposal before it is removed, because it is no longer
    the last one and would be sent back as if it were.
    """
    scratch = path.with_suffix(".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.parent.chmod(0o700)
        scratch.write_text(text, encoding="utf-8")
        scratch.chmod(0o600)
        os.replace(scratch, path)
    except OSError:
        for stale in (scratch, path):
            try:
                stale.unlink()
            except OSError:
                pass


def _recall_proposal(path: Path) -> str | None:
    """The last proposal kept, or ``None`` when there is none that can be
    read. One that cannot be read as text is as good as none: the feedback
    still goes, without it."""
    try:
        return path.read_text(encoding="utf-8") or None
    except (OSError, ValueError):
        return None


@click.command("propose")
@click.argument("gap_id")
@click.argument("file", default=DEFAULT_CATALOG_FILE)
@click.option(
    "--feedback",
    default=None,
    help="Ask again: what is wrong with the last proposal for this gap, or "
    "what is wanted that the project does not say. The last proposal is sent "
    "along with it.",
)
@click.option(
    "--no-verify",
    is_flag=True,
    help="Do not run a new metric against its saved definition on real rows.",
)
@click.option("--json-output", "as_json", is_flag=True, help="Output raw JSON")
def propose(
    gap_id: str, file: str, feedback: str | None, no_verify: bool, as_json: bool
) -> None:
    """Ask the catalog assistant how it would close one gap.

    GAP_ID is a gap's id from `qluent catalog gaps --json-output`. The
    assistant works from what the project knows and the file does not say: its
    validated queries, the values its columns hold and its saved metrics. A
    new metric is also run against its saved definition on real rows.

    It prints the items it would add or change. The file is not touched: put
    the items in it yourself, then run `qluent catalog validate`. One model
    call, so it takes a while; ask for the gaps you mean to close, not all of
    them.

    A proposal can be argued with. Run it again with --feedback saying what is
    wrong, and the assistant proposes again knowing what it proposed before.
    The checks a proposal must pass stay the same.
    """
    section = _read_catalog_file(file)
    config = load_config()
    client = QluentClient(config)
    feedback = (feedback or "").strip() or None
    remembered = _proposal_file(str(config.project_uuid), file, gap_id)
    previous = _recall_proposal(remembered) if feedback else None
    payload = _call(
        client.propose_catalog_gap,
        section,
        gap_id,
        verify=not no_verify,
        feedback=feedback,
        previous=previous,
        not_served="catalog gap proposals",
        not_understood=(
            "This Qluent backend does not take feedback on a proposal yet; it "
            "needs a newer backend. Nothing was asked."
            if feedback
            else None
        ),
    )
    if not payload.get("success", False):
        raise _fail(payload, "could not get a proposal for the gap")

    changes = list(payload.get("changes") or [])
    problems = list(payload.get("introduced_problems") or [])
    feedback_applied = bool(payload.get("feedback_applied")) if feedback else None
    text = _proposal_text(changes)
    if changes:
        _remember_proposal(remembered, text)

    contract = {
        "status": "ok",
        "contract_kind": CONTRACT_KIND,
        "file": file,
        "gap_id": gap_id,
        "title": payload.get("title"),
        "outcome": payload.get("status"),
        "reason": payload.get("reason"),
        "check": payload.get("check"),
        "changes": changes,
        "introduced_problems": problems,
    }
    if feedback:
        contract["feedback_applied"] = feedback_applied
        contract["previous_sent"] = previous is not None

    def human() -> str:
        title = payload.get("title") or gap_id
        lines = []
        if feedback and not feedback_applied:
            lines.append(
                "The feedback did not reach the assistant: this gap is closed "
                "by rule, not by a model. This is what it proposes "
                "regardless.\n"
            )
        if not changes:
            reason = payload.get("reason") or "no reason given"
            lines.append(
                f"{title}: nothing proposed ({payload.get('status')}: {reason})."
            )
            return "\n".join(lines)
        lines.append(
            f"{title}: {len(changes)} change(s) proposed. {file} is not changed.\n"
        )
        lines.append(text)
        if payload.get("check"):
            check = f"\nCheck on real rows: {payload['check']}"
            if payload.get("reason"):
                check += f" ({payload['reason']})"
            lines.append(check)
        if problems:
            lines.append("\nProblems the catalog would have with these changes:")
            lines.extend(f"  - {problem}" for problem in problems)
        return "\n".join(lines)

    render(Result(json_payload=contract, human=human), as_json=as_json)


@click.command("validate")
@click.argument("file", default=DEFAULT_CATALOG_FILE)
@click.option("--json-output", "as_json", is_flag=True, help="Output raw JSON")
@click.pass_context
def validate(ctx: click.Context, file: str, as_json: bool) -> None:
    """Check a catalog file without saving it.

    Runs the file through the same loader and checks a push does. Exits 1 when
    it has problems, so it can gate a pull request.
    """
    section = _read_catalog_file(file)
    client = QluentClient(load_config())
    payload = _call(client.validate_catalog_source, section)
    if not payload.get("success", False):
        raise _fail(payload, "could not validate the catalog")

    problems = list(payload.get("problems") or [])
    contract = {
        "status": "ok" if not problems else "invalid",
        "contract_kind": CONTRACT_KIND,
        "file": file,
        "loads_cleanly": not problems,
        "problems": problems,
    }
    # Only a backend that makes the comparison says so; an older one is not
    # reported as "differs".
    if "matches_live" in payload:
        contract["matches_live"] = bool(payload["matches_live"])
        contract["live_version_id"] = payload.get("live_version_id")

    def human() -> str:
        if not problems:
            return f"{file} is valid."
        lines = [f"{file} has {len(problems)} problem(s):"]
        lines.extend(f"  - {problem}" for problem in problems)
        return "\n".join(lines)

    render(Result(json_payload=contract, human=human), as_json=as_json)
    if problems:
        ctx.exit(1)


@click.command("push")
@click.argument("file", default=DEFAULT_CATALOG_FILE)
@click.option(
    "--summary",
    default=None,
    help="What changed, for the catalog's history (54 characters). Defaults "
    "to the current git commit.",
)
@click.option(
    "--base-version",
    type=int,
    default=None,
    help="The catalog version the file was edited from. The push is refused "
    "when that is no longer the live one. Defaults to the version `qluent "
    "catalog pull` or `status` last found in the file; once the catalog is "
    "managed from a repository, to whatever is live now, which is the last "
    "push.",
)
@click.option(
    "--allow-invalid",
    is_flag=True,
    help="Push a catalog that has validation problems.",
)
@click.option("--json-output", "as_json", is_flag=True, help="Output raw JSON")
def push(
    file: str,
    summary: str | None,
    base_version: int | None,
    allow_invalid: bool,
    as_json: bool,
) -> None:
    """Make a catalog file the project's live catalog.

    Saved as a new version in the catalog's history, the same as a save from
    the editor. A catalog with validation problems is refused unless
    --allow-invalid is passed. Pushing the catalog that is already live does
    nothing.

    The push is refused when the catalog was changed after the version the
    file was edited from, so it cannot undo a save made in the app.
    """
    section = _read_catalog_file(file)
    config = load_config()
    project_uuid = str(config.project_uuid)
    client = QluentClient(config)

    if base_version is None:
        live = _call(client.get_catalog_source)
        if not live.get("success", False):
            raise _fail(live, "could not read the catalog")
        live_version = live.get("version_id")
        # A backend from before the handover existed does not say; it saved
        # on the live version, so that is kept for it.
        if live.get("managed_from_repository", True) or live_version is None:
            # Managed from a repository, the file is the only place the
            # catalog is changed, so what is live is the last push. And with
            # no version at all there is nothing a push could undo.
            base_version = live_version
        else:
            base_version = _recall_base(project_uuid, file)
            if base_version is None:
                raise click.ClickException(
                    f"Nothing says which catalog version {file} was edited "
                    "from, so a push could undo a change saved in the app "
                    "since. Nothing was pushed.\n"
                    f"The live catalog is version {live_version}. If {file} "
                    "was edited from it, push again with "
                    f"`--base-version {live_version}`. Otherwise run `qluent "
                    "catalog pull --output <another file>`, bring your change "
                    "into that file, and push it."
                )

    payload = _call(
        client.save_catalog_source,
        section,
        # Stripped before choosing: a blank --summary is no summary, and must
        # fall through to the commit rather than label the version with nothing.
        summary=_fit_summary(
            (summary or "").strip() or _git_summary(file) or FALLBACK_SUMMARY
        ),
        base_version_id=base_version,
        allow_invalid=allow_invalid,
    )
    if not payload.get("success", False):
        raise _fail(payload, "could not save the catalog")

    unchanged = bool(payload.get("unchanged"))
    version_id = payload.get("version_id")
    # The file is now that version: the next push from it starts there.
    _remember_base(project_uuid, file, version_id)
    contract = {
        "status": "ok",
        "contract_kind": CONTRACT_KIND,
        "file": file,
        "version_id": version_id,
        "unchanged": unchanged,
    }
    human = (
        f"{file} is already the live catalog (version {version_id}); "
        "nothing to push."
        if unchanged
        else f"Pushed {file}: catalog version {version_id} is live."
    )
    render(Result(json_payload=contract, human=human), as_json=as_json)
