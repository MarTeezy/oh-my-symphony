# Trello Board Orchestration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Run Symphony's existing worktree orchestration against a Trello board as the board of record, dispatching cards labelled `ai:ready` and opening a pull request when a ticket reaches a configured lane.

**Architecture:** A new `tracker.kind: trello` adapter implements the existing seven-method `TrackerClient` protocol alongside `file`/`linear`/`jira`, so the orchestrator, scheduler, and workspace machinery apply unchanged. Two small additions surround it: a shared `tracker.require_labels` dispatch gate honoured by the Trello adapter, and a new `auto_pr` module invoked from the single existing state-transition funnel.

**Tech Stack:** Python 3.12, `httpx` (sync client), `PyYAML`, `pytest` + `pytest-asyncio`, `httpx.MockTransport` for network-free tests, `gh` CLI for PR creation.

**Spec:** `docs/spec/trello-orchestration/requirements.md` and `docs/spec/trello-orchestration/design.md`

## Global Constraints

- Python `>=3.12`. Every new module starts with `from __future__ import annotations`.
- Every new `TrackerConfig` / `ServiceConfig` field MUST have a default. Existing positional callers must stay source-compatible (`N5`).
- Tests run with no network access. Use `httpx.MockTransport`, as `tests/test_tracker_jira.py` already does (`N6`).
- A failed tracker fetch MUST raise, never return `[]` (`N2`).
- Ruff lint gate is `select = ["E4", "E7", "E9", "F"]`; pyright `basic` mode covers `src` only.
- Existing error classes subclass `SymphonyError`, set a `code` class attribute, and accept `**context` kwargs.
- `symphony.issue.normalize_labels` lowercases every label. All label comparisons are lowercase.
- Ticket branches are named `symphony/<identifier>` by `scripts/symphony-setup-worktree.sh`.
- Run the full suite with `python -m pytest` from the repo root.

---

### Task 1: Config foundations — errors, `TrackerConfig` fields, env constants

**Files:**
- Modify: `src/symphony/errors.py` (append after `JiraTransitionNotFound`, ~line 89)
- Modify: `src/symphony/workflow/config.py:53-81` (`TrackerConfig`)
- Modify: `src/symphony/workflow/constants.py` (near `JIRA_API_TOKEN_ENV`, line 19)
- Modify: `src/symphony/workflow/builder.py:155-245`
- Modify: `.env.example`
- Test: `tests/test_workflow_trello_config.py`

**Interfaces:**
- Consumes: nothing (first task).
- Produces: `TrackerConfig.api_token: str`, `TrackerConfig.require_labels: tuple[str, ...]`, `TrackerConfig.identifier_prefix: str`; error classes `TrelloApiStatusError`, `TrelloApiRequestError`, `TrelloUnknownPayload`, `TrelloListNotFound`; constants `TRELLO_API_KEY_ENV = "TRELLO_API_KEY"`, `TRELLO_TOKEN_ENV = "TRELLO_TOKEN"`, `TRELLO_DEFAULT_ENDPOINT = "https://api.trello.com"`.

- [ ] **Step 1: Write the failing test**

Create `tests/test_workflow_trello_config.py`:

```python
"""Trello tracker config parsing — fields, env indirection, defaults."""

from __future__ import annotations

from pathlib import Path

import pytest

from symphony.workflow import TrackerConfig
from symphony.workflow.builder import build_service_config


def _workflow_text(extra: str = "") -> str:
    return f"""
tracker:
  kind: trello
  project_slug: abc12345
  active_states: ["Ready", "In Progress"]
  terminal_states: ["Done"]
{extra}
workspace:
  root: ~/symphony_workspaces
"""


def _build(tmp_path: Path, extra: str = ""):
    path = tmp_path / "WORKFLOW.md"
    path.write_text(_workflow_text(extra), encoding="utf-8")
    return build_service_config(path)


def test_defaults_when_fields_absent(tmp_path: Path) -> None:
    cfg = _build(tmp_path)
    assert cfg.tracker.kind == "trello"
    assert cfg.tracker.require_labels == ()
    assert cfg.tracker.identifier_prefix == "TRL"
    assert cfg.tracker.endpoint == "https://api.trello.com"


def test_require_labels_and_prefix_parse(tmp_path: Path) -> None:
    cfg = _build(
        tmp_path,
        '  require_labels: ["ai:ready"]\n  identifier_prefix: OPS\n',
    )
    assert cfg.tracker.require_labels == ("ai:ready",)
    assert cfg.tracker.identifier_prefix == "OPS"


def test_require_labels_lowercased(tmp_path: Path) -> None:
    cfg = _build(tmp_path, '  require_labels: ["AI:Ready"]\n')
    assert cfg.tracker.require_labels == ("ai:ready",)


def test_credentials_resolve_from_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TRELLO_API_KEY", "key-from-env")
    monkeypatch.setenv("TRELLO_TOKEN", "token-from-env")
    cfg = _build(tmp_path)
    assert cfg.tracker.api_key == "key-from-env"
    assert cfg.tracker.api_token == "token-from-env"


def test_tracker_config_stays_positionally_compatible() -> None:
    cfg = TrackerConfig(
        "file", "", "", "slug", ("Ready",), ("Done",)
    )
    assert cfg.api_token == ""
    assert cfg.require_labels == ()
    assert cfg.identifier_prefix == "TRL"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_workflow_trello_config.py -v`
Expected: FAIL with `AttributeError: 'TrackerConfig' object has no attribute 'require_labels'`

- [ ] **Step 3: Add the error classes**

Append to `src/symphony/errors.py` after `class JiraTransitionNotFound`:

```python
class TrelloApiRequestError(SymphonyError):
    code = "trello_api_request_error"


class TrelloApiStatusError(SymphonyError):
    code = "trello_api_status_error"


class TrelloUnknownPayload(SymphonyError):
    code = "trello_unknown_payload"


class TrelloListNotFound(SymphonyError):
    code = "trello_list_not_found"
```

- [ ] **Step 4: Add the env constants**

