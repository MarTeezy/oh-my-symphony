# Design: Trello Board Orchestration

## Overview

Symphony already polls a tracker, resolves a dependency graph, dispatches
coding agents into per-ticket git worktrees, and can open a pull request
through the `gh` CLI. What it cannot do is treat a Trello board as the tracker.

This design adds a `tracker.kind: trello` adapter and wires the two small gaps
that the Trello workflow exposes: label-gated dispatch, and automatic PR
creation on a lane transition. The orchestrator, scheduler, and workspace
machinery are not modified.

The guiding constraint is that `src/symphony/orchestrator/core.py` is ~10,900
lines. Every change below is additive and lands outside it, except for a single
new call site.

## Current State

Verified against the tree at the time of writing.

- `src/symphony/trackers/__init__.py` defines a `runtime_checkable`
  `TrackerClient` Protocol with seven methods and a `build_tracker_client`
  factory dispatching on `cfg.tracker.kind`. Implementations exist for
  `file` (1235 lines), `linear` (449), and `jira` (391).
- Dispatch eligibility is derived from **state**: adapters filter on
  `tracker.active_states`. `Issue.labels` exists but only powers special cases
  (`app-release` at `core.py:489`, `blocked-fix` / `blocked-rca` at
  `core.py:594`). There is no general label gate.
- `src/symphony/utils/git_ops.py:156` `create_pull_request` shells out to
  `gh pr create` and returns a typed `GitOpResult` — statuses include
  `pr_exists` (with the existing URL extracted), `gh_unavailable`,
  `gh_auth_failed`, `not_a_github_remote`, and `timeout`.
- That function has exactly one caller: `src/symphony/webapi.py:2392`, a
  manual board button. Its title lookup is hardcoded to
  `cfg.tracker.kind == "file"`, so it degrades on any hosted tracker.
- Worktree creation, branch naming, concurrency caps, DAG scheduling, retries,
  and continuation checkpoints all already work and are tracker-agnostic.
  Ticket branches are named `symphony/<ID>` by
  `scripts/symphony-setup-worktree.sh`, started from `agent.feature_base_branch`.
- **Symphony already ships an integration path, enabled by default.** At the
  Verify -> Document gate (`WORKFLOW.md:286-296`), `auto_merge_on_done: true`
  performs a local `--no-ff` merge of `symphony/<ID>` into
  `auto_merge_target_branch` (`dev`), and `auto_merge_push_target: true` pushes
  that target upstream. A human then confirms Done from the TUI.
- MCP appears only in `backends/codex.py` and `chat.py` — worker-facing. The
  host has no MCP client.

## Architecture

```text
Trello board (board of record)
  |
  |  GET /1/boards/{shortLink}/cards?filter=open   (1 request per poll tick)
  v
TrelloClient  (src/symphony/trackers/trello.py)
  |  filter: list in active_states AND labels >= require_labels
  v
Orchestrator poll loop            [unchanged]
  |
  v
Scheduler: DAG / FIFO, blocked_by, concurrency caps   [unchanged]
  |
  v
Workspace: git worktree + branch                      [unchanged]
  |
  +--> agent turns ------------------------------> PUT /1/cards/{id}  (lane moves)
  |
  +--> on entering auto_pr.trigger_state
         |
         v
       auto_pr.py: push_branch -> create_pull_request
         |
         v
       POST /1/cards/{id}/actions/comments  (PR URL)
```

## Components

### 1. `src/symphony/trackers/trello.py` — `TrelloClient`

New module, sibling of `linear.py` and `jira.py`, same shape: an `httpx`
client, module-level constants, private normalization helpers, and the seven
protocol methods. Auth is Trello's `key` + `token` query parameters, appended
per request. Retries go through the existing `trackers/_retry.send_with_retry`.

Registered in `build_tracker_client`:

```python
if kind == "trello":
    from .trello import TrelloClient

    return TrelloClient(cfg.tracker)
```

### 2. `TrackerConfig` — three new fields

