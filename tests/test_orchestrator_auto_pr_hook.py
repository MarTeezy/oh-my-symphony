"""The auto-PR hook fires from the single state-transition funnel."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

import symphony.orchestrator.core as core_module
from symphony.issue import Issue
from symphony.orchestrator.core import Orchestrator
from symphony.workflow.state import WorkflowState


class _Cfg:
    """Only the attributes `_tracker_call_update_state` actually reads."""

    workflow_path = Path("/repo/WORKFLOW.md")


def _issue() -> Issue:
    return Issue(
        id="card-1",
        identifier="TRL-42",
        title="Add the login form",
        description=None,
        priority=None,
        state="In Progress",
    )


def _run_transition(monkeypatch, *, write_ok: bool) -> None:
    """Drive one `_tracker_call_update_state` with the tracker stubbed out."""
    closed: list[bool] = []

    class _FakeClient:
        def update_state(self, issue: Issue, target_state: str) -> None:
            if not write_ok:
                raise RuntimeError("tracker write failed")

        def close(self) -> None:
            closed.append(True)

    monkeypatch.setattr(core_module, "build_tracker_client", lambda cfg: _FakeClient())
    monkeypatch.setattr(
        core_module, "_notify_state_transition", lambda cfg, issue, target, pr_url="": None
    )
    orch = Orchestrator(WorkflowState(Path("/tmp/no.md")))
    monkeypatch.setattr(
        Orchestrator,
        "_record_stats_transition",
        lambda self, identifier, from_state, to_state: None,
    )
    try:
        orch._tracker_call_update_state(_Cfg(), _issue(), "Review")  # type: ignore[arg-type]
    finally:
        assert closed == [True]


def test_update_state_invokes_auto_pr_after_a_successful_write(monkeypatch) -> None:
    seen: dict[str, Any] = {}

    def fake_maybe(cfg, issue, target_state, *, append_note):
        seen["target"] = target_state
        seen["identifier"] = issue.identifier
        return None

    monkeypatch.setattr(core_module, "maybe_open_pull_request", fake_maybe)
    _run_transition(monkeypatch, write_ok=True)
    assert seen["target"] == "Review"
    assert seen["identifier"] == "TRL-42"


def test_auto_pr_is_skipped_when_the_tracker_write_raises(monkeypatch) -> None:
    called: list[str] = []

    def fake_maybe(cfg, issue, target_state, *, append_note):
        called.append(target_state)
        return None

    monkeypatch.setattr(core_module, "maybe_open_pull_request", fake_maybe)
    with pytest.raises(RuntimeError):
        _run_transition(monkeypatch, write_ok=False)
    assert called == []


def test_auto_pr_failure_does_not_break_the_transition(monkeypatch) -> None:
    def boom(cfg, issue, target_state, *, append_note):
        raise RuntimeError("gh exploded")

    monkeypatch.setattr(core_module, "maybe_open_pull_request", boom)
    _run_transition(monkeypatch, write_ok=True)  # must not raise


def test_append_note_callback_reaches_the_tracker(monkeypatch) -> None:
    """The hook writes back through the orchestrator's own note path, so a
    PR URL lands on the ticket rather than only in the logs."""
    notes: list[tuple[str, str]] = []

    def fake_maybe(cfg, issue, target_state, *, append_note):
        append_note(issue, "Pull request", "https://gh/pr/1")
        return None

    monkeypatch.setattr(core_module, "maybe_open_pull_request", fake_maybe)
    monkeypatch.setattr(
        Orchestrator,
        "_tracker_call_append_note",
        staticmethod(
            lambda cfg, issue, heading, body: notes.append((heading, body))
        ),
    )
    _run_transition(monkeypatch, write_ok=True)
    assert notes == [("Pull request", "https://gh/pr/1")]


def test_notification_carries_the_fresh_pr_url(monkeypatch) -> None:
    """Auto-PR runs before the notification so a trigger-state ping can
    link the PR it just opened."""
    from symphony.auto_pr import AutoPrOutcome

    seen: dict[str, Any] = {}

    def fake_maybe(cfg, issue, target_state, *, append_note):
        return AutoPrOutcome(opened=True, status="opened", url="https://gh/pr/7")

    def fake_notify(cfg, issue, target, pr_url=""):
        seen["pr_url"] = pr_url

    monkeypatch.setattr(core_module, "maybe_open_pull_request", fake_maybe)
    monkeypatch.setattr(core_module, "_notify_state_transition", fake_notify)
    orch = Orchestrator(WorkflowState(Path("/tmp/no.md")))
    monkeypatch.setattr(
        core_module, "build_tracker_client",
        lambda cfg: type("C", (), {"update_state": lambda self, i, t: None,
                                   "close": lambda self: None})(),
    )
    monkeypatch.setattr(
        Orchestrator, "_record_stats_transition",
        lambda self, identifier, from_state, to_state: None,
    )
    orch._tracker_call_update_state(_Cfg(), _issue(), "Review")  # type: ignore[arg-type]
    assert seen["pr_url"] == "https://gh/pr/7"