In `src/symphony/workflow/constants.py`, beside `JIRA_API_TOKEN_ENV`:

```python
TRELLO_API_KEY_ENV = "TRELLO_API_KEY"
TRELLO_TOKEN_ENV = "TRELLO_TOKEN"
TRELLO_DEFAULT_ENDPOINT = "https://api.trello.com"
```

- [ ] **Step 5: Add the `TrackerConfig` fields**

In `src/symphony/workflow/config.py`, append to `TrackerConfig` after `network_timeout_seconds` (line 81) so positional construction is unaffected:

```python
    # tracker.kind=trello: the Trello token, paired with `api_key` (the
    # Trello key) as query parameters on every request. Other adapters
    # ignore this field.
    api_token: str = ""
    # Labels a card must carry to be dispatch-eligible, lowercased. Empty
    # disables gating. Honoured by the Trello adapter only (see
    # docs/spec/trello-orchestration/roadmap.md).
    require_labels: tuple[str, ...] = ()
    # tracker.kind=trello: the `{prefix}` in `{prefix}-{idShort}` identifiers.
    # Explicit rather than derived from the board name — a board rename would
    # otherwise change every identifier, and identifiers key workspace
    # directories and git branch names.
    identifier_prefix: str = "TRL"
```

- [ ] **Step 6: Parse the fields in the builder**

In `src/symphony/workflow/builder.py`, add `TRELLO_API_KEY_ENV`, `TRELLO_TOKEN_ENV`, and `TRELLO_DEFAULT_ENDPOINT` to the existing constants import block (~line 99), then extend the credential resolution near line 163:

```python
    if raw_api_key is None and tracker_kind == "trello":
        raw_api_key = "$" + TRELLO_API_KEY_ENV
    tracker_api_key = _as_str(resolve_var_indirection(raw_api_key))

    raw_api_token = tracker_raw.get("api_token")
    if raw_api_token is None and tracker_kind == "trello":
        raw_api_token = "$" + TRELLO_TOKEN_ENV
    tracker_api_token = _as_str(resolve_var_indirection(raw_api_token))
```

Extend the endpoint default at line 159 so `trello` gets one like `linear` does:

```python
    if tracker_kind == "linear":
        endpoint_default = LINEAR_DEFAULT_ENDPOINT
    elif tracker_kind == "trello":
        endpoint_default = TRELLO_DEFAULT_ENDPOINT
    else:
        endpoint_default = _as_str(tracker_raw.get("endpoint"))
```

Before the `TrackerConfig(...)` call at line 227:

```python
    identifier_prefix_raw = tracker_raw.get("identifier_prefix")
    identifier_prefix = (
        identifier_prefix_raw.strip()
        if isinstance(identifier_prefix_raw, str) and identifier_prefix_raw.strip()
        else "TRL"
    )
    require_labels = tuple(
        label.strip().lower()
        for label in _as_str_list(tracker_raw.get("require_labels"), ())
        if label.strip()
    )
```

Then add three keyword arguments to the `TrackerConfig(...)` call:

```python
        api_token=tracker_api_token,
        require_labels=require_labels,
        identifier_prefix=identifier_prefix,
```

- [ ] **Step 7: Run tests to verify they pass**

Run: `python -m pytest tests/test_workflow_trello_config.py -v`
Expected: PASS (5 tests)

- [ ] **Step 8: Verify no existing config test regressed**

Run: `python -m pytest tests/ -k "workflow or config" -q`
Expected: PASS, no new failures

- [ ] **Step 9: Document the credentials in `.env.example`**

Append after the `LINEAR_API_KEY=` block:

```sh
# Required ONLY when WORKFLOW.md sets `tracker.kind: trello`. Both are needed:
# the key identifies the application, the token authorizes it against your
# boards. Generate a key at https://trello.com/power-ups/admin and a token
# from that key's "Token" link.
TRELLO_API_KEY=
TRELLO_TOKEN=
```

- [ ] **Step 10: Commit**

```bash
git add src/symphony/errors.py src/symphony/workflow/config.py \
        src/symphony/workflow/constants.py src/symphony/workflow/builder.py \
        .env.example tests/test_workflow_trello_config.py
git commit -m "feat(trello): add tracker config fields, error types, and env constants"
```

---

### Task 2: Card description config block parser

**Files:**
- Create: `src/symphony/trackers/_card_config.py`
- Test: `tests/test_trello_card_config.py`

**Interfaces:**
- Consumes: nothing from Task 1.
- Produces: `parse_card_config(desc: str | None) -> tuple[str, dict[str, Any]]` — returns `(description_without_block, config_mapping)`. On a malformed block the raw text is left in the description and `{}` is returned.

This is its own module because the parser is pure text handling with no HTTP, so it tests instantly and the adapter stays focused.

- [ ] **Step 1: Write the failing test**

Create `tests/test_trello_card_config.py`:

```python
"""Fenced `yaml symphony` config block extraction from a Trello card body."""

from __future__ import annotations

from symphony.trackers._card_config import parse_card_config


def test_absent_block_returns_description_unchanged() -> None:
    desc, cfg = parse_card_config("Just a plain task body.")
    assert desc == "Just a plain task body."
    assert cfg == {}


def test_none_description() -> None:
    desc, cfg = parse_card_config(None)
    assert desc == ""
    assert cfg == {}


def test_block_is_extracted_and_stripped() -> None:
    body = (
        "Add the login form.\n"
        "\n"
        "```yaml symphony\n"
        "blocked_by: [TRL-41]\n"
        "skills: [loops-api]\n"
        "request: onboarding-revamp\n"
        "```\n"
        "\n"
        "Trailing note.\n"
    )
    desc, cfg = parse_card_config(body)
    assert "```" not in desc
    assert "Add the login form." in desc
    assert "Trailing note." in desc
    assert cfg == {
        "blocked_by": ["TRL-41"],
        "skills": ["loops-api"],
        "request": "onboarding-revamp",
    }


