# Oh-my-symphony: current setup and roadmap

Jan 1, 2027 · Marty. Living version: the Claude doc "Oh-my-symphony: current setup and roadmap" (comments and edits happen there; this file is the reviewed snapshot).

## Summary

Oh-my-symphony (oms) already runs the happy path at MVP level: a Trello card labelled `ai:ready` is picked up, built in a git worktree by Claude Code, pushed as a GitHub PR when it reaches Q/A, and announced in Slack. What is missing is everything that makes it trustworthy unattended: it runs as a detached process on one laptop, Slack is one-way (a webhook), questions and blocks end in a Trello comment plus a ping, and UI screenshots are desktop-only and optional.

The roadmap closes those gaps in six milestones:

1. **M1 Always on.** oms runs under a supervisor on a dedicated host, restarts itself, and reports its own health.
2. **M2 Pickup and status you can trust.** Label pickup, In Progress marking and card write-back are reliable and visible; workers run against a local database, and prod migrations follow a fixed checklist.
3. **M3 Ready for review means tested.** A PR only announces "ready" when tests, build and QA evidence pass, with a fixed PR body.
4. **M4 UI evidence by default.** Every UI ticket ships desktop and mobile screenshots in the PR.
5. **M5 Two-way Slack.** A thread per ticket; oms asks questions there and resumes from the engineer's reply.
6. **M6 Clean blocked handoff.** When stuck, oms pushes the branch, posts a summary and the blocker, and steps away so an engineer can take over.

Future ideas, ranked by impact and effort, are proposed as M7 quick wins, M8 review loop and M9 confidence after merge.

## Current setup

oms is a Python daemon (`symphony`, in `repos/oh-my-symphony`, last commit `93608a2` "Slack notifications carry ticket and PR links") driven by `WORKFLOW.trello.md` in the MeetSona repo. It polls the Trello board every 30 s and owns every side effect; the agents only write code, tests and card comments.

### Components

| Part | Where it lives | What it does today |
| --- | --- | --- |
| Orchestrator | `src/symphony/orchestrator/` | Polls the tracker, schedules up to 2 agents at once, enforces turn and token budgets, rewinds and retries (3 attempts), escalates to Human Review |
| Trello adapter | `src/symphony/trackers/trello.py` | One REST read per tick; dispatches cards whose list is active and that carry `ai:ready`; moves cards between lists; posts comments; parses an optional `yaml symphony` block for `blocked_by` and skills |
| Worktrees | `scripts/symphony-setup-worktree.sh`, hooks in the workflow | One worktree per ticket under `~/symphony_workspaces/meetsona`, branch `symphony/TRL-<n>` off `origin/main`; every turn is committed as a `wip:` commit and squashed at the end |
| Agent backend | `claude -p --output-format stream-json` | Claude Code with superpowers skills (brainstorming, executing-plans), resumes its session across turns; 7 other backends are configured but unused |
| Stage prompts | `MeetSona/docs/symphony-prompts/linear/` | Quick Fixes triages, In Progress plans and builds with TDD, Q/A reviews, tests and merges, Done records the delivery |
| Auto PR | `src/symphony/auto_pr.py` | When a card enters Q/A the host pushes the branch, runs `gh pr create` against `main` and comments the PR link on the card |
| Slack | `src/symphony/notifications/slack.py` | One incoming webhook; posts a templated line when a card enters Human Review, Q/A or Done, with card and PR links |
| Artifacts | `src/symphony/artifacts.py` | Files the agent drops in the artifacts folder are copied onto the Trello card after each turn |
| Service and UI | `symphony service start/stop/restart`, `symphony tui`, JSON API on port 9999 | Starts the orchestrator as a detached background process with a lock file and a run record |

### Board lanes

| Trello list | Role | Turn budget |
| --- | --- | --- |
| Quick Fixes | Triage: ready to build, or Human Review with the missing input | 5 |
| In Progress | Brainstorm, plan, TDD build, self-critique; `ui` cards take screenshots | 25 |
| Q/A | Review, QA, merge gate; host opens the PR; `ui` cards post screenshots to the PR | 15 |
| Human Review | Every escalation: triage gaps, budget exhausted, merge conflicts, environment blocks | terminal |
| Done | Verified complete | terminal |

### What works at MVP level

