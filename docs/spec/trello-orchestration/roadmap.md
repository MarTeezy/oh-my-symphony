# Roadmap: Integrations & Tag Features

A parking lot for work deliberately kept out of the Trello core loop
(`design.md`). Nothing here is committed. The point is to record *why* each
item was deferred, so picking one up later starts from a decision rather than a
blank page.

Status key: **Deferred** — consciously cut from v1. **Idea** — unshaped, needs
its own brainstorm. **Blocked** — waiting on something concrete.

---

## Deferred from the core loop

These surfaced during the core-loop design and were cut to keep v1 shippable.

| Item | Status | Notes |
|---|---|---|
| Honour `require_labels` in the Linear, Jira, and file adapters | Deferred | The config field already lives on the shared `TrackerConfig`; only the Trello adapter reads it. Each adapter filters candidates itself, so this is three small, independent changes. Do it when a second tracker actually wants label gating. |
| Multiple Trello boards feeding one project | Blocked | `Issue.identifier` derives from `idShort`, which is unique **per board**, not globally. Two boards would collide on identifiers, which drive workspace directory names and branch names. Needs a board-aware prefix scheme first. |
| Extend the manual PR button beyond title lookup | Deferred | v1 fixes the hardcoded `tracker.kind == "file"` guard at `webapi.py:2392`. Richer behaviour (choosing a base branch from the UI, editing the body before opening) is separate. |
| Trello Custom Fields for `priority` / `agent_kind` | Blocked | Custom Fields are a paid Power-Up. The `prio:<n>` and `agent:<kind>` label conventions cover the same ground for free. Revisit only if the board is already on a paid plan. |
| Native card-to-card dependencies | Deferred | Trello's "related cards" is an untyped attachment link with no dependency semantics, so v1 parses `blocked_by` from the fenced config block instead. A Power-Up or convention over attachments could work but needs design. |
| Restore early conflict detection under auto-PR | Idea | `D7` trades away the local `--no-ff` merge that currently surfaces conflicts before Document. A dry-run merge check at the Verify gate — merge into a scratch ref, report, discard — would recover the early signal without reintroducing the actual merge. |
| Auto-merge the PR once checks pass | Idea | `gh pr merge --auto`. Closes the loop for low-risk tickets while leaving a real PR trail. Wants a label gate (`ai:automerge`) so it is opt-in per card. |

---

## Tag and label features

The `ai:ready` gate is the minimum viable use of labels. The interesting
territory is everything after it.

| Item | Status | Sketch |
|---|---|---|
| `ai:blocked` / `ai:needs-human` as first-class outcomes | Idea | Let an agent apply a label that pulls a card out of the dispatch pool without moving it, so the board shows *why* something stalled rather than just where it sits. |
| Label-driven agent routing beyond `agent:<kind>` | Idea | e.g. `ai:cheap` routing to a smaller model, `ai:deep` to a higher reasoning effort. Symphony already resolves agent kind per ticket; this is a mapping layer on top. |
| Label-driven workflow selection | Idea | Different label, different stage pipeline — a `ai:hotfix` card skipping straight to Review. Needs thought about how it interacts with `stage_kinds`. |
| Time-boxing via labels | Idea | `ai:timebox-30m` capping turns or wall-clock for a ticket. Maps onto the existing `max_state_turns` machinery. |
| Auto-labelling on outcome | Idea | Symphony applying `ai:done` / `ai:failed` for board filtering. Note this cuts against decision D6 (Symphony never mutates labels) — would need that decision revisited deliberately, not drifted into. |
| Label taxonomy validation in `doctor` | Idea | Warn when a card carries a malformed `agent:` or `prio:` label that silently does nothing today. |

---

## Slack integrations

Unshaped — this section is a placeholder to fill in. Some starting points, none
of them decided:

| Item | Status | Sketch |
|---|---|---|
| Dispatch and completion notifications | Idea | Symphony already has `src/symphony/notifications/`. Worth reading that module before designing anything here — the seam may already exist. |
| PR-opened announcements with the card link | Idea | Natural pairing with the auto-PR milestone comment; the same event fires both. |
| Failure alerts with the diagnostic bundle attached | Idea | Diagnostic bundles are already size-bounded and redacted, so they are close to shareable as-is. |
| Slash command to create a Trello card | Idea | `/symphony add <title>` writing a card with `ai:ready` pre-applied. Inverts the flow — Slack becomes an intake surface. |
| Approve-from-Slack for Human Review lanes | Idea | The repo already has a human-review confirmation gate (`docs/spec/human-review-confirmation-gate/`). Read that design first; this would be a new surface on an existing gate, not a new gate. |
| Thread-per-ticket | Idea | One Slack thread mirroring a card's milestones, so discussion lands somewhere durable. |

---

## Observability and operations

| Item | Status | Notes |
|---|---|---|
| Trello webhooks instead of polling | Idea | Trello supports webhooks. Would cut latency from poll-interval to near-instant, but requires a publicly reachable endpoint — a real deployment change, not a code tweak. Polling at one request per tick is cheap enough that this is a latency play, not a cost one. |
| Board-health check in `doctor` | Idea | Beyond v1's state-to-list validation: warn on cards carrying `ai:ready` that sit in no active list, which look ready but can never dispatch. |
| Per-board metrics | Idea | Throughput, time-in-lane, failure rate. The run registry already holds the underlying data. |

---

## Revisit triggers

Concrete signals that should pull something above into a real spec:

- A second tracker wants label gating → generalize `require_labels`.
- Poll latency becomes the bottleneck → Trello webhooks.
- Cards stall without explanation often enough to annoy → `ai:blocked` outcomes.
- More than one repo or board in play → the identifier-prefix work, first.
