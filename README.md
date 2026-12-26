# Software Factory

A general-purpose, AI-agent software factory. You describe what to build in one paragraph; the factory turns it into an approved plan, a GitHub repo, a kanban board full of PR-sized tasks with points, and then a team of agents moves those tasks across the board — building, reviewing, merging — while humans only make architecture and approval decisions.

It is built to run on **subscriptions and local models, not shared API keys**: every human runs workers on their own machine with their own login (Claude Code, Codex/ChatGPT, or a local model in LM Studio). GitHub is the only shared state.

```
 one paragraph ──► Intake ──► Brief ──► Architect + humans ──► Plan (approved)
                                                                   │
                                                                Slicer
                                                                   ▼
  Inbox → Backlog → Ready → In Progress → In Review → Merging → Done
            ▲ Groomer   ▲ Builders (local / Claude / Codex)   ▲ Integrator
            └──── Janitor releases stale claims ──── Reviewers (other engine)
```

## Start here

| If you want to… | Read |
|---|---|
| Understand the idea in 5 minutes | [docs/00-overview.md](docs/00-overview.md) |
| See how the parts fit | [docs/01-architecture.md](docs/01-architecture.md) |
| Know what each board column means | [docs/02-board-and-workflow.md](docs/02-board-and-workflow.md) |
| Meet the agents | [docs/03-agents.md](docs/03-agents.md) and [agents/](agents/) |
| Go from a paragraph to a backlog | [docs/04-intake-to-backlog.md](docs/04-intake-to-backlog.md) |
| Decide which model does what | [docs/05-routing-and-capacity.md](docs/05-routing-and-capacity.md) |
| Keep quality high | [docs/06-review-and-quality-gates.md](docs/06-review-and-quality-gates.md) |
| Keep it safe | [docs/07-security-and-safety.md](docs/07-security-and-safety.md) |
| Measure and improve it | [docs/08-metrics-and-improvement.md](docs/08-metrics-and-improvement.md) |

## How-tos (do these in order the first time)

1. [Set up GitHub (org, repo, board, labels)](howto/01-github-setup.md)
2. [Prepare a worker machine](howto/02-worker-machine-setup.md)
3. [Add a Claude Code worker](howto/03-claude-code-worker.md)
4. [Add a Codex (ChatGPT) worker](howto/04-codex-worker.md)
5. [Add a local-model worker (LM Studio)](howto/05-local-model-worker.md)
6. [Start a new project from one paragraph](howto/06-start-a-new-project.md)
7. [Run worker shifts day to day](howto/07-run-worker-shifts.md)
8. [Make human decisions (ADRs, approvals)](howto/08-human-decisions.md)
9. [Add or change an agent](howto/09-add-or-change-an-agent.md)
10. [Troubleshooting](howto/10-troubleshooting.md)
11. [First live run on a trial repo](howto/11-first-live-run.md) — do this once before pointing workers at a real product
12. [Run the factory unattended](howto/12-run-unattended.md)

## What's in the box

```
docs/        concepts and policies
howto/       step-by-step guides
agents/      one prompt file per agent (mission, inputs, outputs, rules)
factory/     factory.yml config + bin/ scripts (bootstrap, worker loop, claims)
templates/   files copied into every product repo (AGENTS.md, issue/PR templates, workflows, brief/plan/ADR)
```

## What's automated today

| Part | State |
|---|---|
| Bootstrap repo, labels, board (one per product) | ✅ `factory/bin/bootstrap-github.sh` |
| Claims, handoffs, pace limits, cooldown | ✅ `factory.py work` |
| Builder, Reviewer, Integrator, Groomer loops | ✅ `factory.py work --role …` |
| Reviews, builds and merges with nobody at the keyboard | ✅ `factory/bin/autopilot.py`, next to `local-worker.sh` |
| Intake, Architect, Planner, Slicer, Verifier, Scribe | ✅ on demand: `factory.py run --role …` (humans trigger them) |
| Quality gates + main-guard | ✅ `templates/.github/workflows/factory-gates.yml` |
| Test integrity (no editing/skipping existing tests, no vacuous tests) | ✅ `templates/.github/scripts/test-integrity.sh`, run by `factory-gates` |
| Janitor (stale claims, unblocking, reminders) | ✅ hourly Action in this repo |
| Weekly metrics report, daily worker summaries | ⏳ described in docs; first tasks to build *with* the factory |
| Splitting big cards, verifying milestones, slicing the next one | ✅ `factory/bin/planning.py`, run by the autopilot once the epic has `plan-approved` |
| Auto-triggering intake, architect and planner | ⏳ manual `run` for now — keeps humans in the loop at the start |

The script has been syntax- and unit-checked but not yet run against a live GitHub org. Its worktree, locking, push checks and the test-integrity gate have tests that use local git repos: `python3 -m unittest discover -s factory/tests`. Do your first run on a throwaway repo with the checklist in [howto 11](howto/11-first-live-run.md).

## Ground rules

1. **GitHub is the single source of truth.** If it isn't on the board, an issue, a PR or a file in the repo, it didn't happen.
2. **Humans decide; agents do.** Humans own architecture, plan approval, high-risk merges and anything irreversible.
3. **Every task fits in one PR** (≤ 5 points, roughly ≤ 400 changed lines).
4. **Nobody reviews their own work** — a reviewer always runs on a different engine than the builder.
5. **No shared secrets.** Each person's model login stays on their own machine.
6. **Finish or hand over.** A worker that is near its usage limit writes a handoff note and releases the task.
