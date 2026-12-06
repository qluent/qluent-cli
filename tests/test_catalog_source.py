from __future__ import annotations

import json
import os
import subprocess
from typing import Any

import httpx
import pytest
from click.testing import CliRunner

from qluent_cli import catalog_source
from qluent_cli.client import QluentClient
from qluent_cli.config import QluentConfig
from qluent_cli.main import cli

CATALOG = "query_catalog:\n  bases: {}\n  metrics:\n    orders: {aggregate: count_rows}\n"


def _config() -> QluentConfig:
    return QluentConfig(
        api_key="qk_test",
        api_url="https://api.example.com",
        project_uuid="project-123",
        user_email="owner@example.com",
    )


class FakeClient:
    """Records calls; returns the canned payloads set on the class."""

    source: dict[str, Any] = {}
    validation: dict[str, Any] = {}
    saved: dict[str, Any] = {}
    gaps: dict[str, Any] = {}
    proposal: dict[str, Any] = {}
    asked_again: dict[str, Any] = {}
    proposal_error: Exception | None = None
    gaps_error: Exception | None = None
    calls: list[tuple[str, Any]] = []

    def __init__(self, config: QluentConfig) -> None:
        self.config = config

    def get_catalog_source(self) -> dict[str, Any]:
        type(self).calls.append(("get", None))
        return dict(type(self).source)

    def validate_catalog_source(self, section: str) -> dict[str, Any]:
        type(self).calls.append(("validate", section))
        return dict(type(self).validation)

    def catalog_gaps(self, section: str) -> dict[str, Any]:
        type(self).calls.append(("gaps", section))
        if type(self).gaps_error is not None:
            raise type(self).gaps_error
        return dict(type(self).gaps)

    def propose_catalog_gap(
        self, section: str, gap_id: str, *, verify: bool = True, **asked_again: Any
    ) -> dict[str, Any]:
        type(self).calls.append(("propose", (gap_id, verify)))
        type(self).asked_again = asked_again
        if type(self).proposal_error is not None:
            raise type(self).proposal_error
        return dict(type(self).proposal)

    def save_catalog_source(self, section: str, **kwargs: Any) -> dict[str, Any]:
        type(self).calls.append(("save", {"section": section, **kwargs}))
        return dict(type(self).saved)


@pytest.fixture
def wired(monkeypatch, tmp_path):
    """The commands wired to FakeClient, run from an empty directory that is
    not a git repository."""
    monkeypatch.setattr(catalog_source, "load_config", _config)
    monkeypatch.setattr(catalog_source, "QluentClient", FakeClient)
    monkeypatch.setattr(catalog_source, "_git_summary", lambda path: None)
    monkeypatch.chdir(tmp_path)
    FakeClient.calls = []
    FakeClient.source = {"success": True, "section": CATALOG, "version_id": 23}
    FakeClient.validation = {"success": True, "loads_cleanly": True, "problems": []}
    FakeClient.saved = {"success": True, "section": CATALOG, "version_id": 24}
    FakeClient.gaps = {"success": True, "gaps": []}
    FakeClient.gaps_error = None
    FakeClient.proposal = dict(PROPOSAL)
    FakeClient.asked_again = {}
    FakeClient.proposal_error = None
    # Proposals are remembered under the config directory; keep it out of
    # the real one.
    monkeypatch.setattr(catalog_source, "CONFIG_DIR", tmp_path / ".qluent")
    return tmp_path


def _saves() -> list[dict[str, Any]]:
    return [args for name, args in FakeClient.calls if name == "save"]


# --- pull -------------------------------------------------------------------


def test_pull_writes_the_catalog_as_served(wired):
    result = CliRunner().invoke(cli, ["catalog", "pull"])

    assert result.exit_code == 0, result.output
    assert (wired / "query_catalog.yml").read_text() == CATALOG
    assert "version 23" in result.output


