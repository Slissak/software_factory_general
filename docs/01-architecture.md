# 01 · Architecture

## Components

```
┌──────────────────────────── GitHub (shared state) ────────────────────────────┐
│  Factory repo (this kit)        Product repo(s)              Project board     │
│  - agents/*.md                  - code                       - Stage field      │
│  - factory/factory.yml          - AGENTS.md, docs/brief.md   - Points, Risk     │
│  - templates/                   - docs/plan.md, docs/adr/    - Engine           │
│                                 - issues, PRs, Actions                         │
└───────▲───────────────────────────────▲──────────────────────────────▲─────────┘
        │ git / gh                      │ gh                           │ Actions (no AI)
┌───────┴────────┐  ┌───────────────────┴──┐  ┌────────────────────────┴───────┐
│ Worker: Alice  │  │ Worker: Ben          │  │ GitHub Actions                  │
│ Claude Code    │  │ Codex (ChatGPT)      │  │ - factory-gates (CI checks)     │
│ (subscription) │  │ (subscription)       │  │ - janitor (stale claims)        │
└────────────────┘  └──────────────────────┘  │ - (optional) project workflows  │
┌────────────────────────────────────────┐    └─────────────────────────────────┘
│ Worker: Carol's Mac                    │
│ Claude Code → LM Studio (local model)  │
│ + Claude Code (subscription)           │
└────────────────────────────────────────┘
```

### 1. Factory repo
This kit. Holds the agent prompts, config and scripts. Workers check it out once and `git pull` it at the start of each shift, so a prompt change reaches every worker automatically.

### 2. Product repo
One per product. Contains the code plus the factory templates (`AGENTS.md`, issue/PR templates, workflows) and the planning documents (`docs/brief.md`, `docs/plan.md`, `docs/adr/`). Every agent reads `AGENTS.md` first.

### 3. Project board (GitHub Projects)
The work queue. **Each product has its own board.** Fields:

| Field | Type | Values |
|---|---|---|
| Stage | single select (board columns) | Inbox, Backlog, Ready, In Progress, In Review, Merging, Done, Blocked, Needs Human |
| Points | number | 1, 2, 3, 5 (8 = must be split) |
| Risk | single select | Low, Medium, High |
| Engine | single select | Any, Local, Claude, Codex |
| Milestone | (GitHub milestone) | from the plan |

Labels mirror Risk and Engine (`risk:high`, `engine:local`) so plain issue searches and Actions can use them.

### 4. Workers
A worker is one process (`factory/bin/factory.py work …`) on a human's machine, running with **one role** and **one engine**. It:

1. finds the next eligible item for its role,
2. claims it (assignee + claim comment),
3. runs the engine CLI headless with the agent's prompt,
4. pushes results (branch, PR, review, comment),
5. moves the card and releases the claim.

Engines are adapters: `claude` (subscription), `local` (Claude Code pointed at LM Studio), `codex` (ChatGPT subscription). Adding another CLI (e.g. Gemini) is one adapter function.

### 5. GitHub Actions (deterministic, no AI)
- **factory-gates** – lint/test/build on every PR; checks the PR links an issue and stays under the size limit.
- **janitor** – every hour, releases claims older than the timeout and moves the card back.
- Optional board automations (GitHub's built-in project workflows) – e.g. closed issue → Done.

No model credentials ever live in Actions. AI runs only on the humans' machines.

## One board per product

There is **one factory repo with one `factory/factory.yml`**. It is never copied into product repos; product repos only get the templates (`AGENTS.md`, issue/PR forms, CI gates). The file holds:

1. **Shared defaults** — humans, allowed authors, board columns, claim timeout, routing rules (which model may build/review what), limits, high-risk paths.
2. **`products:`** — one entry per product: `name`, `repo`, `project_owner`, `project_number` (its own board). A product can override any default, e.g. its own `routing` or `board.ready_wip`.

```yaml
products:
  - name: news-video
    repo: Slissak/news-video-pipeline
    project_number: 2
    routing:
      builder:
        local: {max_points: 2, risks: [low]}   # stricter for this product only
  - name: next-product
    repo: Slissak/next-product
    project_number: 3
```

`factory.yml` doesn't trigger anything by itself. Workers and the Janitor read it when they run:

- `factory.py work --role builder --engine local --loop` serves **all** products, looking at each board in turn.
- `--product news-video` limits a worker to one product (e.g. to dedicate a subscription to it).
- `factory.py run --role planner … --product news-video` is required when there are several products.
- The hourly Janitor cleans every product's board.

Adding a product = run `bootstrap-github.sh`, paste the entry it prints under `products:`, commit.

## State machine

```
Inbox ──(Intake/Planner)──► Backlog ──(Groomer)──► Ready ──(Builder claims)──► In Progress
                                ▲                    ▲                            │
                                │   (Janitor: stale) └────────────────────────────┤
                                │                                                 ▼
                          (too big: split)                                   In Review
                                                                    (changes) │   │ (approved)
                                                          Ready ◄─────────────┘   ▼
                                                                               Merging ──(Integrator)──► Done
Any column ──► Blocked (dependency) / Needs Human (decision or high risk)
```

## Concurrency and claims

There is no lock server. A claim is:

1. assign the issue to the worker's GitHub user, and
2. post a comment `factory-claim: <worker-id> <utc-timestamp> <nonce>`.

After posting, the worker re-reads the comments. The **earliest claim comment since the last `factory-release`** wins; a loser deletes nothing, just posts `factory-release` for its own nonce and moves on. Claims expire after `claims.timeout_minutes` (default 120) (keep this above the engines' `timeout_minutes`, so a live job is never released). The claim parser also accepts `factory-heartbeat` comments, for long jobs, if you add them later.

## Where things are written

| Artifact | Location |
|---|---|
| Brief, plan, ADRs | product repo `docs/` (via PR, human-approved) |
| Tasks | issues on the product repo, on the board |
| Code | branches `f/<issue>-<slug>` → PR |
| Reviews | PR review or `verdict:*` label + review comment |
| Handoffs | comment on the issue starting `factory-handoff:` |
| Run logs | worker machine `~/.factory/logs/` (not committed) |
| Metrics | weekly issue `Factory report – <week>` created by the Pace keeper |
