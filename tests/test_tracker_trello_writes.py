"""Trello adapter write path, id lookups, and factory registration."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from symphony.errors import TrelloListNotFound
from symphony.issue import Issue
from symphony.trackers import TrackerClient, build_tracker_client
from symphony.workflow import TrackerConfig


BASE = "https://api.trello.com"
BOARD = "abc12345"
CARD_ID = "5fee66800000000000000001"

LISTS_PAYLOAD = [
    {"id": "list-ready", "name": "Ready"},
    {"id": "list-review", "name": "Review"},
    {"id": "list-done", "name": "Done"},
]


def _card(**over: Any) -> dict[str, Any]:
    card = {
        "id": CARD_ID,
        "idShort": 42,
        "name": "Add the login form",
        "desc": "Body.",
        "dateLastActivity": "2026-08-01T10:00:00.000Z",
        "idList": "list-ready",
        "labels": [{"id": "l1", "name": "ai:ready", "color": "green"}],
    }
    card.update(over)
    return card


def _cfg(**over: Any) -> TrackerConfig:
    base = dict(
        kind="trello",
        endpoint=BASE,
        api_key="key",
        project_slug=BOARD,
        active_states=("Ready", "Review"),
        terminal_states=("Done",),
        api_token="token",
        require_labels=("ai:ready",),
        identifier_prefix="TRL",
    )
    base.update(over)
    return TrackerConfig(**base)


def _issue(state: str = "Ready") -> Issue:
    return Issue(
        id=CARD_ID,
        identifier="TRL-42",
        title="Add the login form",
        description=None,
        priority=None,
        state=state,
    )


class _Recorder:
    def __init__(self, lists: list[dict[str, Any]] | None = None) -> None:
        self.requests: list[httpx.Request] = []
        self.lists = lists if lists is not None else LISTS_PAYLOAD

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if "/lists" in path:
            return httpx.Response(200, json=self.lists)
        if "/actions/comments" in path:
            return httpx.Response(200, json={"id": "comment-1"})
        if path.startswith("/1/cards/") and request.method == "PUT":
            return httpx.Response(200, json=_card(idList="list-review"))
        if path.startswith("/1/cards/") and request.method == "GET":
            return httpx.Response(200, json=_card())
        if "/cards" in path:
            return httpx.Response(200, json=[_card()])
        return httpx.Response(404, text="unexpected")


def _client(recorder: _Recorder, cfg: TrackerConfig | None = None):
    from symphony.trackers.trello import TrelloClient

    http = httpx.Client(transport=httpx.MockTransport(recorder), base_url=BASE)
    return TrelloClient(cfg or _cfg(), http_client=http)


def test_update_state_puts_the_target_list_id() -> None:
    rec = _Recorder()
    _client(rec).update_state(_issue(), "Review")
    put = [r for r in rec.requests if r.method == "PUT"]
    assert len(put) == 1
    assert put[0].url.path == f"/1/cards/{CARD_ID}"
    assert put[0].url.params.get("idList") == "list-review"


def test_update_state_matches_list_name_case_insensitively() -> None:
    rec = _Recorder()
    _client(rec).update_state(_issue(), "review")
    put = [r for r in rec.requests if r.method == "PUT"]
    assert put[0].url.params.get("idList") == "list-review"


def test_update_state_refreshes_lists_before_failing() -> None:
    rec = _Recorder(lists=[{"id": "list-ready", "name": "Ready"}])
    client = _client(rec)
    client.fetch_candidate_issues()  # primes the cache without "Review"
    rec.lists = LISTS_PAYLOAD  # someone renames/creates the list
    client.update_state(_issue(), "Review")
    put = [r for r in rec.requests if r.method == "PUT"]
    assert put[0].url.params.get("idList") == "list-review"


def test_update_state_raises_when_list_is_genuinely_absent() -> None:
    rec = _Recorder(lists=[{"id": "list-ready", "name": "Ready"}])
    with pytest.raises(TrelloListNotFound):
        _client(rec).update_state(_issue(), "Nonexistent")


def test_append_note_posts_a_comment() -> None:
    rec = _Recorder()
    _client(rec).append_note(_issue(), "Pull request", "https://example/pr/1")
    posts = [r for r in rec.requests if "/actions/comments" in r.url.path]
    assert len(posts) == 1
    text = posts[0].url.params.get("text") or ""
    assert "Pull request" in text
    assert "https://example/pr/1" in text


def test_fetch_issues_by_states_ignores_the_label_gate() -> None:
    """State reconciliation must see every card in a lane, gated or not."""
    rec = _Recorder()
    issues = _client(rec, _cfg(require_labels=("never-applied",))).fetch_issues_by_states(
        ["Ready"]
    )
    assert [i.identifier for i in issues] == ["TRL-42"]


def test_fetch_issue_states_by_ids_returns_minimal_issues() -> None:
    rec = _Recorder()
    issues = _client(rec).fetch_issue_states_by_ids([CARD_ID])
    assert len(issues) == 1
    assert issues[0].state == "Ready"
    assert issues[0].description is None


def test_fetch_issue_full_by_id_accepts_the_human_identifier() -> None:
    rec = _Recorder()
    issue = _client(rec).fetch_issue_full_by_id("TRL-42")
    assert issue is not None
    assert issue.description == "Body."


def test_fetch_issue_full_by_id_returns_none_when_unknown() -> None:
    rec = _Recorder()
    assert _client(rec).fetch_issue_full_by_id("TRL-999") is None


def test_factory_builds_a_trello_client() -> None:
    from symphony.trackers.trello import TrelloClient

    class _Cfg:
        tracker = _cfg()

    client = build_tracker_client(_Cfg())  # type: ignore[arg-type]
    try:
        assert isinstance(client, TrelloClient)
    finally:
        client.close()


def test_client_satisfies_the_tracker_protocol() -> None:
    rec = _Recorder()
    client = _client(rec)
    assert isinstance(client, TrackerClient)