def test_malformed_yaml_leaves_text_and_returns_empty() -> None:
    body = "Task.\n\n```yaml symphony\nblocked_by: [unclosed\n```\n"
    desc, cfg = parse_card_config(body)
    assert cfg == {}
    assert "unclosed" in desc


def test_non_mapping_block_returns_empty() -> None:
    body = "Task.\n\n```yaml symphony\n- just\n- a\n- list\n```\n"
    desc, cfg = parse_card_config(body)
    assert cfg == {}


def test_only_the_first_block_is_consumed() -> None:
    body = (
        "```yaml symphony\nrequest: first\n```\n"
        "```yaml symphony\nrequest: second\n```\n"
    )
    desc, cfg = parse_card_config(body)
    assert cfg == {"request": "first"}
    assert "second" in desc


def test_crlf_line_endings() -> None:
    body = "Task.\r\n\r\n```yaml symphony\r\nrequest: r1\r\n```\r\n"
    _desc, cfg = parse_card_config(body)
    assert cfg == {"request": "r1"}
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_trello_card_config.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'symphony.trackers._card_config'`

- [ ] **Step 3: Write the implementation**

Create `src/symphony/trackers/_card_config.py`:

```python
"""Fenced ``yaml symphony`` config block parsing for card-style trackers.

Trello has no field for `blocked_by`, `skills`, or `request`, so they ride in
an optional fenced block in the card description. Kept separate from the
adapter because this is pure text handling: no HTTP, no config, instant tests.
"""

from __future__ import annotations

import re
from typing import Any

import yaml

from ..logging import get_logger

log = get_logger()

# Opening fence must carry the `symphony` info string so an ordinary yaml
# snippet in a card body is never swallowed as configuration.
_BLOCK_RE = re.compile(
    r"^[ \t]*```[ \t]*yaml[ \t]+symphony[ \t]*\r?\n"
    r"(?P<body>.*?)"
    r"^[ \t]*```[ \t]*$\r?\n?",
    re.DOTALL | re.MULTILINE,
)


def parse_card_config(desc: str | None) -> tuple[str, dict[str, Any]]:
    """Split a card body into ``(description, config)``.

    Only the first block is consumed. A malformed or non-mapping block is
    left in the description untouched and yields an empty config, so a typo
    degrades to "no metadata" rather than losing the task body.
    """
    if not desc:
        return "", {}
    match = _BLOCK_RE.search(desc)
    if match is None:
        return desc, {}
    try:
        loaded = yaml.safe_load(match.group("body"))
    except yaml.YAMLError as exc:
        log.warning("trello_card_config_unparseable", error=str(exc))
        return desc, {}
    if not isinstance(loaded, dict):
        return desc, {}
    stripped = desc[: match.start()] + desc[match.end() :]
    return stripped.strip(), loaded
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_trello_card_config.py -v`
Expected: PASS (7 tests)

- [ ] **Step 5: Commit**

```bash
git add src/symphony/trackers/_card_config.py tests/test_trello_card_config.py
git commit -m "feat(trello): parse fenced yaml symphony config block from card bodies"
```

---

### Task 3: `TrelloClient` read path — normalization, label gate, candidate fetch

**Files:**
- Create: `src/symphony/trackers/trello.py`
- Test: `tests/test_tracker_trello.py`

**Interfaces:**
- Consumes: `TrackerConfig.{api_key,api_token,require_labels,identifier_prefix,project_slug,endpoint,active_states,network_timeout_seconds}` (Task 1); `parse_card_config` (Task 2); `TrelloApiStatusError`, `TrelloUnknownPayload` (Task 1).
- Produces: `TrelloClient(tracker: TrackerConfig, http_client: httpx.Client | None = None)`; `TrelloClient.fetch_candidate_issues() -> list[Issue]`; `TrelloClient.close() -> None`; module-level `_normalize_card(card, *, lists_by_id, prefix, minimal=False) -> Issue` and `_label_names(card) -> tuple[str, ...]`.

- [ ] **Step 1: Write the failing test**

Create `tests/test_tracker_trello.py`:

```python
"""Trello REST adapter — read path, normalization, and label gating.

Driven through `httpx.MockTransport`; no network.
"""

from __future__ import annotations