- A labelled card is dispatched, built in its own worktree and branch, and pushed as a PR against `main`.
- The card gets a dispatch comment with the branch name and a comment with the PR link.
- Slack gets a line with card and PR links on Q/A, Human Review and Done.
- Cards with the `ui` label get Playwright screenshots of the changed screens, posted as one PR comment.
- A stuck agent ends in Human Review with a `## Human Review` comment stating the question and options.

### Known limits

- The service is a detached process on Marty's Windows laptop: no restart on crash, reboot or sleep, and nothing alerts when it stops.
- Slack is a webhook: oms can post but cannot read replies or use threads.
- Questions go to a Trello comment; the engineer must answer on the card and drag it back to In Progress by hand.
- Screenshots run only for cards labelled `ui`, at one viewport, with no mobile capture.
- The Q/A ping fires when the card enters Q/A, before review and tests have passed, so "in Q/A" is not yet "tested".
- Human Review does not guarantee the branch is pushed or that the summary says what an engineer needs to take over.

## Target operating model

Every tagged card ends in one of two places: a tested PR ready for review, or a pushed branch with a handoff an engineer can pick up.

```mermaid
flowchart LR
    A[Card tagged ai:ready] --> B[oms moves card to In Progress]
    B --> C[Build and test in a worktree]
    C --> D[Host test gate + desktop, mobile shots]
    D -- a check fails: fix and rerun --> C
    D -- all green --> E([PR ready for review, Slack thread post])
    C -- needs input --> Q[Question in the ticket's Slack thread]
    Q -- engineer replies --> C
    Q -- completely blocked --> H[Branch pushed, handoff in thread]
    H -- hands off --> X[Engineer takes over]
```

The host, not the agent, owns every outward step: moving the card, pushing, opening the PR and posting in Slack.

1. **Always on.** oms runs as a supervised service and polls the board around the clock.
2. **Pickup.** A card with `ai:ready` in an active list is dispatched; oms moves it to In Progress and opens a Slack thread for it.
3. **Build.** The agent plans and builds with TDD in its own worktree on `symphony/TRL-<n>`.
4. **Prove it.** A host-run gate runs typecheck, tests, lint and build; UI changes get desktop and mobile screenshots.
5. **Happy path.** The PR is marked ready with test results and screenshots in its body, and the thread says it is ready for review.
6. **Questions.** The agent asks in the ticket's thread and parks; an engineer's reply becomes context and the work resumes.
7. **Blocked.** oms pushes the branch, posts a summary and the blocker in the thread, and releases the card to the engineer.

## Gap analysis

The build loop is done; the gaps are in uptime, the meaning of "ready", and everything that needs Slack to talk back.

| Capability | Today | Target | Milestone |
| --- | --- | --- | --- |
| Runs at all times | Detached process on a laptop; dies on reboot or sleep, silent when down | Supervised service on a dedicated host, auto-restart, heartbeat and down alert; local mode kept for development | M1 |
| Picks up tagged cards | `ai:ready` in an active list, polled every 30 s | Same gate, plus a doctor check for cards that can never dispatch | M2 |
| Marks the card in progress | Agent moves the card itself via the REST API; host posts a dispatch note | Host moves the card to In Progress at dispatch and assigns an oms member, so the board never lags | M2 |
| Builds in a worktree | Done: one worktree and branch per ticket off `origin/main` | Unchanged; add cleanup of stale worktrees and port allocation per worker | M2 |
| Database for worker runs | Worktree env is copied from the host checkout and points at the hosted prod project | Local Supabase per oms machine, enforced by a host guard; prod migrations applied by an engineer from a checklist | M2 |
| Opens a GitHub PR | On entering Q/A, before Q/A has run | Draft PR on entering Q/A, marked ready only when Q/A passes | M3 |
| "Thoroughly tested" | Prompt asks for tests; nothing checks the result before the ping | Host-run gate: typecheck, unit and integration tests, build, lint; results in the PR body | M3 |
| Slack "ready for review" | Fires on entering Q/A | Fires only after the M3 gate passes, in the ticket's thread | M3, M5 |
| UI screenshots | Only with the `ui` label; one viewport | Any diff under `client/` triggers desktop 1440 and mobile 375 captures, embedded in the PR | M4 |
| Questions in Slack | `## Human Review` card comment plus a one-way ping | Thread per ticket; oms asks there, waits, and resumes with the engineer's reply as context | M5 |
| Blocked handoff | Lands in Human Review; branch may not be pushed | Branch always pushed, draft PR, thread post with summary, blocker and how to take over; oms stops touching the card | M6 |