In `src/symphony/workflow/config.py:53`. All defaulted, so existing positional
construction stays source-compatible (`N5`).

| Field | Default | Meaning |
|---|---|---|
| `api_token` | `""` | Trello token. `api_key` holds the Trello key. Jira already sets the precedent of a second auth field alongside `api_key` (`email`). |
| `require_labels` | `()` | Labels a card must carry to be dispatch-eligible. Empty disables gating, preserving current behaviour for every other adapter. |
| `identifier_prefix` | `"TRL"` | The `{prefix}` in `{prefix}-{idShort}`. Explicit rather than derived from the board name — a board rename would otherwise silently change every ticket's identifier, and identifiers key workspace directories and branch names. |

**No new board field.** `project_slug` carries the Trello board shortLink,
consistent with its meaning for Linear (project slug) and Jira (project key).

`require_labels` lives on the shared `TrackerConfig` but is honoured only by
the Trello adapter in v1 — each adapter performs its own candidate filtering,
and there is no demand for it elsewhere yet. See `roadmap.md`.

### 3. `src/symphony/auto_pr.py` — PR on lane transition

New module so the logic is unit-testable without standing up an orchestrator.
It composes existing primitives and owns no transport of its own:

```text
push_branch(remote, "symphony/<ID>")
  -> create_pull_request(workflow_dir, branch, base, title, body)
  -> tracker.append_note(issue, "Pull request", url)
```

`orchestrator/core.py` gains **one** call site, at the point a ticket enters
`git.auto_pr.trigger_state`.

New workflow config block:

```yaml
git:
  auto_pr:
    enabled: true
    remote: origin
    base: dev
    trigger_state: Review
```

#### The PR replaces auto-merge — it does not supplement it

This is the decision that shapes the whole integration story (`D7`).

Symphony's default flow merges `symphony/<ID>` into `dev` locally at the
Verify -> Document gate and pushes `dev`. A pull request is only meaningful
against a branch that has **not** already been merged into its target, so the
two mechanisms are mutually exclusive. Enabling `git.auto_pr` therefore
requires `agent.auto_merge_on_done: false`.

With auto-PR enabled, integration moves to GitHub: Symphony pushes the ticket
branch and opens the PR; a human reviews and merges there. `base` defaults to
`agent.auto_merge_target_branch` (`dev`) so the merge target does not silently
change when switching strategies.

**What this trades away.** Today the local `--no-ff` merge is what surfaces
conflicts, and it does so *before* the ticket reaches Document. Under auto-PR
that early signal is gone; a conflicting branch instead appears as an
unmergeable PR on GitHub. Acceptable, because GitHub reports mergeability
directly on the PR — but it is a real change in *when* you learn about a
conflict, not merely *where*.

**Guardrail.** `symphony doctor` fails when `git.auto_pr.enabled` and
`agent.auto_merge_on_done` are both true. Silently letting both run would merge
the branch locally and then open a PR with an empty diff.

### 4. `webapi.py` manual PR handler — small fix

Replace the `cfg.tracker.kind == "file"` guard at `webapi.py:2392` with the
configured tracker, so the manual board button resolves ticket titles on Trello
too.

## Data mapping

### Card to `Issue`

| `Issue` field | Source | Notes |
|---|---|---|
| `id` | card `id` (24-hex) | Opaque and stable; every write call keys on it |
| `identifier` | `{prefix}-{idShort}` | e.g. `TRL-42`; see below |
| `title` | card `name` | |
| `description` | card `desc`, config block stripped | |
| `state` | name of the card's list | Compared via the existing `normalize_state` |
| `labels` | Trello label names | Colour-only labels (no name) are skipped |
| `priority` | `prio:<0-4>` label | Trello has no priority field; `None` when absent |
| `agent_kind` | `agent:<kind>` label | `None` means the workflow default applies |
| `created_at` | decoded from `id` | First 8 hex chars of a Mongo ObjectID are a unix timestamp |
| `updated_at` | `dateLastActivity` | |
| `blocked_by`, `skills`, `request` | fenced config block | See below |