import json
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_tracker_trello.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'symphony.trackers.trello'`

- [ ] **Step 3: Write the implementation**

Create `src/symphony/trackers/trello.py`:

```python
"""Trello REST API adapter.

Unlike Linear and Jira, one request returns every open card on a board with
labels inlined, so the poll-hot path needs no pagination and issues no
per-card GETs.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Iterable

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
    """Lowercased label names. Colour-only labels carry an empty name and
    are dropped — they are visual board decoration, never semantics."""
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
        self._require = tuple(l.lower() for l in tracker.require_labels)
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
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_tracker_trello.py -v`
Expected: PASS (12 tests)

- [ ] **Step 5: Verify `normalize_skill_names` accepts a list**

Run: `python -c "from symphony.skills import normalize_skill_names; print(normalize_skill_names(['loops-api']))"`
Expected: `('loops-api',)`. If the signature differs, adjust the `skills=` argument in `_normalize_card` and re-run Step 4.

- [ ] **Step 6: Commit**

```bash
git add src/symphony/trackers/trello.py tests/test_tracker_trello.py
git commit -m "feat(trello): add read path with label gating and card normalization"
```

---

### Task 4: `TrelloClient` write path, remaining protocol methods, factory registration

**Files:**
- Modify: `src/symphony/trackers/trello.py`
- Modify: `src/symphony/trackers/__init__.py:53-68`
- Test: `tests/test_tracker_trello_writes.py`

**Interfaces:**
- Consumes: `TrelloClient` and `_normalize_card` (Task 3); `TrelloListNotFound` (Task 1).
- Produces: `TrelloClient.fetch_issues_by_states`, `.fetch_issue_states_by_ids`, `.fetch_issue_full_by_id`, `.update_state`, `.append_note`; `build_tracker_client` returns a `TrelloClient` for `kind == "trello"`.

- [ ] **Step 1: Write the failing test**

Create `tests/test_tracker_trello_writes.py`:

```python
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
    issues = _client(rec).fetch_issues_by_states(["Ready"])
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
    from symphony.workflow.config import ServiceConfig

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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_tracker_trello_writes.py -v`
Expected: FAIL with `AttributeError: 'TrelloClient' object has no attribute 'update_state'`

- [ ] **Step 3: Add the remaining methods**

Add `TrelloListNotFound` to the `..errors` import in `src/symphony/trackers/trello.py`, then append these methods to `TrelloClient` (before `close`):

```python
    def _list_id_for_state(self, state: str) -> str:
        """Resolve a state name to a Trello list id, refreshing once on a
        miss so a renamed or newly created list self-heals."""
        wanted = state.strip().lower()
        for refresh in (False, True):
            for list_id, name in self._lists(refresh=refresh).items():
                if name.strip().lower() == wanted:
                    return list_id
        raise TrelloListNotFound(
            "no Trello list matches the target state",
            state=state,
            board=self._board,
        )

    def fetch_issues_by_states(self, state_names: Iterable[str]) -> list[Issue]:
        """Cards in the named lanes, ignoring `require_labels`.

        Reconciliation must observe every card in a lane; applying the
        dispatch gate here would make un-labelled tickets look absent.
        """
        wanted = {s.strip().lower() for s in state_names if s}
        if not wanted:
            return []
        lists_by_id = self._lists()
        out: list[Issue] = []
        for card in self._open_cards():
            state = lists_by_id.get(str(card.get("idList") or ""), "")
            if state.strip().lower() in wanted:
                out.append(
                    _normalize_card(
                        card, lists_by_id=lists_by_id, prefix=self._prefix, minimal=True
                    )
                )
        return out

    def fetch_issue_states_by_ids(self, ids: Iterable[str]) -> list[Issue]:
        wanted = {str(i) for i in ids if i}
        if not wanted:
            return []
        lists_by_id = self._lists()
        out: list[Issue] = []
        for card in self._open_cards():
            identifier = f"{self._prefix}-{card.get('idShort')}"
            if str(card.get("id")) in wanted or identifier in wanted:
                out.append(
                    _normalize_card(
                        card, lists_by_id=lists_by_id, prefix=self._prefix, minimal=True
                    )
                )
        return out

    def fetch_issue_full_by_id(self, issue_id: str) -> Issue | None:
        if not issue_id:
            return None
        lists_by_id = self._lists()
        for card in self._open_cards():
            identifier = f"{self._prefix}-{card.get('idShort')}"
            if str(card.get("id")) == issue_id or identifier == issue_id:
                return _normalize_card(
                    card, lists_by_id=lists_by_id, prefix=self._prefix
                )
        return None

    def update_state(self, issue: Issue, target_state: str) -> None:
        self._request(
            "PUT",
            f"/1/cards/{issue.id}",
            params={"idList": self._list_id_for_state(target_state)},
        )

    def append_note(self, issue: Issue, heading: str, body: str) -> None:
        text = f"**{heading}**\n\n{body}" if heading else body
        self._request(
            "POST",
            f"/1/cards/{issue.id}/actions/comments",
            params={"text": text},
        )
```

- [ ] **Step 4: Register the adapter in the factory**

In `src/symphony/trackers/__init__.py`, inside `build_tracker_client` before the `raise`:

```python
    if kind == "trello":
        from .trello import TrelloClient

        return TrelloClient(cfg.tracker)
```

Also add `symphony.trackers.trello -> TrelloClient  (Trello REST API)` to the module docstring's adapter list.

- [ ] **Step 5: Run tests to verify they pass**

Run: `python -m pytest tests/test_tracker_trello_writes.py -v`
Expected: PASS (11 tests)

- [ ] **Step 6: Run the whole tracker suite**

Run: `python -m pytest tests/ -k tracker -q`
Expected: PASS, no regressions in the file/linear/jira suites

- [ ] **Step 7: Commit**

```bash
git add src/symphony/trackers/trello.py src/symphony/trackers/__init__.py \
        tests/test_tracker_trello_writes.py
git commit -m "feat(trello): add write path, id lookups, and factory registration"
```

---

### Task 5: Doctor checks for the Trello tracker

**Files:**
- Modify: `src/symphony/cli/doctor.py:808-842` (`check_tracker`), `:1022-1046` (`run_checks`)
- Test: `tests/test_doctor_trello.py`

**Interfaces:**
- Consumes: `TrackerConfig` fields (Task 1); `TrelloClient` (Tasks 3-4).
- Produces: `check_trello_lists(cfg: ServiceConfig) -> CheckResult` registered in `run_checks`; a `trello` branch inside `check_tracker`.

- [ ] **Step 1: Write the failing test**

Create `tests/test_doctor_trello.py`:

```python
"""Doctor pre-flight checks specific to the Trello tracker."""

from __future__ import annotations

from typing import Any

import pytest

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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_doctor_trello.py -v`
Expected: FAIL with `ImportError: cannot import name 'check_trello_lists'`

- [ ] **Step 3: Expose list names on the client**

Add to `TrelloClient` in `src/symphony/trackers/trello.py`, after `_list_id_for_state`:

```python
    def board_list_names(self) -> tuple[str, ...]:
        """Every list name on the board — used by `symphony doctor` to prove
        each configured state has somewhere to land."""
        return tuple(self._lists(refresh=True).values())
```

- [ ] **Step 4: Add the doctor branches**

In `src/symphony/cli/doctor.py`, add the import near the existing `from ..trackers.file import FileBoardTracker` (line 50):

```python
from ..trackers.trello import TrelloClient
```

Insert into `check_tracker` immediately before the final `return` (line 842):

```python
    if tracker.kind == "trello":
        if not tracker.api_key:
            return CheckResult(
                "tracker.api_key",
                "fail",
                "trello tracker requires api_key (set $TRELLO_API_KEY)",
            )
        if not tracker.api_token:
            return CheckResult(
                "tracker.api_token",
                "fail",
                "trello tracker requires api_token (set $TRELLO_TOKEN)",
            )
        if not tracker.project_slug:
            return CheckResult(
                "tracker.project_slug",
                "fail",
                "trello tracker requires project_slug (the board shortLink)",
            )
        return CheckResult("tracker.api_key", "pass", "key and token present")
```

Add the new check function after `check_tracker`:

```python
def check_trello_lists(cfg: ServiceConfig) -> CheckResult:
    """Every configured state must map to a real Trello list.

    A state with no matching list makes Symphony idle forever with no error,
    so this is a fail rather than a warning.
    """
    name = "tracker.lists"
    tracker = cfg.tracker
    if tracker.kind != "trello":
        return CheckResult(name, "pass", f"tracker.kind={tracker.kind} (skipped)")
    client = TrelloClient(tracker)
    try:
        available = {n.strip().lower() for n in client.board_list_names()}
    except Exception as exc:
        return CheckResult(name, "fail", f"could not read board lists: {exc}")
    finally:
        client.close()
    missing = [
        state
        for state in (*tracker.active_states, *tracker.terminal_states)
        if state.strip().lower() not in available
    ]
    if missing:
        return CheckResult(
            name,
            "fail",
            f"no Trello list matches: {', '.join(missing)}",
        )
    return CheckResult(name, "pass", f"{len(available)} lists resolve")
```

Register it in `run_checks` immediately after `check_tracker(cfg),`:

```python
        check_trello_lists(cfg),
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `python -m pytest tests/test_doctor_trello.py -v`
Expected: PASS (7 tests)

- [ ] **Step 6: Verify the existing doctor suite still passes**

Run: `python -m pytest tests/ -k doctor -q`
Expected: PASS, no regressions

- [ ] **Step 7: Commit**

```bash
git add src/symphony/cli/doctor.py src/symphony/trackers/trello.py \
        tests/test_doctor_trello.py
git commit -m "feat(trello): validate credentials and state-to-list mapping in doctor"
```

---

### Task 6: `GitConfig` + `auto_pr` module

**Files:**
- Create: `src/symphony/auto_pr.py`
- Modify: `src/symphony/workflow/config.py` (new `AutoPrConfig`/`GitConfig`, new `ServiceConfig.git` field)
- Modify: `src/symphony/workflow/builder.py` (parse the `git:` block)
- Modify: `src/symphony/cli/doctor.py` (mutual-exclusion check)
- Test: `tests/test_auto_pr.py`

**Interfaces:**
- Consumes: `git_ops.push_branch`, `git_ops.create_pull_request`, `git_ops.GitOpResult` (existing, `utils/git_ops.py:132,156`).
- Produces: `AutoPrConfig(enabled: bool, remote: str, base: str, trigger_state: str)`; `ServiceConfig.git: GitConfig`; `auto_pr.maybe_open_pull_request(cfg, issue, target_state, *, append_note) -> AutoPrOutcome | None`; `AutoPrOutcome(opened: bool, status: str, url: str, detail: str)`; `check_auto_pr_conflict(cfg) -> CheckResult`.

- [ ] **Step 1: Write the failing test**

Create `tests/test_auto_pr.py`:

```python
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_auto_pr.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'symphony.auto_pr'`

- [ ] **Step 3: Confirm the `git_ops` signatures**

Run: `sed -n '132,175p' src/symphony/utils/git_ops.py`

Expected, and already assumed by the code below:
- `push_branch(workflow_dir, branch, remote, *, set_upstream=True) -> GitOpResult` — note **branch before remote**
- `create_pull_request(workflow_dir, branch, target, title, body) -> GitOpResult`
- `GitOpResult(ok, status, detail, url="")`

If any differ, adjust both the implementation in Step 5 and the stubs in the test.

- [ ] **Step 4: Add the config dataclasses**

In `src/symphony/workflow/config.py`, add above `class ServiceConfig`:

```python
@dataclass(frozen=True)
class AutoPrConfig:
    """Open a PR when a ticket enters `trigger_state`.

    Mutually exclusive with `agent.auto_merge_on_done`: that path merges the
    ticket branch into the target locally, and a PR against an already-merged
    branch has an empty diff. `symphony doctor` rejects both being enabled.
    """

    enabled: bool = False
    remote: str = "origin"
    # Empty means "fall back to agent.auto_merge_target_branch", resolved in
    # the builder so the merge target does not silently change when switching
    # integration strategies.
    base: str = ""
    trigger_state: str = "Review"


@dataclass(frozen=True)
class GitConfig:
    auto_pr: AutoPrConfig = field(default_factory=AutoPrConfig)
```

Add to `ServiceConfig`, after the existing keyword-only trailing fields so positional callers are unaffected:

```python
    git: GitConfig = field(default_factory=GitConfig)
```

- [ ] **Step 5: Write the `auto_pr` module**

Create `src/symphony/auto_pr.py`:

```python
"""Open a pull request when a ticket enters the configured lane.

