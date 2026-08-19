"""Auto-PR on lane transition — git_ops stubbed, one case per typed status."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

import symphony.auto_pr as auto_pr_module
from symphony.auto_pr import maybe_open_pull_request
from symphony.issue import Issue
from symphony.utils.git_ops import GitOpResult
from symphony.workflow.config import AutoPrConfig, GitConfig


class _Cfg:
    def __init__(self, **over: Any) -> None:
        base = dict(enabled=True, remote="origin", base="dev", trigger_state="Review")
        base.update(over)
        self.git = GitConfig(auto_pr=AutoPrConfig(**base))
        self.workflow_path = Path("/repo/WORKFLOW.md")


def _issue() -> Issue:
    return Issue(
        id="card-1",
        identifier="TRL-42",
        title="Add the login form",
        description=None,
        priority=None,
        state="In Progress",
    )


@pytest.fixture
def notes() -> list[tuple[str, str]]:
    return []


def _record(notes: list[tuple[str, str]]):
    def append_note(issue: Issue, heading: str, body: str) -> None:
        notes.append((heading, body))

    return append_note


def _stub(monkeypatch, *, push: GitOpResult, pr: GitOpResult) -> list[str]:
    calls: list[str] = []

    def fake_push(*args: Any, **kwargs: Any) -> GitOpResult:
        calls.append("push")
        return push

    def fake_pr(*args: Any, **kwargs: Any) -> GitOpResult:
        calls.append("pr")
        return pr

    monkeypatch.setattr(auto_pr_module.git_ops, "push_branch", fake_push)
    monkeypatch.setattr(auto_pr_module.git_ops, "create_pull_request", fake_pr)
    return calls


def test_no_op_when_disabled(monkeypatch, notes) -> None:
    calls = _stub(
        monkeypatch,
        push=GitOpResult(True, "pushed", ""),
        pr=GitOpResult(True, "created", "", url="u"),
    )
    result = maybe_open_pull_request(
        _Cfg(enabled=False), _issue(), "Review", append_note=_record(notes)
    )
    assert result is None
    assert calls == []


def test_no_op_on_a_different_state(monkeypatch, notes) -> None:
    calls = _stub(
        monkeypatch,
        push=GitOpResult(True, "pushed", ""),
        pr=GitOpResult(True, "created", "", url="u"),
    )
    result = maybe_open_pull_request(
        _Cfg(), _issue(), "Done", append_note=_record(notes)
    )
    assert result is None
    assert calls == []


def test_trigger_state_matches_case_insensitively(monkeypatch, notes) -> None:
    _stub(
        monkeypatch,
        push=GitOpResult(True, "pushed", ""),
        pr=GitOpResult(True, "created", "", url="https://gh/pr/1"),
    )
    result = maybe_open_pull_request(
        _Cfg(), _issue(), "review", append_note=_record(notes)
    )
    assert result is not None
    assert result.opened is True


def test_success_pushes_then_opens_and_comments(monkeypatch, notes) -> None:
    calls = _stub(
        monkeypatch,
        push=GitOpResult(True, "pushed", ""),
        pr=GitOpResult(True, "created", "", url="https://gh/pr/1"),
    )
    result = maybe_open_pull_request(
        _Cfg(), _issue(), "Review", append_note=_record(notes)
    )
    assert calls == ["push", "pr"]
    assert result is not None
    assert result.opened is True
    assert result.url == "https://gh/pr/1"
    assert len(notes) == 1
    assert "https://gh/pr/1" in notes[0][1]


def test_pr_exists_counts_as_success(monkeypatch, notes) -> None:
    _stub(
        monkeypatch,
        push=GitOpResult(True, "pushed", ""),
        pr=GitOpResult(False, "pr_exists", "already exists", url="https://gh/pr/9"),
    )
    result = maybe_open_pull_request(
        _Cfg(), _issue(), "Review", append_note=_record(notes)
    )
    assert result is not None
    assert result.opened is True
    assert result.url == "https://gh/pr/9"
    assert "https://gh/pr/9" in notes[0][1]


@pytest.mark.parametrize(
    "status",
    ["gh_unavailable", "gh_auth_failed", "not_a_github_remote", "timeout", "gh_failed"],
)
def test_pr_failures_comment_and_do_not_raise(monkeypatch, notes, status) -> None:
    _stub(
        monkeypatch,
        push=GitOpResult(True, "pushed", ""),
        pr=GitOpResult(False, status, f"detail for {status}"),
    )
    result = maybe_open_pull_request(
        _Cfg(), _issue(), "Review", append_note=_record(notes)
    )
    assert result is not None
    assert result.opened is False
    assert result.status == status
    assert len(notes) == 1
    assert status in notes[0][1]


def test_push_failure_skips_pr_and_comments(monkeypatch, notes) -> None:
    calls = _stub(
        monkeypatch,
        push=GitOpResult(False, "auth_failed", "permission denied"),
        pr=GitOpResult(True, "created", "", url="u"),
    )
    result = maybe_open_pull_request(
        _Cfg(), _issue(), "Review", append_note=_record(notes)
    )
    assert calls == ["push"]
    assert result is not None
    assert result.opened is False
    assert result.status == "auth_failed"
    assert len(notes) == 1


def test_note_failure_does_not_strand_the_ticket(monkeypatch) -> None:
    _stub(
        monkeypatch,
        push=GitOpResult(True, "pushed", ""),
        pr=GitOpResult(True, "created", "", url="https://gh/pr/1"),
    )

    def boom(issue: Issue, heading: str, body: str) -> None:
        raise RuntimeError("trello down")

    result = maybe_open_pull_request(_Cfg(), _issue(), "Review", append_note=boom)
    assert result is not None
    assert result.opened is True


def test_branch_name_follows_the_symphony_convention(monkeypatch, notes) -> None:
    seen: dict[str, Any] = {}

    def fake_push(workflow_dir, branch, remote, *args: Any, **kwargs: Any):
        seen["branch"] = branch
        seen["remote"] = remote
        return GitOpResult(True, "pushed", "")

    def fake_pr(workflow_dir, branch, target, title, body):
        seen["target"] = target
        seen["title"] = title
        return GitOpResult(True, "created", "", url="https://gh/pr/1")

    monkeypatch.setattr(auto_pr_module.git_ops, "push_branch", fake_push)
    monkeypatch.setattr(auto_pr_module.git_ops, "create_pull_request", fake_pr)
    maybe_open_pull_request(_Cfg(), _issue(), "Review", append_note=_record(notes))
    assert seen["branch"] == "symphony/TRL-42"
    assert seen["remote"] == "origin"
    assert seen["target"] == "dev"
    assert "TRL-42" in seen["title"]


def test_doctor_rejects_auto_pr_with_auto_merge() -> None:
    from symphony.cli.doctor import check_auto_pr_conflict

    class _Agent:
        auto_merge_on_done = True

    class _Svc:
        git = GitConfig(auto_pr=AutoPrConfig(enabled=True, base="dev"))
        agent = _Agent()

    result = check_auto_pr_conflict(_Svc())
    assert result.status == "fail"
    assert "auto_merge_on_done" in result.message


def test_doctor_passes_when_auto_merge_is_off() -> None:
    from symphony.cli.doctor import check_auto_pr_conflict

    class _Agent:
        auto_merge_on_done = False

    class _Svc:
        git = GitConfig(auto_pr=AutoPrConfig(enabled=True, base="dev"))
        agent = _Agent()

    assert check_auto_pr_conflict(_Svc()).status == "pass"


def test_builder_defaults_auto_pr_base_to_the_merge_target(tmp_path: Path) -> None:
    """Switching integration strategies must not silently retarget the PR."""
    from symphony.workflow import build_service_config, load_workflow

    path = tmp_path / "WORKFLOW.md"
    path.write_text(
        "---\n"
        "tracker:\n"
        "  kind: trello\n"
        "  project_slug: abc12345\n"
        "agent:\n"
        "  kind: codex\n"
        "  auto_merge_on_done: false\n"
        "  auto_merge_target_branch: dev\n"
        "git:\n"
        "  auto_pr:\n"
        "    enabled: true\n"
        "    trigger_state: Review\n"
        "---\n\nBody.\n",
        encoding="utf-8",
    )
    cfg = build_service_config(load_workflow(path))
    assert cfg.git.auto_pr.enabled is True
    assert cfg.git.auto_pr.base == "dev"
    assert cfg.git.auto_pr.remote == "origin"
    assert cfg.git.auto_pr.trigger_state == "Review"


def test_builder_auto_pr_defaults_to_disabled(tmp_path: Path) -> None:
    from symphony.workflow import build_service_config, load_workflow

    path = tmp_path / "WORKFLOW.md"
    path.write_text(
        "---\ntracker:\n  kind: file\n---\n\nBody.\n", encoding="utf-8"
    )
    cfg = build_service_config(load_workflow(path))
    assert cfg.git.auto_pr.enabled is False
