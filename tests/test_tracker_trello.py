"""Trello REST adapter — read path, normalization, and label gating.

Driven through `httpx.MockTransport`; no network.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from symphony.errors import TrelloApiStatusError
from symphony.workflow import TrackerConfig


BASE = "https://api.trello.com"
BOARD = "abc12345"

# Mongo ObjectID whose leading 8 hex chars decode to 2021-01-01T00:00:00Z.
CARD_ID = "5fee66800000000000000001"

LISTS_PAYLOAD = [
    {"id": "list-ready", "name": "Ready"},
    {"id": "list-progress", "name": "In Progress"},
    {"id": "list-done", "name": "Done"},
]


def _card(**over: Any) -> dict[str, Any]:
    card = {
        "id": CARD_ID,
        "idShort": 42,
        "name": "Add the login form",
        "desc": "Body text.",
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
        active_states=("Ready", "In Progress"),
        terminal_states=("Done",),
        api_token="token",
        require_labels=("ai:ready",),
        identifier_prefix="TRL",
    )
    base.update(over)
    return TrackerConfig(**base)


def _handler(cards: list[dict[str, Any]], *, status: int = 200):
    def handle(request: httpx.Request) -> httpx.Response:
        if "/lists" in request.url.path:
            return httpx.Response(200, json=LISTS_PAYLOAD)
        if "/cards" in request.url.path:
            if status != 200:
                return httpx.Response(status, text="boom")
            return httpx.Response(200, json=cards)
        return httpx.Response(404, text="unexpected")

    return handle


def _client(cards: list[dict[str, Any]], *, status: int = 200, cfg=None):
    from symphony.trackers.trello import TrelloClient

    transport = httpx.MockTransport(_handler(cards, status=status))
    http = httpx.Client(transport=transport, base_url=BASE)
    return TrelloClient(cfg or _cfg(), http_client=http)


def test_card_normalizes_to_issue() -> None:
    client = _client([_card()])
    issues = client.fetch_candidate_issues()
    assert len(issues) == 1
    issue = issues[0]
    assert issue.id == CARD_ID
    assert issue.identifier == "TRL-42"
    assert issue.title == "Add the login form"
    assert issue.description == "Body text."
    assert issue.state == "Ready"
    assert issue.labels == ("ai:ready",)
    assert issue.created_at is not None
    assert issue.created_at.year == 2021
    assert issue.updated_at is not None


def test_identifier_uses_configured_prefix() -> None:
    client = _client([_card()], cfg=_cfg(identifier_prefix="OPS"))
    assert client.fetch_candidate_issues()[0].identifier == "OPS-42"


def test_card_without_required_label_is_filtered_out() -> None:
    unlabelled = _card(id="5fee66800000000000000002", idShort=43, labels=[])
    client = _client([_card(), unlabelled])
    identifiers = [i.identifier for i in client.fetch_candidate_issues()]
    assert identifiers == ["TRL-42"]


def test_empty_require_labels_disables_gating() -> None:
    unlabelled = _card(id="5fee66800000000000000002", idShort=43, labels=[])
    client = _client([_card(), unlabelled], cfg=_cfg(require_labels=()))
    assert len(client.fetch_candidate_issues()) == 2


def test_card_outside_active_states_is_filtered_out() -> None:
    done = _card(id="5fee66800000000000000003", idShort=44, idList="list-done")
    client = _client([_card(), done])
    identifiers = [i.identifier for i in client.fetch_candidate_issues()]
    assert identifiers == ["TRL-42"]


def test_colour_only_labels_are_skipped() -> None:
    card = _card(
        labels=[
            {"id": "l1", "name": "ai:ready", "color": "green"},
            {"id": "l2", "name": "", "color": "red"},
        ]
    )
    client = _client([card])
    assert client.fetch_candidate_issues()[0].labels == ("ai:ready",)


def test_labels_are_matched_case_insensitively() -> None:
    card = _card(labels=[{"id": "l1", "name": "AI:Ready", "color": "green"}])
    client = _client([card])
    assert len(client.fetch_candidate_issues()) == 1


def test_priority_and_agent_kind_from_labels() -> None:
    card = _card(
        labels=[
            {"id": "l1", "name": "ai:ready", "color": "green"},
            {"id": "l2", "name": "prio:2", "color": "yellow"},
            {"id": "l3", "name": "agent:codex", "color": "blue"},
        ]
    )
    issue = _client([card]).fetch_candidate_issues()[0]
    assert issue.priority == 2
    assert issue.agent_kind == "codex"


def test_config_block_populates_structured_fields() -> None:
    card = _card(
        desc=(
            "Body text.\n\n"
            "```yaml symphony\n"
            "blocked_by: [TRL-41]\n"
            "skills: [loops-api]\n"
            "request: onboarding-revamp\n"
            "```\n"
        )
    )
    issue = _client([card]).fetch_candidate_issues()[0]
    assert issue.description == "Body text."
    assert [b.identifier for b in issue.blocked_by] == ["TRL-41"]
    assert issue.skills == ("loops-api",)
    assert issue.request == "onboarding-revamp"


def test_failed_fetch_raises_rather_than_returning_empty() -> None:
    client = _client([], status=500)
    with pytest.raises(TrelloApiStatusError):
        client.fetch_candidate_issues()


def test_one_request_per_candidate_fetch_after_lists_cached() -> None:
    calls: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if "/lists" in request.url.path:
            return httpx.Response(200, json=LISTS_PAYLOAD)
        return httpx.Response(200, json=[_card()])

    from symphony.trackers.trello import TrelloClient

    http = httpx.Client(transport=httpx.MockTransport(handle), base_url=BASE)
    client = TrelloClient(_cfg(), http_client=http)
    client.fetch_candidate_issues()
    calls.clear()
    client.fetch_candidate_issues()
    assert [c for c in calls if "/lists" in c] == []
    assert len(calls) == 1


def test_credentials_are_sent_as_query_params() -> None:
    seen: list[httpx.URL] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        if "/lists" in request.url.path:
            return httpx.Response(200, json=LISTS_PAYLOAD)
        return httpx.Response(200, json=[_card()])

    from symphony.trackers.trello import TrelloClient

    http = httpx.Client(transport=httpx.MockTransport(handle), base_url=BASE)
    TrelloClient(_cfg(), http_client=http).fetch_candidate_issues()
    assert all(u.params.get("key") == "key" for u in seen)
    assert all(u.params.get("token") == "token" for u in seen)