Owns no transport: it composes `utils.git_ops` primitives and hands the
resulting URL back to the tracker as a milestone note. Kept out of
`orchestrator/core.py` so it is unit-testable without an orchestrator.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from .issue import Issue
from .logging import get_logger
from .utils import git_ops

log = get_logger()

AppendNote = Callable[[Issue, str, str], None]


@dataclass(frozen=True)
class AutoPrOutcome:
    opened: bool
    status: str
    url: str = ""
    detail: str = ""


def _branch_for(issue: Issue) -> str:
    """Match `scripts/symphony-setup-worktree.sh`, which creates
    `symphony/<identifier>` for every ticket."""
    return f"symphony/{issue.identifier}"


def maybe_open_pull_request(
    cfg,
    issue: Issue,
    target_state: str,
    *,
    append_note: AppendNote,
) -> AutoPrOutcome | None:
    """Push the ticket branch and open a PR, or return None when not applicable.

    Never raises: a failed PR must not strand a finished ticket (spec N4).
    """
    auto = cfg.git.auto_pr
    if not auto.enabled:
        return None
    if target_state.strip().lower() != auto.trigger_state.strip().lower():
        return None

    workflow_dir = cfg.workflow_path.parent
    branch = _branch_for(issue)

    # Argument order is (workflow_dir, branch, remote) — see git_ops.py:132.
    pushed = git_ops.push_branch(workflow_dir, branch, auto.remote)
    if not pushed.ok:
        log.warning(
            "auto_pr_push_failed",
            identifier=issue.identifier,
            status=pushed.status,
        )
        _note(
            append_note,
            issue,
            "Pull request not opened",
            f"push failed: `{pushed.status}` — {pushed.detail}",
        )
        return AutoPrOutcome(False, pushed.status, detail=pushed.detail)

    title = f"{issue.identifier}: {issue.title}"
    body = f"Symphony ticket `{issue.identifier}` reached `{target_state}`."
    result = git_ops.create_pull_request(
        workflow_dir, branch, auto.base, title, body
    )

    # `pr_exists` is success: the branch already has an open PR and
    # create_pull_request already extracted its URL.
    if result.ok or result.status == "pr_exists":
        url = result.url or ""
        log.info("auto_pr_opened", identifier=issue.identifier, url=url)
        _note(append_note, issue, "Pull request", url or result.detail)
        return AutoPrOutcome(True, result.status, url=url, detail=result.detail)

    log.warning(
        "auto_pr_failed", identifier=issue.identifier, status=result.status
    )
    _note(
        append_note,
        issue,
        "Pull request not opened",
        f"`{result.status}` — {result.detail}",
    )
    return AutoPrOutcome(False, result.status, detail=result.detail)