def test_pull_to_another_file_and_json_output(wired):
    result = CliRunner().invoke(
        cli, ["catalog", "pull", "-o", "catalog/live.yml", "--json-output"]
    )

    # The directory does not exist: pull does not invent one.
    assert result.exit_code != 0
    assert "Could not write catalog/live.yml" in result.output

    (wired / "catalog").mkdir()
    result = CliRunner().invoke(
        cli, ["catalog", "pull", "-o", "catalog/live.yml", "--json-output"]
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["contract_kind"] == "catalog_source"
    assert payload["version_id"] == 23
    assert (wired / "catalog" / "live.yml").read_text() == CATALOG


def test_pull_to_stdout_prints_only_the_catalog(wired):
    result = CliRunner().invoke(cli, ["catalog", "pull", "-o", "-"])

    assert result.exit_code == 0
    # stdout specifically: `pull -o - > file` must produce the catalog.
    assert result.stdout == CATALOG
    assert not (wired / "query_catalog.yml").exists()


def test_pull_of_a_project_without_a_catalog_writes_nothing(wired):
    FakeClient.source = {"success": True, "section": "", "version_id": None}

    result = CliRunner().invoke(cli, ["catalog", "pull"])

    assert result.exit_code != 0
    assert "no catalog" in result.output
    assert not (wired / "query_catalog.yml").exists()


def test_pull_by_a_non_owner_says_who_may(wired):
    FakeClient.source = {
        "success": False,
        "error_code": "OWNER_REQUIRED",
        "error": "Only a project owner can read or change the catalog source.",
    }

    result = CliRunner().invoke(cli, ["catalog", "pull"])

    assert result.exit_code != 0
    assert "OWNER_REQUIRED" in result.output
    assert "QLUENT_USER_EMAIL" in result.output


# --- status -----------------------------------------------------------------


def test_status_says_the_file_is_the_live_catalog(wired):
    (wired / "query_catalog.yml").write_text(CATALOG)
    FakeClient.validation = {
        "success": True,
        "loads_cleanly": True,
        "problems": [],
        "matches_live": True,
        "live_version_id": 39,
    }

    result = CliRunner().invoke(cli, ["catalog", "status"])

    assert result.exit_code == 0, result.output
    assert "is the live catalog (version 39)" in result.output
    assert FakeClient.calls == [("validate", CATALOG)]


def test_status_says_the_file_differs_without_failing(wired):
    (wired / "query_catalog.yml").write_text(CATALOG)
    FakeClient.validation = {
        "success": True,
        "loads_cleanly": True,
        "problems": [],
        "matches_live": False,
        "live_version_id": 39,
    }

    result = CliRunner().invoke(cli, ["catalog", "status", "--json-output"])

    # A difference is an answer, not a failure: the file differs every time
    # someone is part-way through a change.
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == {
        "status": "ok",
        "contract_kind": "catalog_source",
        "file": "query_catalog.yml",
        "matches_live": False,
        "live_version_id": 39,
    }


def test_status_on_a_backend_that_does_not_compare_says_so(wired):
    (wired / "query_catalog.yml").write_text(CATALOG)
    FakeClient.validation = {"success": True, "loads_cleanly": True, "problems": []}

    result = CliRunner().invoke(cli, ["catalog", "status"])

    # Not "differs": an older backend has not compared anything.
    assert result.exit_code != 0
    assert "does not say whether a catalog is the live one" in result.output


# --- propose ----------------------------------------------------------------

PROPOSAL = {
    "success": True,
    "id": "measure:sum:shop.orders.total",
    "kind": "measure",
    "title": "Add total of total",
    "status": "admitted",
    "reason": None,
    "check": "match",
    "changes": [
        {
            "verb": "add",
            "kind": "metric",
            "name": "total",
            "fields_changed": [],
            "before": None,
            "after": "type: aggregate\naggregate: sum\ncolumn: total",
        }
    ],
    "introduced_problems": [],
}


def test_propose_prints_the_items_and_leaves_the_file_alone(wired):
    (wired / "query_catalog.yml").write_text(CATALOG)

    result = CliRunner().invoke(
        cli, ["catalog", "propose", "measure:sum:shop.orders.total"]
    )

    assert result.exit_code == 0, result.output
    assert "1 change(s) proposed. query_catalog.yml is not changed." in result.output
    assert "add metric total:" in result.output
    assert "    aggregate: sum" in result.output
    assert "Check on real rows: match" in result.output
    assert (wired / "query_catalog.yml").read_text() == CATALOG
    assert FakeClient.calls == [("propose", ("measure:sum:shop.orders.total", True))]


def test_propose_as_json_and_without_the_check(wired):
    (wired / "query_catalog.yml").write_text(CATALOG)

    result = CliRunner().invoke(
        cli,
        ["catalog", "propose", "measure:sum:shop.orders.total", "--no-verify",
         "--json-output"],
    )

    assert result.exit_code == 0, result.output
    contract = json.loads(result.output)
    assert contract["outcome"] == "admitted"
    assert contract["changes"] == PROPOSAL["changes"]
    assert FakeClient.calls == [("propose", ("measure:sum:shop.orders.total", False))]


def test_propose_says_why_nothing_is_proposed(wired):
    (wired / "query_catalog.yml").write_text(CATALOG)
    FakeClient.proposal = {
        **PROPOSAL,
        "status": "blocked",
        "reason": "its SQL could not be read",
        "check": None,
        "changes": [],
    }

    result = CliRunner().invoke(cli, ["catalog", "propose", "metric:api_metric_3"])

    assert result.exit_code == 0, result.output
    assert "nothing proposed (blocked: its SQL could not be read)" in result.output


def test_propose_for_a_gap_the_file_does_not_have(wired):
    (wired / "query_catalog.yml").write_text(CATALOG)
    FakeClient.proposal = {
        "success": False,
        "error_code": "CATALOG_GAP_NOT_FOUND",
        "error": "The catalog sent has no gap `base:gone`.",
    }

    result = CliRunner().invoke(cli, ["catalog", "propose", "base:gone"])

    assert result.exit_code != 0
    assert "CATALOG_GAP_NOT_FOUND" in result.output
    assert "qluent catalog gaps --json-output" in result.output


def test_asking_again_sends_the_last_proposal_with_the_feedback(wired):
    (wired / "query_catalog.yml").write_text(CATALOG)
    gap = "measure:sum:shop.orders.total"
    CliRunner().invoke(cli, ["catalog", "propose", gap])
    assert FakeClient.asked_again == {"feedback": None, "previous": None}

    FakeClient.proposal = {**PROPOSAL, "feedback_applied": True}
    result = CliRunner().invoke(
        cli,
        ["catalog", "propose", gap, "--feedback", "Only paid orders.", "--json-output"],
    )

    assert result.exit_code == 0, result.output
    assert FakeClient.asked_again["feedback"] == "Only paid orders."
    # What was proposed before, as it was printed.
    assert "add metric total:" in FakeClient.asked_again["previous"]
    assert "aggregate: sum" in FakeClient.asked_again["previous"]
    contract = json.loads(result.output)
    assert contract["feedback_applied"] is True
    assert contract["previous_sent"] is True


def test_feedback_that_reached_nobody_is_said(wired):
    (wired / "query_catalog.yml").write_text(CATALOG)
    # A gap closed by rule: the backend answers feedback_applied false.
    result = CliRunner().invoke(
        cli, ["catalog", "propose", "offer:orders>lines", "--feedback", "Only gfv."]
    )

    assert result.exit_code == 0, result.output
    assert "The feedback did not reach the assistant" in result.output
    # Nothing was proposed before for this gap, so nothing was sent as such.
    assert FakeClient.asked_again["previous"] is None


def test_feedback_to_a_backend_that_does_not_take_it_says_so(wired):
    (wired / "query_catalog.yml").write_text(CATALOG)
    request = httpx.Request("POST", "https://api.example/gaps/propose/")
    FakeClient.proposal_error = httpx.HTTPStatusError(
        "unprocessable", request=request, response=httpx.Response(422, request=request)
    )

    result = CliRunner().invoke(
        cli, ["catalog", "propose", "base:orders", "--feedback", "One row per order."]
    )

    assert result.exit_code != 0
    assert "does not take feedback on a proposal yet" in result.output


def test_a_proposal_for_one_file_is_not_sent_for_another(wired):
    (wired / "query_catalog.yml").write_text(CATALOG)
    (wired / "other.yml").write_text(CATALOG)
    gap = "measure:sum:shop.orders.total"
    CliRunner().invoke(cli, ["catalog", "propose", gap])

    # The same gap in another file of the same project: nothing was proposed
    # for it yet.
    CliRunner().invoke(cli, ["catalog", "propose", gap, "other.yml", "--feedback", "x"])

    assert FakeClient.asked_again["previous"] is None


def test_a_proposal_that_cannot_be_kept_leaves_none_behind(wired, monkeypatch):
    (wired / "query_catalog.yml").write_text(CATALOG)
    gap = "measure:sum:shop.orders.total"
    CliRunner().invoke(cli, ["catalog", "propose", gap])

    def fail(src, dst):
        raise OSError("disk full")

    with monkeypatch.context() as patched:
        patched.setattr(catalog_source.os, "replace", fail)
        result = CliRunner().invoke(cli, ["catalog", "propose", gap])
    assert result.exit_code == 0, result.output
    assert not list((wired / ".qluent" / "proposals").glob("*"))

    # The earlier proposal is no longer the last one, so it is not sent as it.
    result = CliRunner().invoke(cli, ["catalog", "propose", gap, "--feedback", "x"])
    assert result.exit_code == 0, result.output
    assert FakeClient.asked_again == {"feedback": "x", "previous": None}
    # ...and after that run, the proposal it got is kept again.
    assert len(list((wired / ".qluent" / "proposals").glob("*.txt"))) == 1


def test_a_kept_proposal_that_is_not_text_is_left_out(wired):
    (wired / "query_catalog.yml").write_text(CATALOG)
    gap = "measure:sum:shop.orders.total"
    CliRunner().invoke(cli, ["catalog", "propose", gap])
    (kept,) = (wired / ".qluent" / "proposals").glob("*.txt")
    kept.write_bytes(b"\xff\xfe not text")

    result = CliRunner().invoke(cli, ["catalog", "propose", gap, "--feedback", "x"])

    # The feedback still goes; only the unreadable proposal does not.
    assert result.exit_code == 0, result.output
    assert FakeClient.asked_again == {"feedback": "x", "previous": None}


def test_an_update_says_which_parts_are_new(wired):
    (wired / "query_catalog.yml").write_text(CATALOG)
    FakeClient.proposal = {
        **PROPOSAL,
        "changes": [
            {
                "verb": "update",
                "kind": "metric",
                "name": "gmv",
                "fields_changed": ["description", "source_metric_id"],
                "before": "aggregate: sum",
                "after": "description: Paid order totals.\naggregate: sum",
            }
        ],
    }

    result = CliRunner().invoke(cli, ["catalog", "propose", "metric:api_metric_1"])

    assert "update metric gmv (changed: description, source_metric_id):" in (
        result.output
    )


# --- gaps -------------------------------------------------------------------

GAPS = [
    {
        "id": "measure:sum:shop.orders.total",
        "kind": "measure",
        "title": "Add total of total",
        "brief": "Add exactly one metric: aggregate `sum`, column `total`.",
        "tables": ["shop.orders"],
        "blocked": None,
        "uses": 4,
    },
    {
        "id": "metric:api_metric_3",
        "kind": "metric",
        "title": "Add Net revenue",
        "brief": "",
        "tables": [],
        "blocked": "its SQL could not be read",
        "uses": 0,
    },
]


def test_gaps_lists_what_the_file_is_missing(wired):
    (wired / "query_catalog.yml").write_text(CATALOG)
    FakeClient.gaps = {"success": True, "gaps": GAPS}

    result = CliRunner().invoke(cli, ["catalog", "gaps"])

    assert result.exit_code == 0, result.output
    assert "has 2 gap(s)" in result.output
    assert "[measure] Add total of total (used by 4 validated queries)" in result.output
    assert "[metric] Add Net revenue -- blocked: its SQL could not be read" in (
        result.output
    )
    # The file is what is looked at, not the live catalog.
    assert FakeClient.calls == [("gaps", CATALOG)]


def test_gaps_as_json_carries_what_to_change(wired):
    (wired / "query_catalog.yml").write_text(CATALOG)
    FakeClient.gaps = {"success": True, "gaps": GAPS}

    result = CliRunner().invoke(cli, ["catalog", "gaps", "--json-output"])

    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == {
        "status": "ok",
        "contract_kind": "catalog_source",
        "file": "query_catalog.yml",
        "gaps": GAPS,
    }


def test_gaps_of_a_complete_catalog_says_so(wired):
    (wired / "query_catalog.yml").write_text(CATALOG)

    result = CliRunner().invoke(cli, ["catalog", "gaps"])

    assert result.exit_code == 0, result.output
    assert "has no gaps" in result.output


def test_gaps_on_a_backend_without_them_says_so(wired):
    (wired / "query_catalog.yml").write_text(CATALOG)
    request = httpx.Request("POST", "https://api.example/query-catalog/gaps/")
    FakeClient.gaps_error = httpx.HTTPStatusError(
        "not found", request=request, response=httpx.Response(404, request=request)
    )

    result = CliRunner().invoke(cli, ["catalog", "gaps"])

    assert result.exit_code != 0
    assert "does not serve catalog gaps yet" in result.output


def test_validate_passes_the_comparison_on_when_the_backend_makes_it(wired):
    (wired / "query_catalog.yml").write_text(CATALOG)
    FakeClient.validation = {"success": True, "loads_cleanly": True, "problems": []}
    without = CliRunner().invoke(cli, ["catalog", "validate", "--json-output"])
    FakeClient.validation = {
        "success": True,
        "loads_cleanly": True,
        "problems": [],
        "matches_live": True,
        "live_version_id": 39,
    }
    with_it = CliRunner().invoke(cli, ["catalog", "validate", "--json-output"])

    assert "matches_live" not in json.loads(without.output)
    assert json.loads(with_it.output)["matches_live"] is True
    assert json.loads(with_it.output)["live_version_id"] == 39


# --- validate ---------------------------------------------------------------


def test_validate_passes_a_clean_file(wired):
    (wired / "query_catalog.yml").write_text(CATALOG)

    result = CliRunner().invoke(cli, ["catalog", "validate"])

    assert result.exit_code == 0, result.output
    assert "is valid" in result.output
    assert FakeClient.calls == [("validate", CATALOG)]


def test_validate_lists_problems_and_exits_1(wired):
    (wired / "query_catalog.yml").write_text(CATALOG)
    FakeClient.validation = {
        "success": True,
        "loads_cleanly": False,
        "problems": ["metric 'gfv': unknown column 'absent'", "base 'orders': no key"],
    }

    result = CliRunner().invoke(cli, ["catalog", "validate"])

    problems = FakeClient.validation["problems"]
    assert result.exit_code == 1
    assert "2 problem(s)" in result.output
    for problem in problems:
        assert problem in result.output

    as_json = CliRunner().invoke(cli, ["catalog", "validate", "--json-output"])
    assert as_json.exit_code == 1
    payload = json.loads(as_json.output)
    assert payload["status"] == "invalid"
    assert payload["problems"] == problems


def test_validate_without_a_file_points_at_pull(wired):
    result = CliRunner().invoke(cli, ["catalog", "validate"])

    assert result.exit_code != 0
    assert "qluent catalog pull" in result.output
    assert FakeClient.calls == []


# --- push -------------------------------------------------------------------


def test_push_bases_itself_on_the_live_version(wired):
    (wired / "query_catalog.yml").write_text(CATALOG)
    # What is live is not what is being pushed, so this is a real save.
    FakeClient.source = {
        "success": True,
        "section": CATALOG.replace("count_rows", "count_distinct"),
        "version_id": 23,
    }

    result = CliRunner().invoke(cli, ["catalog", "push"])

    assert result.exit_code == 0, result.output
    assert "version 24 is live" in result.output
    assert _saves() == [
        {
            "section": CATALOG,
            "summary": "Push from qluent CLI",
            "base_version_id": 23,
            "allow_invalid": False,
        }
    ]


# A project whose catalog the app owns: the editor saves it too, so a push
# has to name the version its file was edited from.
APP_OWNED = {
    "success": True,
    "section": CATALOG,
    "version_id": 23,
    "managed_from_repository": False,
}


def test_pull_says_when_the_catalog_is_deployed_from_a_repository(wired):
    FakeClient.source = {**APP_OWNED, "managed_from_repository": True}

    result = CliRunner().invoke(cli, ["catalog", "pull", "--json-output"])

    assert json.loads(result.output)["managed_from_repository"] is True
    assert "change it there" in CliRunner().invoke(cli, ["catalog", "pull"]).output


def test_pull_of_a_catalog_the_app_owns_says_so(wired):
    FakeClient.source = dict(APP_OWNED)

    result = CliRunner().invoke(cli, ["catalog", "pull", "--json-output"])

    assert json.loads(result.output)["managed_from_repository"] is False


def test_push_after_a_pull_names_the_version_pulled(wired):
    FakeClient.source = dict(APP_OWNED)
    assert CliRunner().invoke(cli, ["catalog", "pull"]).exit_code == 0
    (wired / "query_catalog.yml").write_text(CATALOG + "# changed\n")
    # Someone saved in the app meanwhile. The push must still say 23, so that
    # the backend refuses it rather than undo their change.
    FakeClient.source = {**APP_OWNED, "version_id": 30}

    result = CliRunner().invoke(cli, ["catalog", "push", "--summary", "Change"])

    assert result.exit_code == 0, result.output
    assert _saves()[0]["base_version_id"] == 23


def test_push_of_a_file_nothing_is_known_about_is_refused(wired):
    FakeClient.source = dict(APP_OWNED)
    (wired / "query_catalog.yml").write_text(CATALOG)

    result = CliRunner().invoke(cli, ["catalog", "push"])

    assert result.exit_code != 0
    assert _saves() == []
    assert "Nothing was pushed" in result.output
    assert "--base-version 23" in result.output


def test_push_after_a_status_that_matched_names_that_version(wired):
    FakeClient.source = dict(APP_OWNED)
    FakeClient.validation = {
        "success": True,
        "loads_cleanly": True,
        "problems": [],
        "matches_live": True,
        "live_version_id": 23,
    }
    (wired / "query_catalog.yml").write_text(CATALOG)
    assert CliRunner().invoke(cli, ["catalog", "status"]).exit_code == 0
    FakeClient.source = {**APP_OWNED, "version_id": 30}

    result = CliRunner().invoke(cli, ["catalog", "push"])

    assert result.exit_code == 0, result.output
    assert _saves()[0]["base_version_id"] == 23


def test_a_status_that_differs_says_nothing_about_the_files_version(wired):
    FakeClient.source = dict(APP_OWNED)
    FakeClient.validation = {
        "success": True,
        "loads_cleanly": True,
        "problems": [],
        "matches_live": False,
        "live_version_id": 23,
    }
    (wired / "query_catalog.yml").write_text(CATALOG)
    assert CliRunner().invoke(cli, ["catalog", "status"]).exit_code == 0

    result = CliRunner().invoke(cli, ["catalog", "push"])

    assert result.exit_code != 0
    assert _saves() == []


def test_a_second_push_starts_from_the_first(wired):
    FakeClient.source = dict(APP_OWNED)
    assert CliRunner().invoke(cli, ["catalog", "pull"]).exit_code == 0
    assert CliRunner().invoke(cli, ["catalog", "push"]).exit_code == 0

    result = CliRunner().invoke(cli, ["catalog", "push"])

    assert result.exit_code == 0, result.output
    assert [save["base_version_id"] for save in _saves()] == [23, 24]


def test_the_version_is_kept_per_file(wired):
    FakeClient.source = dict(APP_OWNED)
    assert CliRunner().invoke(cli, ["catalog", "pull", "-o", "a.yml"]).exit_code == 0
    (wired / "b.yml").write_text(CATALOG)

    result = CliRunner().invoke(cli, ["catalog", "push", "b.yml"])

    assert result.exit_code != 0
    assert _saves() == []


def test_pull_to_stdout_notes_no_version(wired):
    FakeClient.source = dict(APP_OWNED)
    assert CliRunner().invoke(cli, ["catalog", "pull", "-o", "-"]).exit_code == 0
    (wired / "query_catalog.yml").write_text(CATALOG)

    result = CliRunner().invoke(cli, ["catalog", "push"])

    assert result.exit_code != 0
    assert _saves() == []


def test_first_catalog_of_a_project_needs_no_version(wired):
    FakeClient.source = {
        "success": True,
        "section": "",
        "version_id": None,
        "managed_from_repository": False,
    }
    (wired / "query_catalog.yml").write_text(CATALOG)

    result = CliRunner().invoke(cli, ["catalog", "push"])

    assert result.exit_code == 0, result.output
    assert _saves()[0]["base_version_id"] is None


def test_push_from_a_repository_is_based_on_what_is_live(wired):
    # Managed from a repository, the file is the only writer: a version noted
    # by an old pull on this machine must not get in a deploy's way.
    managed = {**APP_OWNED, "managed_from_repository": True}
    FakeClient.source = dict(managed)
    assert CliRunner().invoke(cli, ["catalog", "pull"]).exit_code == 0
    FakeClient.source = {**managed, "version_id": 30}

    result = CliRunner().invoke(cli, ["catalog", "push"])

    assert result.exit_code == 0, result.output
    assert _saves()[0]["base_version_id"] == 30


def test_push_with_an_explicit_base_does_not_read_the_live_one(wired):
    (wired / "query_catalog.yml").write_text(CATALOG)

    result = CliRunner().invoke(
        cli,
        ["catalog", "push", "--base-version", "20", "--summary", "Add orders metric"],
    )

    assert result.exit_code == 0, result.output
    assert [name for name, _ in FakeClient.calls] == ["save"]
    assert _saves()[0]["base_version_id"] == 20
    assert _saves()[0]["summary"] == "Add orders metric"


def test_push_summary_defaults_to_the_commit_and_fits_the_column(wired, monkeypatch):
    (wired / "query_catalog.yml").write_text(CATALOG)
    monkeypatch.setattr(
        catalog_source,
        "_git_summary",
        lambda path: "git 3ee8369: Count delivered orders instead of all orders placed",
    )

    result = CliRunner().invoke(cli, ["catalog", "push"])

    assert result.exit_code == 0, result.output
    summary = _saves()[0]["summary"]
    assert summary.startswith("git 3ee8369: Count delivered orders")
    assert summary.endswith("…")
    assert len(summary) <= 54


def test_push_with_a_blank_summary_falls_back_to_the_commit(wired, monkeypatch):
    (wired / "query_catalog.yml").write_text(CATALOG)
    monkeypatch.setattr(
        catalog_source, "_git_summary", lambda path: "git 3ee8369: Add orders"
    )

    result = CliRunner().invoke(cli, ["catalog", "push", "--summary", "   "])

    assert result.exit_code == 0, result.output
    assert _saves()[0]["summary"] == "git 3ee8369: Add orders"


def test_push_of_the_live_catalog_says_nothing_changed(wired):
    (wired / "query_catalog.yml").write_text(CATALOG)
    FakeClient.saved = {"success": True, "version_id": 23, "unchanged": True}

    result = CliRunner().invoke(cli, ["catalog", "push"])

    assert result.exit_code == 0
    assert "already the live catalog" in result.output
    assert "nothing to push" in result.output


def test_push_conflict_fails_and_says_what_to_do(wired):
    (wired / "query_catalog.yml").write_text(CATALOG)
    FakeClient.saved = {
        "success": False,
        "error_code": "CATALOG_CONFLICT",
        "error": "The catalog changed since the version this save was based on.",
    }

    result = CliRunner().invoke(cli, ["catalog", "push", "--base-version", "20"])

    assert result.exit_code != 0
    assert "CATALOG_CONFLICT" in result.output
    assert "qluent catalog pull" in result.output


def test_push_before_the_catalog_is_handed_over_says_how(wired):
    (wired / "query_catalog.yml").write_text(CATALOG)
    FakeClient.saved = {
        "success": False,
        "error_code": "CATALOG_NOT_MANAGED_FROM_REPOSITORY",
        "error": "This project's catalog is edited in the app.",
    }

    result = CliRunner().invoke(cli, ["catalog", "push"])

    assert result.exit_code != 0
    assert "CATALOG_NOT_MANAGED_FROM_REPOSITORY" in result.output
    assert "edited in the app" in result.output
    assert "docs/catalog-in-git.md" in result.output


def test_push_of_an_invalid_catalog_fails_unless_allowed(wired):
    (wired / "query_catalog.yml").write_text(CATALOG)
    FakeClient.saved = {
        "success": False,
        "error_code": "CATALOG_INVALID",
        "error": "The catalog has 1 validation problem(s) and was not saved: x",
    }

    refused = CliRunner().invoke(cli, ["catalog", "push"])
    assert refused.exit_code != 0
    assert "--allow-invalid" in refused.output
    assert _saves()[0]["allow_invalid"] is False

    FakeClient.saved = {"success": True, "version_id": 24}
    allowed = CliRunner().invoke(cli, ["catalog", "push", "--allow-invalid"])
    assert allowed.exit_code == 0, allowed.output
    assert _saves()[1]["allow_invalid"] is True


def test_push_of_an_empty_file_never_reaches_the_api(wired):
    (wired / "query_catalog.yml").write_text("  \n")

    result = CliRunner().invoke(cli, ["catalog", "push"])

    assert result.exit_code != 0
    assert "is empty" in result.output
    assert FakeClient.calls == []


def test_a_backend_without_the_endpoints_is_named_as_such(wired, monkeypatch):
    def missing(self):
        request = httpx.Request("GET", "https://api.example.com/x")
        raise httpx.HTTPStatusError(
            "not found", request=request, response=httpx.Response(404, request=request)
        )

    monkeypatch.setattr(FakeClient, "get_catalog_source", missing)

    result = CliRunner().invoke(cli, ["catalog", "pull"])

    assert result.exit_code != 0
    assert "does not serve the catalog source yet" in result.output


# --- git summary ------------------------------------------------------------


def test_git_summary_reads_the_commit_around_the_file(tmp_path):
    def git(*args: str) -> None:
        subprocess.run(
            ["git", "-C", str(tmp_path), *args],
            check=True,
            capture_output=True,
            # The inherited environment, so git is found wherever the shell
            # finds it; only identity and config are pinned. Without the
            # variables that point git at another repository, which are set
            # when the suite runs from a git hook and would override -C.
            env={
                **{
                    name: value
                    for name, value in os.environ.items()
                    if name not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")
                },
                "GIT_AUTHOR_NAME": "t",
                "GIT_AUTHOR_EMAIL": "t@example.com",
                "GIT_COMMITTER_NAME": "t",
                "GIT_COMMITTER_EMAIL": "t@example.com",
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_SYSTEM": os.devnull,
            },
        )

    file = tmp_path / "query_catalog.yml"
    assert catalog_source._git_summary(str(file)) is None

    file.write_text(CATALOG)
    git("init", "-q")
    git("add", ".")
    git("commit", "-q", "-m", "Add the orders metric")

    summary = catalog_source._git_summary(str(file))
    assert summary is not None
    assert summary.startswith("git ")
    assert summary.endswith(": Add the orders metric")


# --- client -----------------------------------------------------------------


def _client(monkeypatch, handler) -> QluentClient:
    monkeypatch.setattr(
        "qluent_cli.client._build_transport", lambda: httpx.MockTransport(handler)
    )
    return QluentClient(_config())


def test_client_sends_the_save_the_backend_expects(monkeypatch):
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["url"] = str(request.url)
        seen["json"] = json.loads(request.content)
        return httpx.Response(200, json={"success": True, "version_id": 24})

    payload = _client(monkeypatch, handler).save_catalog_source(
        CATALOG, summary="Deploy", base_version_id=23
    )

    assert payload["version_id"] == 24
    assert seen["method"] == "PUT"
    assert seen["url"] == (
        "https://api.example.com/api/v1/project/project-123/query-catalog/source/"
        "?user_email=owner%40example.com"
    )
    assert seen["json"] == {
        "section": CATALOG,
        "summary": "Deploy",
        "base_version_id": 23,
        "allow_invalid": False,
    }


@pytest.mark.parametrize("status", [400, 403, 409, 422])
def test_client_returns_an_explained_refusal_as_a_payload(monkeypatch, status):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status, json={"success": False, "error_code": "X", "error": "why"}
        )

    payload = _client(monkeypatch, handler).get_catalog_source()

    assert payload == {"success": False, "error_code": "X", "error": "why"}


def test_client_raises_on_an_unexplained_failure(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        # FastAPI's own 422 for a malformed body has no error_code.
        return httpx.Response(422, json={"detail": [{"msg": "field required"}]})

    with pytest.raises(httpx.HTTPStatusError):
        _client(monkeypatch, handler).validate_catalog_source(CATALOG)