## Milestones and plans

M1 comes first because nothing else matters if oms is down. M2 and M3 harden the existing loop; M5 is the largest piece of new work and M6 builds on it.

### M1 Always on

Goal: oms runs 24/7 without anyone starting it, and someone hears about it within 5 minutes when it stops.

oms supports two run modes from the same workflow file. **Local** is `symphony service start` or `symphony tui` on a developer machine, as today, for trying changes to oms or running a few cards by hand. **Deployed** is the supervised host below, for 24/7 operation. Only the host, the secrets file and the supervisor differ; the local database setup in M2 applies to both.

- [ ] Choose the host: a small always-on Linux VM or a dedicated Mac mini (see open questions); install Node, Python, `gh`, Claude Code, Playwright browsers.
- [ ] Run `symphony` under a supervisor (systemd on Linux, launchd on macOS) with restart on failure and start on boot; keep `symphony service` for local use.
- [ ] Give oms its own identities: a GitHub machine user or app, a Trello member, a Claude Code login or API key, all in a secrets file outside the repo.
- [ ] Heartbeat: a health endpoint on the JSON API plus an external check (cron or uptime monitor) that posts to Slack when the poll loop stops ticking.
- [ ] Crash safety: confirm `crash_continuation` resumes in-flight tickets after a restart; document the recovery runbook.
- [ ] Pin the oms version the MeetSona workflow expects, and add an upgrade procedure.

Exit criteria: the host reboots and oms resumes its open tickets with no human step; killing the process produces a Slack alert.

### M2 Pickup and status you can trust

Goal: the board always shows what oms is doing.

- [ ] At dispatch the host, not the agent, moves the card to In Progress and adds the oms member, then posts the dispatch note with branch and worktree.
- [ ] Doctor warns on `ai:ready` cards sitting in a list oms never reads, and on malformed `agent:` or `prio:` labels.
- [ ] Per-worker port allocation so two parallel UI tickets never fight over dev-server ports.
- [ ] Sweep stale worktrees and branches for cards that are Done or archived.
- [ ] Decide what removing `ai:ready` mid-run means (stop or finish) and implement it.

#### Local database for oms work

Today `server/.env` in every worktree points at the hosted production Supabase project, so a worker's tests or dev server read and write real customer data. Every oms run moves to a local database.

- [ ] Run a local Supabase on every machine that runs oms (`supabase start`), in both local and deployed modes.
- [ ] Rebuild it from `supabase/migrations` plus `supabase/seed.sql` on a schedule and before each batch, so it tracks the prod schema; first fix the out-of-order 2026-04 migration that makes `supabase db reset` fail on `main`.
- [ ] Add a local-database mode to `scripts/setup-worktree.sh` that writes the local `SUPABASE_URL` and keys into the worktree's `server/.env` and `client/.env*`, and make oms always use it.
- [ ] Host guard in `before_run`: refuse to start a turn when the worktree's `SUPABASE_URL` is not local, the same way the board-root symlink is checked today.
- [ ] Seed test accounts for tests and screenshots: a solo owner, a Team owner with a managed speaker, and an admin.
- [ ] Run the server integration tests (`npm run test:integration --workspace=server`) against the local database in the M3 gate.
- [ ] A ticket that needs a schema change writes a new migration file and applies it locally with `supabase migration up`; it never connects to the hosted project.
- [ ] The PR body gets a fixed Migrations section: each file by name, in deploy order, marked additive (before the code) or constraint (after the code), plus new env vars and any rollback hazard. The M3 gate fails a PR that adds a migration without this section.
- [ ] oms never holds production database credentials; only engineers do.

#### Prod migrations before deployment

A merge to `main` deploys, so an engineer applies prod migrations by hand around the merge. When a PR contains migrations, the Slack "ready" post and the PR body both carry this checklist.

1. Review the PR's Migrations section against `docs/operations/deploy-and-release.md`.
2. Check that prod is healthy and no long job is running, per the pre-merge checks.
3. Add any new env vars to the DigitalOcean app, with Encrypt ticked for secrets.
4. Apply the additive migrations to prod one file at a time, by name, with `supabase db push` on the direct database URL, never the pooler.
5. Confirm each change landed with a read-only query.
6. Merge the PR; that is the deploy. Watch the deploy and the logs.
7. Apply the constraint migrations after the code is live, and soak destructive drops for at least a day first.
8. Record the migrations and their order in `docs/operations/deploy-history.md`, and post "migrated and deployed" in the ticket's thread.