def _note(append_note: AppendNote, issue: Issue, heading: str, body: str) -> None:
    """Tracker write-back is best-effort; a Trello outage must not turn a
    successful PR into a failed ticket."""
    try:
        append_note(issue, heading, body)
    except Exception as exc:
        log.warning(
            "auto_pr_note_failed", identifier=issue.identifier, error=str(exc)
        )
```

- [ ] **Step 6: Parse the `git:` block in the builder**

In `src/symphony/workflow/builder.py`, after the `agent` config is built (so `auto_merge_target_branch` is available), add:

```python
    git_raw = cfg.get("git") or {}
    if not isinstance(git_raw, dict):
        git_raw = {}
    auto_pr_raw = git_raw.get("auto_pr") or {}
    if not isinstance(auto_pr_raw, dict):
        auto_pr_raw = {}
    auto_pr_base = _as_str(auto_pr_raw.get("base")).strip()
    git_config = GitConfig(
        auto_pr=AutoPrConfig(
            enabled=bool(auto_pr_raw.get("enabled", False)),
            remote=_as_str(auto_pr_raw.get("remote"), "origin").strip() or "origin",
            # Default to the merge target so switching integration strategies
            # cannot silently retarget the PR (spec R10).
            base=auto_pr_base or agent.auto_merge_target_branch or "main",
            trigger_state=_as_str(auto_pr_raw.get("trigger_state"), "Review").strip()
            or "Review",
        )
    )
```

Import `AutoPrConfig` and `GitConfig` from `.config`, and pass `git=git_config` to the `ServiceConfig(...)` construction.

- [ ] **Step 7: Add the doctor mutual-exclusion check**

In `src/symphony/cli/doctor.py`, add after `check_trello_lists`:

```python
def check_auto_pr_conflict(cfg: ServiceConfig) -> CheckResult:
    """`git.auto_pr` and `agent.auto_merge_on_done` are mutually exclusive.

    Running both merges the branch locally and then opens a PR with an empty
    diff, so this is a fail rather than a warning.
    """
    name = "git.auto_pr"
    if not cfg.git.auto_pr.enabled:
        return CheckResult(name, "pass", "disabled")
    if cfg.agent.auto_merge_on_done:
        return CheckResult(
            name,
            "fail",
            "git.auto_pr.enabled requires agent.auto_merge_on_done: false "
            "(a PR needs an unmerged branch)",
        )
    return CheckResult(
        name,
        "pass",
        f"opens against {cfg.git.auto_pr.base} at {cfg.git.auto_pr.trigger_state}",
    )
```

Register it in `run_checks` after `check_trello_lists(cfg),`:

```python
        check_auto_pr_conflict(cfg),
```

- [ ] **Step 8: Add the conflict test**

Append to `tests/test_auto_pr.py`:

```python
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
```

- [ ] **Step 9: Run tests to verify they pass**

Run: `python -m pytest tests/test_auto_pr.py -v`
Expected: PASS (15 tests)

- [ ] **Step 10: Commit**

```bash
git add src/symphony/auto_pr.py src/symphony/workflow/config.py \
        src/symphony/workflow/builder.py src/symphony/cli/doctor.py \
        tests/test_auto_pr.py
git commit -m "feat(auto-pr): open a PR on lane transition, guarded against auto-merge"
```

---

### Task 7: Wire `auto_pr` into the state-transition funnel

**Files:**
- Modify: `src/symphony/orchestrator/core.py:4413-4427` (`_tracker_call_update_state`)
- Test: `tests/test_orchestrator_auto_pr_hook.py`

**Interfaces:**
- Consumes: `maybe_open_pull_request` (Task 6); `_tracker_call_append_note` (existing, `core.py:4440`).
- Produces: no new public surface — one call site inside `_tracker_call_update_state`.

`_tracker_call_update_state` is the single funnel every state transition passes through, and it already runs post-write side effects (`_notify_state_transition`). The auto-PR call goes in the same place, after the tracker write succeeds.

- [ ] **Step 1: Write the failing test**

Create `tests/test_orchestrator_auto_pr_hook.py`:

```python
"""The auto-PR hook fires from the single state-transition funnel."""

from __future__ import annotations

from typing import Any

import pytest

import symphony.orchestrator.core as core_module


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
```

Write `_run_transition` as a helper at the top of the file that builds a
minimal `ServiceConfig`-shaped stub, monkeypatches
`core_module.build_tracker_client` to return a fake client whose
`update_state` either succeeds or raises `RuntimeError`, monkeypatches
`core_module._notify_state_transition` and the orchestrator's
`_record_stats_transition` to no-ops, and calls
`Orchestrator._tracker_call_update_state(cfg, issue, "Review")`.

Read `tests/` for an existing orchestrator-stub helper before writing a new
one — reuse it if one exists.

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_orchestrator_auto_pr_hook.py -v`
Expected: FAIL with `AttributeError: module 'symphony.orchestrator.core' has no attribute 'maybe_open_pull_request'`

