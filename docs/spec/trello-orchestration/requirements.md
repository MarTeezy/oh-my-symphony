# Requirements: Trello Board Orchestration

## Goal

Run Symphony's existing worktree orchestration against a Trello board as the
board of record. Cards labelled `ai:ready` in an active list are dispatched to
coding agents; progress is reflected back onto the card; a pull request is
opened automatically when the ticket reaches a configured lane.

## Scope

This spec covers the **core loop only**. Forward-looking integration ideas
(Slack, richer tag semantics, multi-board support) live in `roadmap.md` and are
deliberately excluded here.

## Decisions

Settled during design; recorded so implementation does not relitigate them.

| # | Decision | Rationale |
|---|---|---|
| D1 | Trello is the **board of record**, via a `tracker.kind: trello` adapter | Reuses the existing `TrackerClient` protocol, so the whole orchestrator applies unchanged. No sync bridge, no second source of truth. |
| D2 | Trello **lists map to Symphony states**; the `ai:ready` label is a separate eligibility gate | Keeps Trello a live view of pipeline position while allowing human-owned cards to share the same lists untouched. |
| D3 | Transport is **direct HTTP REST**, not MCP | The Symphony host is a long-running Python daemon with no MCP client. MCP is agent-facing; the tracker is host-facing. |
| D4 | The **host** opens the PR on a lane transition | Deterministic across all agent backends, and yields a structured PR URL the host can write back to the card. |
| D5 | Write-back is **milestones only**: dispatch, PR opened, terminal failure | Keeps a human-shared board readable; fine-grained detail already lives in the run registry and diagnostic bundles. |
| D6 | Symphony **never removes** the `ai:ready` label | Dispatch de-duplication is already owned by the run registry; label mutation would be a weaker second source of truth. Leaving it makes "drag back to Ready" a natural retry gesture. |
| D7 | The PR **replaces** `auto_merge_on_done`; the two are mutually exclusive | Symphony's default flow already merges `symphony/<ID>` into `dev` locally and pushes it at the Verify -> Document gate. A PR is only meaningful against an unmerged branch. Integration moves to GitHub. |
| D8 | `identifier_prefix` is **explicit config**, not derived from the board name | A board rename would otherwise silently change every ticket identifier, and identifiers key workspace directories and git branch names. |

## Functional requirements

- **R1** — A `tracker.kind: trello` adapter implements every method of the
  `TrackerClient` protocol and is selected by `build_tracker_client`.
- **R2** — `fetch_candidate_issues` returns only cards whose list is in
  `tracker.active_states` **and** whose labels are a superset of
  `tracker.require_labels`.
- **R3** — `update_state` moves a card to the Trello list whose name matches
  the target state, case-insensitively.
- **R4** — `append_note` posts a Trello card comment.
- **R5** — Card fields map onto `Issue` per the design's mapping table, with
  `identifier` derived as `{tracker.identifier_prefix}-{idShort}`.
- **R6** — Structured fields Trello cannot express (`blocked_by`, `skills`,
  `request`) are parsed from an optional fenced `yaml symphony` block in the
  card description. A card without one is valid.
- **R7** — On entering the configured `git.auto_pr.trigger_state`, Symphony
  pushes the ticket branch, opens a PR through `gh`, and comments the URL on
  the card.
- **R8** — `symphony doctor` fails when any configured state has no matching
  Trello list, or when Trello credentials are missing or rejected.
- **R9** — `symphony doctor` fails when `git.auto_pr.enabled` and
  `agent.auto_merge_on_done` are both true. Running both would merge the branch
  locally and then open a PR with an empty diff.
- **R10** — With `git.auto_pr` enabled, `git.auto_pr.base` defaults to
  `agent.auto_merge_target_branch` so the merge target does not silently change
  when switching integration strategies.

## Non-functional requirements

- **N1** — A poll tick costs **one** Trello read request. The adapter must not
  issue per-card GETs on the hot path.
- **N2** — A failed fetch must **raise**, never return an empty list. An empty
  list is indistinguishable from "the board was emptied" and would drive state
  reconciliation and the archive sweep.
- **N3** — Transport failures are retried through the existing
  `trackers/_retry.send_with_retry`; a failed tick never terminates the
  orchestrator.
- **N4** — A failed PR attempt must not strand a completed ticket.
- **N5** — All new config fields carry defaults, so existing positional
  `TrackerConfig(...)` callers stay source-compatible.
- **N6** — Tests run without network access, using `httpx.MockTransport` as the
  existing Linear and Jira suites do.

## Accepted trade-offs

- **Conflict detection moves later.** Today the local `--no-ff` merge surfaces
  conflicts before a ticket reaches Document. Under `D7` that early signal is
  gone; a conflicting branch instead shows up as an unmergeable PR on GitHub.
  Accepted because GitHub reports mergeability directly, but it changes *when*
  a conflict is discovered, not merely where.

## Out of scope

- Honouring `require_labels` in the Linear, Jira, or file adapters.
- More than one Trello board feeding a single project.
- Trello Custom Fields (a paid Power-Up) and native card-to-card relations.
- Any Slack integration.
- Changes to the scheduler, DAG resolution, or workspace/worktree machinery.