Exit criteria: 10 consecutive cards show In Progress within one poll of being labelled, with no manual card moves, and none of them touched the hosted database.

### M3 Ready for review means tested

Goal: a "ready for review" message is a promise, backed by host-run checks.

- [ ] Open the PR as a draft on entering Q/A; mark it ready for review only when Q/A ends green.
- [ ] Host-run gate after the agent's Q/A: `npm run typecheck`, `npm test`, `npm run lint --workspace=client` and `npm run build` in the worktree; a failure rewinds to In Progress with the output.
- [ ] Fixed PR body template: summary, linked card, acceptance tests with results, commands run and their counts, screenshots, risks, how to test manually.
- [ ] Watch GitHub CI on the PR; a red check rewinds the ticket instead of announcing it.
- [ ] Move the Slack "ready" message from the Q/A transition to the moment the PR is marked ready.

Exit criteria: every ready PR for a month has green CI and a complete body; no ready ping goes out for a PR that later fails CI.

### M4 UI evidence by default

Goal: reviewers see every UI change at desktop and mobile size without running anything.

- [ ] Trigger capture on any diff under `client/` or `shared/`, not only on the `ui` label (keep the label as a manual override).
- [ ] One host-owned Playwright script that captures each affected route at 1440×900 and 375×812, after state always, before state from `main` when cheap.
- [ ] Agents name the affected routes in a manifest; the script reads it, signs in with a test account and handles dev builds only.
- [ ] Embed the screenshots in the PR body as a desktop and mobile table, and attach the two key images to the Slack thread.
- [ ] Fail the M3 gate when a UI ticket has no screenshots or a capture shows an error page.

Exit criteria: every PR touching `client/` has paired desktop and mobile screenshots for each changed screen.

### M5 Two-way Slack

Goal: oms and engineers talk in one thread per ticket, and a reply unblocks the work.

- [ ] Replace the webhook with a Slack app (bot token, Socket Mode so no public endpoint is needed); scopes for posting, threads and reading replies in one channel.
- [ ] Create a thread per ticket at dispatch and store its id on the run record; every milestone (dispatched, PR draft, ready, blocked, done) posts in that thread.
- [ ] New lane state for waiting on a human (a `Needs Input` list or an `ai:waiting` label): the agent posts its question, options and default in the thread and the ticket parks without burning turns.
- [ ] Replies from allowed engineers are appended to the ticket context, and the ticket resumes in the lane it left.
- [ ] A small command set in the thread: `go`, `stop`, `retry`, `take over`, `approve`.
- [ ] Reminder after a set time with no reply; never guess past a question.

Exit criteria: an engineer answers a question in Slack and the PR ships with that answer applied, with no one touching Trello.

### M6 Clean blocked handoff

Goal: when oms cannot finish, an engineer can pick the work up in under 5 minutes.

- [ ] Define "completely blocked": budget or attempts exhausted, environment failure, merge conflict it cannot resolve, or an engineer's `take over`.
- [ ] The host always commits and pushes the branch and opens or updates a draft PR before handing off.
- [ ] Handoff post in the thread and on the card: what was asked, what is done, what is blocking, last error output, branch and PR links, and the exact commands to continue locally.
- [ ] oms releases the card: moves it to Human Review, removes the oms member, stops dispatching it until an engineer re-adds `ai:ready`.
- [ ] Engineer can hand it back with `go` in the thread after pushing their own commits.

Exit criteria: three real blocked tickets are taken over from the handoff post alone, with no questions back to the person who filed them.

## Future ideas

The biggest wins for the money are five quick wins that reuse data and hooks oms already has. They cut bad PRs and spend for days of work each, so M7 should follow M3. Placement on the chart is a judgment call, not a measurement.

