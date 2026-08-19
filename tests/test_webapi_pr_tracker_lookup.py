"""The manual PR endpoint resolves ticket titles on any configured tracker."""

from __future__ import annotations

from typing import Any

import symphony.webapi as webapi_module
from symphony.issue import Issue


def _cfg(kind: str) -> Any:
    class _Tracker:
        pass

    class _Cfg:
        tracker = _Tracker()

    _Cfg.tracker.kind = kind
    return _Cfg()


def test_title_lookup_uses_the_configured_tracker(monkeypatch) -> None:
    """Previously hardcoded to tracker.kind == 'file', which silently
    degraded the PR title to the bare identifier on hosted trackers."""
    looked_up: list[str] = []
    closed: list[bool] = []

    class _FakeClient:
        def fetch_issue_full_by_id(self, identifier: str) -> Issue:
            looked_up.append(identifier)
            return Issue(
                id="card-1",
                identifier=identifier,
                title="Add the login form",
                description=None,
                priority=None,
                state="Review",
            )

        def close(self) -> None:
            closed.append(True)

    monkeypatch.setattr(
        webapi_module, "build_tracker_client", lambda cfg: _FakeClient()
    )
    issue = webapi_module._lookup_issue_for_pr(_cfg("trello"), "TRL-42")
    assert issue is not None
    assert issue.title == "Add the login form"
    assert looked_up == ["TRL-42"]
    assert closed == [True]


def test_lookup_failure_returns_none(monkeypatch) -> None:
    class _Boom:
        def fetch_issue_full_by_id(self, identifier: str) -> Issue:
            raise RuntimeError("tracker down")

        def close(self) -> None:
            pass

    monkeypatch.setattr(webapi_module, "build_tracker_client", lambda cfg: _Boom())
    assert webapi_module._lookup_issue_for_pr(_cfg("trello"), "TRL-42") is None