- [ ] **Step 3: Add the import**

At the top of `src/symphony/orchestrator/core.py`, with the other first-party imports:

```python
from ..auto_pr import maybe_open_pull_request
```

- [ ] **Step 4: Add the call site**

Replace the body of `_tracker_call_update_state` (`core.py:4413`) with:

```python
    def _tracker_call_update_state(
        self, cfg: ServiceConfig, issue: Issue, target_state: str
    ) -> None:
        client = build_tracker_client(cfg)
        try:
            client.update_state(issue, target_state)
        finally:
            client.close()
        self._record_stats_transition(issue.identifier, issue.state, target_state)
        # Notifications fire after the tracker write succeeds. If the write
        # raised, we never reach here — operators see the failure in logs
        # instead of a misleading "moved to X" Slack ping. Lenient by
        # design: dispatch_notification swallows network errors.
        _notify_state_transition(cfg, issue, target_state)
        # Auto-PR is a post-write side effect on the same funnel. It never
        # raises on a git/gh failure, but a defensive guard keeps an
        # unexpected error from unwinding a completed transition.
        try:
            maybe_open_pull_request(
                cfg,
                issue,
                target_state,
                append_note=lambda i, heading, body: self._tracker_call_append_note(
                    cfg, i, heading, body
                ),
            )
        except Exception as exc:
            log.warning(
                "auto_pr_hook_failed",
                identifier=issue.identifier,
                error=str(exc),
            )
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `python -m pytest tests/test_orchestrator_auto_pr_hook.py -v`
Expected: PASS (3 tests)

- [ ] **Step 6: Run the full suite**

Run: `python -m pytest -q`
Expected: PASS, no regressions

- [ ] **Step 7: Commit**

```bash
git add src/symphony/orchestrator/core.py tests/test_orchestrator_auto_pr_hook.py
git commit -m "feat(auto-pr): fire from the state-transition funnel"
```

---

### Task 8: Manual PR endpoint fix and an example workflow

**Files:**
- Modify: `src/symphony/webapi.py:2370-2375`
- Create: `WORKFLOW.trello.example.md`
- Test: `tests/test_webapi_pr_tracker_lookup.py`

**Interfaces:**
- Consumes: `build_tracker_client` (existing); `TrelloClient` (Task 4).
- Produces: no new public surface.

- [ ] **Step 1: Write the failing test**

Create `tests/test_webapi_pr_tracker_lookup.py`:

```python
"""The manual PR endpoint resolves ticket titles on any configured tracker."""

from __future__ import annotations

from typing import Any

import symphony.webapi as webapi_module
from symphony.issue import Issue


def test_title_lookup_uses_the_configured_tracker(monkeypatch) -> None:
    """Previously hardcoded to tracker.kind == 'file', which silently
    degraded the PR title to the bare identifier on hosted trackers."""
    looked_up: list[str] = []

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
            pass

    monkeypatch.setattr(
        webapi_module, "build_tracker_client", lambda cfg: _FakeClient()
    )
    issue = webapi_module._lookup_issue_for_pr(_cfg("trello"), "TRL-42")
    assert issue is not None
    assert issue.title == "Add the login form"
    assert looked_up == ["TRL-42"]


def test_lookup_failure_returns_none(monkeypatch) -> None:
    class _Boom:
        def fetch_issue_full_by_id(self, identifier: str) -> Issue:
            raise RuntimeError("tracker down")

        def close(self) -> None:
            pass

    monkeypatch.setattr(webapi_module, "build_tracker_client", lambda cfg: _Boom())
    assert webapi_module._lookup_issue_for_pr(_cfg("trello"), "TRL-42") is None


def _cfg(kind: str) -> Any:
    class _Tracker:
        pass

    class _Cfg:
        tracker = _Tracker()

    _Cfg.tracker.kind = kind
    return _Cfg()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_webapi_pr_tracker_lookup.py -v`
Expected: FAIL with `AttributeError: module 'symphony.webapi' has no attribute '_lookup_issue_for_pr'`

- [ ] **Step 3: Extract the lookup helper**

In `src/symphony/webapi.py`, add near the other module-level helpers:

```python
def _lookup_issue_for_pr(cfg: ServiceConfig, identifier: str) -> Issue | None:
    """Fetch a ticket for PR title/body rendering on any tracker kind.

    Lenient: a tracker outage degrades the PR title to the bare identifier
    rather than failing the request.
    """
    client = build_tracker_client(cfg)
    try:
        return client.fetch_issue_full_by_id(identifier)
    except Exception as exc:
        log.warning(
            "git_pr_ticket_lookup_failed", identifier=identifier, error=str(exc)
        )
        return None
    finally:
        try:
            client.close()
        except Exception:
            pass
```

- [ ] **Step 4: Use it in the handler**

Replace the `if cfg.tracker.kind == "file":` block at `webapi.py:2370-2375` with:

```python
        issue = await asyncio.to_thread(_lookup_issue_for_pr, cfg, identifier)
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `python -m pytest tests/test_webapi_pr_tracker_lookup.py -v`
Expected: PASS (2 tests)

- [ ] **Step 6: Write the example workflow**

Create `WORKFLOW.trello.example.md` by copying the tracker, agent, and git
sections from `WORKFLOW.md` and replacing the tracker block with:

```yaml
tracker:
  kind: trello
  # The board shortLink — the segment after /b/ in the board URL.
  project_slug: abc12345
  # Prefix for ticket identifiers: `TRL-42` from card idShort 42. Changing
  # this after tickets exist orphans their workspaces and branches.
  identifier_prefix: TRL
  # Only cards carrying every label listed here are dispatched. Cards in the
  # same lists without them are left alone for humans.
  require_labels: ["ai:ready"]
  # Each name MUST match a Trello list on the board — `symphony doctor` fails
  # otherwise, because an unmatched state idles forever with no error.
  active_states: ["Ready", "In Progress", "Review"]
  terminal_states: ["Done", "Archive"]

agent:
  # REQUIRED with git.auto_pr: the default local merge would leave the PR
  # with an empty diff. `symphony doctor` rejects both being enabled.
  auto_merge_on_done: false

git:
  auto_pr:
    enabled: true
    remote: origin
    base: dev
    trigger_state: Review
```

- [ ] **Step 7: Run the full suite and lint**

Run: `python -m pytest -q && python -m ruff check src tests`
Expected: PASS, no lint findings

- [ ] **Step 8: Commit**

```bash
git add src/symphony/webapi.py WORKFLOW.trello.example.md \
        tests/test_webapi_pr_tracker_lookup.py
git commit -m "fix(webapi): resolve PR titles on any tracker; add trello workflow example"
```

---

### Task 9: Dispatch milestone note

**Files:**
- Modify: `src/symphony/orchestrator/core.py:3938-3952`
- Test: `tests/test_orchestrator_dispatch_note.py`

**Interfaces:**
- Consumes: `_tracker_call_append_note` (existing, `core.py:4430`).
- Produces: no new public surface.

**Context the implementer needs.** The orchestrator already emits 14 note
headings (`Escalation`, `Merge Gate Failed`, `Budget Exceeded`, `Conflict`,
`Blocked Fix`, `Triage`, …). Every one is an *exception* event, so a ticket
that runs cleanly produces no comments at all. That already satisfies the
spec's "milestones only" policy (`D5`) for the failure half — **do not** add
an allowlist filter to the Trello adapter; it would suppress genuinely useful
diagnostics for no benefit.

The one milestone the spec names that is not emitted anywhere is
**dispatched**, which this task adds.

- [ ] **Step 1: Write the failing test**

Create `tests/test_orchestrator_dispatch_note.py`:

```python
"""A successful dispatch posts one milestone note carrying the branch name."""

from __future__ import annotations

from typing import Any

import pytest

import symphony.orchestrator.core as core_module


@pytest.mark.asyncio
async def test_successful_dispatch_appends_a_note_with_the_branch() -> None:
    notes: list[tuple[str, str]] = []
    await _run_dispatch_cycle(started=True, notes=notes)
    assert len(notes) == 1
    heading, body = notes[0]
    assert heading == "Dispatched"
    assert "symphony/TRL-42" in body


@pytest.mark.asyncio
async def test_refused_dispatch_appends_no_note() -> None:
    notes: list[tuple[str, str]] = []
    await _run_dispatch_cycle(started=False, notes=notes)
    assert notes == []


@pytest.mark.asyncio
async def test_note_failure_does_not_abort_the_dispatch_loop() -> None:
    """A Trello outage must not turn a started run into a failed cycle."""
    await _run_dispatch_cycle(started=True, notes=None, raise_on_note=True)
```

Write `_run_dispatch_cycle` as a helper that drives the selection loop
containing `core.py:3938`, monkeypatching `Orchestrator._dispatch` to return
the `started` flag and `Orchestrator._tracker_call_append_note` to record into
`notes` (or raise when `raise_on_note`). Reuse an existing orchestrator test
fixture if `tests/` already has one — search for other tests that exercise the
selection loop before building a new harness.

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_orchestrator_dispatch_note.py -v`
Expected: FAIL — no note is recorded

- [ ] **Step 3: Add the note after a successful dispatch**

In `src/symphony/orchestrator/core.py`, immediately after the
`entry.update(...)` call that sets `code="dispatched"` (line ~3946):

```python
            if started:
                # Milestone write-back (spec D5). Best-effort: a tracker
                # outage must not turn a started run into a failed cycle.
                try:
                    await asyncio.to_thread(
                        self._tracker_call_append_note,
                        cfg,
                        issue,
                        "Dispatched",
                        f"Branch `symphony/{issue.identifier}` — "
                        f"agent `{cfg.agent.kind_for_state(issue.state, _requested_agent_kind(issue))}`.",
                    )
                except Exception as exc:
                    log.warning(
                        "dispatch_note_failed",
                        identifier=issue.identifier,
                        error=str(exc),
                    )
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_orchestrator_dispatch_note.py -v`
Expected: PASS (3 tests)

- [ ] **Step 5: Run the full suite**

Run: `python -m pytest -q`
Expected: PASS, no regressions

- [ ] **Step 6: Commit**

```bash
git add src/symphony/orchestrator/core.py tests/test_orchestrator_dispatch_note.py
git commit -m "feat(trello): post a dispatch milestone note with the branch name"
```

---

## Verification

After every task is complete:

- [ ] `python -m pytest -q` — full suite green
- [ ] `python -m ruff check src tests` — clean
- [ ] `python -m pyright src` — no new errors
- [ ] `symphony doctor ./WORKFLOW.trello.example.md` — reaches the tracker checks (it will fail on live credentials without a real board and token; confirm the failures are credential/network ones, not config-parsing ones)

## Spec coverage

| Requirement | Task |
|---|---|
| R1 adapter implements the protocol | 3, 4 |
| R2 label + state gating | 3 |
| R3 `update_state` moves lists | 4 |
| R4 `append_note` comments | 4 |
| R5 identifier derivation | 1, 3 |
| R6 fenced config block | 2, 3 |
| R7 auto-PR on lane transition | 6, 7 |
| D5 milestone write-back: dispatch / PR / failure | 9 (dispatch), 6 (PR), existing exception headings (failure) |
| R8 doctor credentials + list mapping | 5 |
| R9 doctor auto_pr/auto_merge conflict | 6 |
| R10 base defaults to merge target | 6 |
| N1 one request per tick | 3 |
| N2 raise, never empty | 3 |
| N3 retry via `_retry` | 3 |
| N4 failed PR does not strand | 6 |
| N5 defaulted config fields | 1, 6 |
| N6 no network in tests | all |