### Why `identifier` is `{prefix}-{idShort}`

`Issue.identifier` is load-bearing in three places: `workspace_key` builds
workspace directory names from it, git branch names derive from it, and
`registration_order_key` (`issue.py`) parses a **trailing number** to establish
registration order.

`{prefix}-{idShort}` satisfies all three. It passes `validate_identifier`'s
`^[A-Za-z][A-Za-z0-9_-]{0,63}$`, produces readable branch names, and because
`idShort` increments per board, FIFO ordering falls out matching the order
cards were created. Using the raw 24-hex `id` would yield unreadable branches
and defeat ordering entirely.

**Constraint this creates:** `idShort` is unique per board, not globally. One
project binds one board, so this is sound today, but it forecloses multiple
boards feeding one project. Recorded in `roadmap.md`.

### Structured fields Trello cannot express

`blocked_by`, `skills`, and `request` have no Trello equivalent. They go in an
optional fenced block in the card description, using the info string
`yaml symphony`:

    ```yaml symphony
    blocked_by: [TRL-41]
    skills: [loops-api]
    request: onboarding-revamp
    ```

The block is parsed out and the remaining `desc` becomes the task body handed
to the agent. This mirrors the file tracker's frontmatter (`trackers/file.py`
parses the same key names), so it reads as native to anyone who has used the
file board. When the block is absent every field defaults empty and a plain
hand-written card works.

Chosen over Trello-native mechanisms because "related cards" is an untyped
attachment link carrying no dependency semantics, and Custom Fields require a
paid Power-Up.

### Label conventions

| Label | Effect |
|---|---|
| `ai:ready` | Dispatch gate (whatever `require_labels` names) |
| `agent:<kind>` | Pins `agent_kind`, e.g. `agent:codex` |
| `prio:<0-4>` | Sets `priority`, a DAG scheduling tie-break |

## Read and write paths

**Read.** One request returns every open card with labels inlined (`N1`):

```text
GET /1/boards/{shortLink}/cards
    ?filter=open
    &fields=id,idShort,name,desc,dateLastActivity,idList,labels
```

Unlike Linear and Jira, no pagination is required. `fetch_issues_by_states` and
`fetch_issue_states_by_ids` filter that same payload client-side rather than
issuing per-card GETs. `fetch_issue_full_by_id` may fall back to
`GET /1/cards/{id}` for a single card.

At one read per tick this sits far inside Trello's documented ceilings
(300 requests / 10s per key, 100 / 10s per token).

**Write.**

- `update_state` — `PUT /1/cards/{id}` with `idList`, resolved through a
  name-to-listId map built from `GET /1/boards/{shortLink}/lists`, cached and
  refreshed on a miss so a renamed list self-heals.
- `append_note` — `POST /1/cards/{id}/actions/comments`. Trello comments render
  markdown, so the existing `heading` + `body` convention carries over.

## Write-back policy

Cards move between lists on every state change. Comments are posted on exactly
three events (`D5`):

1. **Dispatched** — includes the branch name.
2. **Pull request opened** — includes the URL.
3. **Terminal failure** — includes the reason.

Per-turn and per-stage detail is deliberately omitted; it already exists in the
run registry and diagnostic bundles in richer form than a Trello comment could
carry, and a shared board stays readable.

## Label lifecycle

Symphony never adds or removes `ai:ready` (`D6`). Dispatch de-duplication is
already owned by the run registry and `dispatch_state`, which track live
`run_id`s per issue; mutating the label would introduce a second, weaker source
of truth that can drift from the first. Leaving the label in place also makes
"drag the card back to the Ready list" a natural retry gesture.

## Error handling

