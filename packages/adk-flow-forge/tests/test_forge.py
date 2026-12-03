"""Tests that do not call a remote forge."""

from __future__ import annotations

import os

from adk_flow_forge import (
    GitForgeProtocol,
    NullGitForge,
    get_git_forge,
    parse_repo_from_remote,
    strip_draft_prefix,
)


def test_strip_draft_prefix() -> None:
    assert strip_draft_prefix("Draft: Add feature") == "Add feature"
    assert strip_draft_prefix("wip:In progress") == "In progress"
    assert strip_draft_prefix("feat: normal") == "feat: normal"


def test_parse_repo_from_remote() -> None:
    assert parse_repo_from_remote("https://github.com/DaviDWCN/adk-dev-flow.git") == "DaviDWCN/adk-dev-flow"
    assert parse_repo_from_remote("git@github.com:octocat/Hello-World.git") == "octocat/Hello-World"
    assert parse_repo_from_remote("not a remote") is None


def test_null_forge_satisfies_protocol() -> None:
    forge = NullGitForge()
    assert isinstance(forge, GitForgeProtocol)
    assert forge.platform_name == "null"
    assert forge.enabled is False
    created = forge.create_issue("local", "body")
    assert created["iid"] == 1
    assert forge.get_issue(1)["title"] == "local"
    note = forge.create_or_update_mr("feat", "main", "Draft: t", "d", draft=True)
    assert note["title"] == "Draft: t"
    ready = forge.mark_mr_ready(note["iid"])
    assert ready["iid"] == note["iid"]


def test_factory_honors_null_override(monkeypatch) -> None:
    monkeypatch.setenv("GIT_FORGE_PROVIDER", "null")
    forge = get_git_forge()
    assert isinstance(forge, NullGitForge)
    os.environ.pop("GIT_FORGE_PROVIDER", None)
