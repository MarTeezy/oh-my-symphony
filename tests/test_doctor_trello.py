"""Doctor pre-flight checks specific to the Trello tracker."""

from __future__ import annotations

from typing import Any

from symphony.cli.doctor import check_tracker, check_trello_lists
from symphony.workflow import TrackerConfig


def _cfg(**over: Any) -> TrackerConfig:
    base = dict(
        kind="trello",
        endpoint="https://api.trello.com",
        api_key="key",
        project_slug="abc12345",
        active_states=("Ready", "In Progress"),
        terminal_states=("Done",),
        api_token="token",
        require_labels=("ai:ready",),
        identifier_prefix="TRL",
    )
    base.update(over)
    return TrackerConfig(**base)


class _Svc:
    def __init__(self, tracker: TrackerConfig) -> None:
        self.tracker = tracker


def test_missing_key_fails() -> None:
    result = check_tracker(_Svc(_cfg(api_key="")))
    assert result.status == "fail"
    assert "TRELLO_API_KEY" in result.message


def test_missing_token_fails() -> None:
    result = check_tracker(_Svc(_cfg(api_token="")))
    assert result.status == "fail"
    assert "TRELLO_TOKEN" in result.message


def test_missing_board_fails() -> None:
    result = check_tracker(_Svc(_cfg(project_slug="")))
    assert result.status == "fail"
    assert "project_slug" in result.message


def test_credentials_present_passes() -> None:
    assert check_tracker(_Svc(_cfg())).status == "pass"


def test_lists_check_skipped_for_other_trackers() -> None:
    result = check_trello_lists(_Svc(_cfg(kind="file")))
    assert result.status == "pass"
    assert "skipped" in result.message


def test_lists_check_fails_when_a_state_has_no_list(monkeypatch) -> None:
    import symphony.cli.doctor as doctor_module

    class _FakeClient:
        def __init__(self, tracker) -> None:
            pass

        def board_list_names(self) -> tuple[str, ...]:
            return ("Ready", "Done")

        def close(self) -> None:
            pass

    monkeypatch.setattr(doctor_module, "TrelloClient", _FakeClient)
    result = check_trello_lists(_Svc(_cfg()))
    assert result.status == "fail"
    assert "In Progress" in result.message


def test_lists_check_fails_when_the_board_is_unreachable(monkeypatch) -> None:
    import symphony.cli.doctor as doctor_module

    class _Boom:
        def __init__(self, tracker) -> None:
            pass

        def board_list_names(self) -> tuple[str, ...]:
            raise RuntimeError("401 unauthorized")

        def close(self) -> None:
            pass

    monkeypatch.setattr(doctor_module, "TrelloClient", _Boom)
    result = check_trello_lists(_Svc(_cfg()))
    assert result.status == "fail"
    assert "401 unauthorized" in result.message


def test_lists_check_passes_when_every_state_resolves(monkeypatch) -> None:
    import symphony.cli.doctor as doctor_module

    class _FakeClient:
        def __init__(self, tracker) -> None:
            pass

        def board_list_names(self) -> tuple[str, ...]:
            return ("Ready", "In Progress", "Done")

        def close(self) -> None:
            pass

    monkeypatch.setattr(doctor_module, "TrelloClient", _FakeClient)
    assert check_trello_lists(_Svc(_cfg())).status == "pass"
