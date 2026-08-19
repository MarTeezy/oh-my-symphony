"""Trello REST API adapter.

Unlike Linear and Jira, one request returns every open card on a board with
labels inlined, so the poll-hot path needs no pagination and issues no
per-card GETs.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

import httpx

from ..errors import (
    TrelloApiStatusError,
    TrelloUnknownPayload,
)
from ..issue import BlockerRef, Issue, coerce_priority
from ..logging import get_logger
from ..skills import normalize_skill_names
from ..workflow import TrackerConfig
from ._card_config import parse_card_config
from ._retry import send_with_retry

log = get_logger()

# `shortLink` is requested so `Issue.url` can be a real trello.com/c/ link
# rather than falling back to the opaque 24-hex id.
CARD_FIELDS = "id,idShort,name,desc,dateLastActivity,idList,labels,shortLink"

_PRIO_RE = re.compile(r"^prio:(\d+)$")
_AGENT_RE = re.compile(r"^agent:([a-z0-9_-]+)$")


def _label_names(card: dict[str, Any]) -> tuple[str, ...]:
    """Lowercased label names.

    Colour-only labels carry an empty name and are dropped — they are visual
    board decoration, never semantics.
    """
    out: list[str] = []
    for label in card.get("labels") or ():
        if not isinstance(label, dict):
            continue
        name = label.get("name")
        if isinstance(name, str) and name.strip():
            out.append(name.strip().lower())
    return tuple(out)


def _created_at_from_id(card_id: str) -> datetime | None:
    """Trello ids are Mongo ObjectIDs; the leading 4 bytes are a unix time."""
    if len(card_id) < 8:
        return None
    try:
        seconds = int(card_id[:8], 16)
    except ValueError:
        return None
    return datetime.fromtimestamp(seconds, tz=timezone.utc)


def _parse_iso8601(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _blockers(raw: Any) -> tuple[BlockerRef, ...]:
    if not isinstance(raw, list):
        return ()
    out: list[BlockerRef] = []
    for item in raw:
        if isinstance(item, str) and item.strip():
            out.append(BlockerRef(id=None, identifier=item.strip(), state=None))
    return tuple(out)


def _normalize_card(
    card: dict[str, Any],
    *,
    lists_by_id: dict[str, str],
    prefix: str,
    minimal: bool = False,
) -> Issue:
    card_id = str(card.get("id") or "")
    identifier = f"{prefix}-{card.get('idShort')}"
    state = lists_by_id.get(str(card.get("idList") or ""), "")
    title = str(card.get("name") or "")
    updated = _parse_iso8601(card.get("dateLastActivity"))
    if minimal:
        return Issue(
            id=card_id,
            identifier=identifier,
            title=title,
            description=None,
            priority=None,
            state=state,
            updated_at=updated,
        )

    labels = _label_names(card)
    priority: int | None = None
    agent_kind: str | None = None
    for label in labels:
        prio_match = _PRIO_RE.match(label)
        if prio_match is not None:
            priority = coerce_priority(int(prio_match.group(1)))
        agent_match = _AGENT_RE.match(label)
        if agent_match is not None:
            agent_kind = agent_match.group(1)

    description, block = parse_card_config(card.get("desc"))
    request_raw = block.get("request")
    return Issue(
        id=card_id,
        identifier=identifier,
        title=title,
        description=description or None,
        priority=priority,
        state=state,
        url=f"https://trello.com/c/{card.get('shortLink') or card_id}",
        labels=labels,
        blocked_by=_blockers(block.get("blocked_by")),
        created_at=_created_at_from_id(card_id),
        updated_at=updated,
        agent_kind=agent_kind,
        skills=normalize_skill_names(block.get("skills")),
        request=str(request_raw).strip() if request_raw else None,
    )


class TrelloClient:
    """Trello adapter exposing the TrackerClient operations.

    All methods are synchronous; the orchestrator runs them in an executor
    so the asyncio event loop is not blocked.
    """

    def __init__(
        self, tracker: TrackerConfig, http_client: httpx.Client | None = None
    ) -> None:
        self._tracker = tracker
        self._board = tracker.project_slug
        self._prefix = tracker.identifier_prefix or "TRL"
        self._require = tuple(name.lower() for name in tracker.require_labels)
        self._owns_client = http_client is None
        self._lists_by_id: dict[str, str] | None = None
        if http_client is None:
            self._client = httpx.Client(
                base_url=(tracker.endpoint or "https://api.trello.com").rstrip("/"),
                timeout=tracker.network_timeout_seconds,
            )
        else:
            self._client = http_client

    # ---- transport -----------------------------------------------------

    def _auth_params(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        params = {"key": self._tracker.api_key, "token": self._tracker.api_token}
        if extra:
            params.update(extra)
        return params

    def _request(
        self, method: str, path: str, *, params: dict[str, str] | None = None
    ) -> Any:
        """Issue one authenticated call and return decoded JSON.

        Raises on any non-2xx. Returning an empty list on failure would be
        indistinguishable from an emptied board and would drive state
        reconciliation and the archive sweep (spec N2).
        """
        response = send_with_retry(
            lambda: self._client.request(
                method, path, params=self._auth_params(params)
            )
        )
        if response.status_code >= 400:
            raise TrelloApiStatusError(
                "trello request failed",
                status=response.status_code,
                path=path,
                body=response.text[:200],
            )
        try:
            return response.json()
        except ValueError as exc:
            raise TrelloUnknownPayload(
                "trello response was not JSON", path=path, error=str(exc)
            ) from exc

    def _lists(self, *, refresh: bool = False) -> dict[str, str]:
        """``listId -> list name``, cached for the life of the client."""
        if self._lists_by_id is None or refresh:
            payload = self._request("GET", f"/1/boards/{self._board}/lists")
            if not isinstance(payload, list):
                raise TrelloUnknownPayload("board lists payload was not a list")
            self._lists_by_id = {
                str(item.get("id")): str(item.get("name") or "")
                for item in payload
                if isinstance(item, dict) and item.get("id")
            }
        return self._lists_by_id

    def _open_cards(self) -> list[dict[str, Any]]:
        payload = self._request(
            "GET",
            f"/1/boards/{self._board}/cards",
            params={"filter": "open", "fields": CARD_FIELDS},
        )
        if not isinstance(payload, list):
            raise TrelloUnknownPayload("board cards payload was not a list")
        return [c for c in payload if isinstance(c, dict)]

    # ---- reads ---------------------------------------------------------

    def _eligible(self, card: dict[str, Any]) -> bool:
        if not self._require:
            return True
        return set(self._require).issubset(set(_label_names(card)))

    def fetch_candidate_issues(self) -> list[Issue]:
        lists_by_id = self._lists()
        active = {s.strip().lower() for s in self._tracker.active_states}
        out: list[Issue] = []
        for card in self._open_cards():
            state = lists_by_id.get(str(card.get("idList") or ""), "")
            if state.strip().lower() not in active:
                continue
            if not self._eligible(card):
                continue
            out.append(
                _normalize_card(card, lists_by_id=lists_by_id, prefix=self._prefix)
            )
        return out

    def close(self) -> None:
        if self._owns_client:
            self._client.close()
