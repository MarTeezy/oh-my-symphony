"""A successful dispatch posts one milestone note carrying the branch name.

Every other note the orchestrator emits is an exception event (Escalation,
Conflict, Merge Gate Failed, ...), so a ticket that runs cleanly would
otherwise produce no card comments at all.
"""

from __future__ import annotations

import pytest

import symphony.orchestrator.core as core_module
from symphony.orchestrator.core import Orchestrator

from .test_orchestrator_dispatch import _issue, _make_config, _orch


class _NullTracker:
    """Stands in for every tracker call the tick makes outside the selection
    loop, so the test never touches the network (spec N6)."""

    def fetch_candidate_issues(self):
        return []

    def fetch_issues_by_states(self, state_names):
        return []

    def fetch_issue_states_by_ids(self, ids):
        return []

    def fetch_issue_full_by_id(self, issue_id):
        return None

    def update_state(self, issue, target_state):
        return None

    def append_note(self, issue, heading, body):
        return None

    def close(self):
        return None


async def _run_dispatch_cycle(
    monkeypatch,
    *,
    started: bool,
    notes: list[tuple[str, str, str]] | None,
    raise_on_note: bool = False,
) -> None:
    cfg = _make_config(
        tracker_kind="trello",
        active_states=("Todo", "In Progress"),
        auto_triage_actionable_todo=False,
    )
    issue = _issue("TRL-42", state="In Progress")
    orch = _orch()
    monkeypatch.setattr(orch._workflow_state, "reload", lambda: (cfg, None))
    monkeypatch.setattr(core_module, "build_tracker_client", lambda _cfg: _NullTracker())

    async def _fetch(_cfg):
        return [issue]

    async def _archive(_cfg):
        return None

    def _dispatch(_issue, _cfg, *, attempt, attempt_kind=None):
        return started

    def _append(_cfg, _issue, heading, body):
        if raise_on_note:
            raise RuntimeError("trello down")
        if notes is not None:
            notes.append((_issue.identifier, heading, body))

    monkeypatch.setattr(orch, "_fetch_candidates", _fetch)
    monkeypatch.setattr(orch, "_archive_sweep", _archive)
    monkeypatch.setattr(orch, "_dispatch", _dispatch)
    monkeypatch.setattr(
        Orchestrator, "_tracker_call_append_note", staticmethod(_append)
    )

    await orch._on_tick()


@pytest.mark.asyncio
async def test_successful_dispatch_appends_a_note_with_the_branch(monkeypatch) -> None:
    notes: list[tuple[str, str, str]] = []
    await _run_dispatch_cycle(monkeypatch, started=True, notes=notes)
    assert len(notes) == 1
    _identifier, heading, body = notes[0]
    assert heading == "Dispatched"
    assert "symphony/TRL-42" in body


@pytest.mark.asyncio
async def test_refused_dispatch_appends_no_note(monkeypatch) -> None:
    notes: list[tuple[str, str, str]] = []
    await _run_dispatch_cycle(monkeypatch, started=False, notes=notes)
    assert notes == []


@pytest.mark.asyncio
async def test_note_failure_does_not_abort_the_dispatch_loop(monkeypatch) -> None:
    """A Trello outage must not turn a started run into a failed cycle."""
    await _run_dispatch_cycle(
        monkeypatch, started=True, notes=None, raise_on_note=True
    )