| Class | Behaviour |
|---|---|
| Transport (5xx, timeout) | `_retry.send_with_retry`, as Linear and Jira. A failed tick logs and retries on the next one; the orchestrator never dies (`N3`). |
| Auth (401, bad key or token) | Fails loudly in `symphony doctor` at pre-flight (`R8`). |
| Rate limit (429) | Honour `Retry-After` and back off. A write-burst concern only, given one read per tick. |
| PR failure | `pr_exists` counts as success — `create_pull_request` already extracts the existing URL. Every other status comments the failure on the card and lets the ticket proceed to its lane (`N4`). |

### The failure mode to design out

A failed fetch must **raise**, never return `[]` (`N2`). If a 500 degraded to an
empty list, the orchestrator would observe every ticket vanishing at once,
which can drive state reconciliation and the `archive_after_days` sweep. Linear
and Jira raise; Trello must too, and it gets a dedicated test.

Two more silent failures, both caught at `symphony doctor` pre-flight:

- A state listed in `active_states` with no matching Trello list would make
  Symphony idle forever with no error. Doctor resolves every configured state
  against the board's real lists.
- `git.auto_pr.enabled` and `agent.auto_merge_on_done` both true would merge the
  branch locally and then open a PR with an empty diff. Doctor rejects the
  combination.

## Configuration

`WORKFLOW.md`:

```yaml
tracker:
  kind: trello
  project_slug: <board shortLink>
  identifier_prefix: TRL
  require_labels: ["ai:ready"]
  active_states: ["Ready", "In Progress", "Review"]
  terminal_states: ["Done", "Archive"]

agent:
  # Required when git.auto_pr.enabled — the two are mutually exclusive.
  auto_merge_on_done: false

git:
  auto_pr:
    enabled: true
    remote: origin
    base: dev
    trigger_state: Review
```

`.env`:

```sh
TRELLO_API_KEY=
TRELLO_TOKEN=
```

`.env.example` gains both, documented as required only when
`tracker.kind: trello`, matching how `LINEAR_API_KEY` is already annotated.

## Testing

No network in CI; `httpx.MockTransport` throughout, as `tests/test_tracker_jira.py`
and the Linear suites already do (`N6`).

- `tests/test_tracker_trello.py`
  - card-to-`Issue` normalization from recorded Trello JSON
  - `identifier` derivation, including `idShort` ordering
  - label gating: `require_labels` satisfied, unsatisfied, and empty
  - fenced config block: present, absent, and malformed
  - list name-to-id resolution, and refresh after a rename
  - a failing fetch raises rather than returning `[]`
  - colour-only labels are skipped
- `tests/test_auto_pr.py` — `git_ops` stubbed, one case per typed
  `GitOpResult` status, asserting `pr_exists` is treated as success
- `symphony doctor`
  - a configured state with no matching Trello list fails
  - `git.auto_pr.enabled` together with `agent.auto_merge_on_done` fails
- contract test — `isinstance(client, TrackerClient)` against the
  `runtime_checkable` Protocol

## Rejected alternatives

| Alternative | Why not |
|---|---|
| Trello as a front door syncing into the file board | Two sources of truth and bespoke drift reconciliation, for work the adapter path inherits free. |
| Labels as states (`ai:ready` to `ai:doing`) | Ambiguous when two `ai:*` labels coexist, and pipeline position stops being visible on the board. |
| MCP as the adapter transport | The host is a Python daemon with no MCP client; MCP is agent-facing. Trello REST is key-and-token query params. |
| Worker agent opens the PR from its stage prompt | Non-deterministic across backends, and the host never receives a PR URL to write back. |
| `after_done` hook script for the PR | Fires only at Done, lives unversioned outside the repo, and offers only coarse warn/fail error handling. |
| PR at Review while auto-merge still finalizes | Two mechanisms doing one job. GitHub would show the PR closed by a push rather than merged through it, making the PR a review artifact that never integrates anything. |
| Keep per-ticket auto-merge, open a PR per release (`dev` to `main`) | Clean separation and no change to the existing ticket flow, but it yields no per-ticket PR at all — review lands on batches instead of on individual agent work. |