```mermaid
quadrantChart
    title Five quick wins give the most for the least effort
    x-axis Low effort --> High effort
    y-axis Low impact --> High impact
    quadrant-1 Big bets: M8, M9
    quadrant-2 Quick wins: M7
    quadrant-3 Fill-ins
    quadrant-4 Later
    1 Invariant guard: [0.08, 0.85]
    2 Card template: [0.08, 0.77]
    3 Model routing: [0.08, 0.69]
    4 Weekly digest: [0.32, 0.85]
    5 Warm cache: [0.32, 0.77]
    6 PR comment loop: [0.55, 0.85]
    7 Reviewer agent: [0.55, 0.74]
    8 Preview deploys: [0.75, 0.77]
    9 Post-deploy watch: [0.75, 0.66]
    10 Slack intake: [0.08, 0.35]
    11 Auto-rebase: [0.08, 0.27]
    12 Replay evals: [0.55, 0.35]
    13 Auto-split cards: [0.75, 0.27]
```

### M7 Quick wins

- **1 Invariant guard.** A host check in the M3 gate scans the diff for the review red flags in MeetSona's CLAUDE.md: a bare `.from('speakers')`, `user_metadata` auth claims, raw hex in components, `console.log` in server code, a new RLS table without the agent-token guard. It catches repo-specific mistakes a general reviewer misses.
- **2 Card template and readiness score.** A Trello card template asks for goal, acceptance criteria, screens touched and out of scope. Triage scores the card, and a weak card gets one Slack question instead of a wasted build.
- **3 Model routing by difficulty.** The In Progress plan already rates each ticket trivial, standard or complex. Send trivial work to a cheaper model, keep the strongest for complex work, and let an `ai:deep` label override.
- **4 Weekly digest.** A Monday Slack post from the run registry: cards shipped, PRs merged as-is versus reworked, rewinds, blocked reasons and tokens per card. It shows where the next fix pays off.
- **5 Warm dependency cache.** New worktrees start from a nightly cache of `node_modules` and the built `shared/` package instead of a cold `npm ci`, saving minutes on every ticket.

### M8 Review loop

- **6 PR review-comment loop.** Comments an engineer leaves on the GitHub PR go back to the ticket. oms fixes them, pushes, replies and resolves each thread, so review stays a conversation and does not end in a takeover.
- **7 Independent reviewer agent.** A fresh-context agent reviews the diff against the card before the PR is marked ready, and its findings rewind the ticket to In Progress.

### M9 Confidence after merge

- **8 Preview deploys.** Each PR gets a preview of the client, and of the API if the cost allows, so reviewers click through without checking out the branch.
- **9 Post-deploy watch.** After a merge, oms watches Datadog and PostHog for an hour for new errors on the routes it touched. It posts the result in the thread and opens a bug card on a regression. It needs a read-only Datadog key.

### Fill-ins and later

- **10 Slack intake.** A Slack command or message action creates a card with `ai:ready` already applied.
- **11 Auto-rebase.** Open oms branches rebase when `main` moves, so conflicts show up early; this is the dry-run merge idea from the oms roadmap.
- **12 Replay evals.** A fixed set of past cards reruns after each change to oms or its prompts, catching regressions in oms itself.
- **13 Auto-split large cards.** A complex card is broken into child cards that run in order through oms's existing opt-in dependency scheduling.

## Risks and open questions

### Risks

| Risk | Why it matters | Mitigation |
| --- | --- | --- |
| Worktree dev servers write to production | MeetSona's `server/.env` points at the hosted Supabase project, so a worker's `npm run dev` reads and writes prod data | Every worker uses a local Supabase and a host guard refuses the hosted project (M2), before M4 makes screenshots routine |
| Agent credentials reach too far | Workers hold Trello, GitHub and Slack tokens in their environment | Scoped machine accounts (M1); host owns every push and post; agents only ever push their own branch |
| A Slack reply steers an agent | Thread text becomes agent context | Allowlist engineers; treat replies as data; commands are parsed by the host, not the agent |
| Cost runs away unattended | Two agents at up to 500M tokens per lane | Keep per-lane budgets; daily spend report in Slack; parking on questions stops turn burn |
| Auto-PR shows conflicts late | D7 dropped the local merge that caught conflicts before Q/A | Dry-run merge at the Q/A gate (already on the oms roadmap) |

### Open questions

- [ ] Host for M1: a cloud VM (cheapest, but Playwright and Claude Code login need setup) or a Mac mini on the office network?
- [ ] Waiting for a human: a new `Needs Input` Trello list, or an `ai:waiting` label on the current list?
- [ ] Which Slack channel, and who is allowed to direct oms from a thread?
- [ ] Should M4 screenshots sign in as a seeded test account, and which plan tier should it have?
- [ ] Beyond the local database, should a staging Supabase project be added for checking migrations before they reach prod?
