"""Rules every workflow keeps, so none of them is a way into a release.

zizmor finds most of this and more, but it needs the network to install and is
one step in ci.yml. These run with the suite, and one of them checks that the
zizmor step is still there and that the recipe behind it runs zizmor.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

# Imported, not importorskip: without PyYAML this file has to fail, not go quiet.
import yaml

REPO = Path(__file__).resolve().parents[1]
GITHUB = REPO / ".github"
PINNED = re.compile(r"[\w./-]+@[0-9a-f]{40}")

# The nightly runs follow HACS and Home Assistant on purpose, to see a stricter
# rule before a release does. They only read, and nothing waits for them.
FOLLOWS_UPSTREAM = {
    "validate.yml": {"hacs/action@main"},
    "hassfest.yml": {"home-assistant/actions/hassfest@master"},
}
# (workflow, job, permission) for everything above read.
WRITES = {
    ("release.yml", "release", "contents"),
    ("release.yml", "release", "id-token"),
    ("release.yml", "release", "attestations"),
    ("codeql.yml", "analyze", "security-events"),
}

WORKFLOWS = {
    path.name: yaml.safe_load(path.read_text(encoding="utf-8")) for path in sorted((GITHUB / "workflows").glob("*.y*ml"))
}


def _steps(workflow: dict) -> list[dict]:
    return [step for job in workflow["jobs"].values() for step in job.get("steps", [])]


def unpinned(name: str, workflow: dict) -> list[str]:
    used = [step["uses"] for step in _steps(workflow) if "uses" in step]
    used += [job["uses"] for job in workflow["jobs"].values() if "uses" in job]
    return [
        action
        for action in used
        if not action.startswith("./")
        and not PINNED.fullmatch(action)
        and action not in FOLLOWS_UPSTREAM.get(name, set())
    ]


def keeps_the_token(workflow: dict) -> list[dict]:
    """Checkouts that leave the job's token in .git/config. No job here pushes with git."""
    return [
        step
        for step in _steps(workflow)
        if step.get("uses", "").startswith("actions/checkout@")
        and step.get("with", {}).get("persist-credentials") is not False
    ]


def writes(name: str, workflow: dict) -> set[tuple[str, str, str]]:
    """Every permission above read. A job without a block of its own has the workflow's."""
    found = set()
    for job_name, job in workflow["jobs"].items():
        permissions = job.get("permissions", workflow.get("permissions", "write-all"))
        if isinstance(permissions, str):
            permissions = {permissions: "write"} if permissions != "read-all" else {}
        found |= {(name, job_name, scope) for scope, level in permissions.items() if level == "write"}
    return found


def inherits_secrets(workflow: dict) -> list[str]:
    return [name for name, job in workflow["jobs"].items() if job.get("secrets") == "inherit"]


@pytest.mark.parametrize("name", WORKFLOWS)
def test_every_action_is_pinned_to_a_commit(name: str) -> None:
    assert unpinned(name, WORKFLOWS[name]) == []


@pytest.mark.parametrize("name", WORKFLOWS)
def test_no_checkout_leaves_the_token_behind(name: str) -> None:
    assert keeps_the_token(WORKFLOWS[name]) == []


@pytest.mark.parametrize("name", WORKFLOWS)
def test_no_workflow_hands_on_every_secret(name: str) -> None:
    assert inherits_secrets(WORKFLOWS[name]) == []


def test_only_these_jobs_can_write() -> None:
    assert set().union(*(writes(name, workflow) for name, workflow in WORKFLOWS.items())) == WRITES


def test_the_release_waits_for_zizmor() -> None:
    """In a job the release gate requires, and not allowed to fail."""
    ci = WORKFLOWS["ci.yml"]["jobs"]
    (step,) = [
        step
        for job in ci["release-gate"]["needs"]
        for step in ci[job].get("steps", [])
        if step.get("run") == "just zizmor"
    ]
    assert "if" not in step and not step.get("continue-on-error", False)


def recipe(justfile: str, name: str) -> list[str]:
    """The command lines of a just recipe, comments left out."""
    (body,) = re.findall(rf"^{name}:\n((?:[ \t]+.*\n?)+)", justfile, re.MULTILINE)
    return [line.strip() for line in body.splitlines() if line.strip() and not line.strip().startswith("#")]


def runs_zizmor(commands: list[str]) -> bool:
    """One pinned zizmor over .github/, whose exit code is the recipe's."""
    return len(commands) == 1 and bool(
        re.fullmatch(r"uvx zizmor==\d+\.\d+\.\d+ --offline --strict-collection --min-severity medium \.github/", commands[0])
    )


def test_the_zizmor_recipe_runs_zizmor() -> None:
    """A green `just zizmor` means nothing if the recipe is emptied or ignores the result."""
    assert runs_zizmor(recipe((REPO / "justfile").read_text(encoding="utf-8"), "zizmor"))


@pytest.mark.parametrize(
    "command",
    [
        "true",
        "echo zizmor",
        "uvx zizmor --min-severity medium .github/",
        "uvx zizmor==1.33.1 --min-severity high .github/",
        "uvx zizmor==1.33.1 --min-severity medium .github/ || true",
        "-uvx zizmor==1.33.1 --min-severity medium .github/",
        "uvx zizmor==1.33.1 --no-exit-codes --min-severity medium .github/",
    ],
)
def test_the_recipe_check_sees_a_breach(command: str) -> None:
    assert not runs_zizmor(recipe(f"zizmor:\n    {command}\n", "zizmor"))


def test_dependabot_keeps_the_pins_fresh() -> None:
    config = yaml.safe_load((GITHUB / "dependabot.yml").read_text(encoding="utf-8"))
    assert [(update["package-ecosystem"], update["directory"]) for update in config["updates"]] == [
        ("github-actions", "/")
    ]


def _job(**job: object) -> dict:
    return {"permissions": {"contents": "read"}, "jobs": {"x": job}}


def test_the_checks_see_a_breach() -> None:
    assert unpinned("ci.yml", _job(steps=[{"uses": "actions/checkout@v7"}]))
    assert unpinned("ci.yml", _job(steps=[{"uses": "hacs/action@main"}])), "the exception is for the nightly run only"
    assert unpinned("ci.yml", _job(uses="someone/else/.github/workflows/x.yml@main"))
    assert keeps_the_token(_job(steps=[{"uses": "actions/checkout@v7"}]))
    assert keeps_the_token(_job(steps=[{"uses": "actions/checkout@v7", "with": {"persist-credentials": True}}]))
    assert inherits_secrets(_job(secrets="inherit"))
    assert writes("x.yml", _job(permissions={"contents": "write"})) == {("x.yml", "x", "contents")}
    assert writes("x.yml", {"jobs": {"x": {}}}), "no permissions block means the repository's default"
