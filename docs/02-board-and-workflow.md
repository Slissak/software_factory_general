# 02 · Board and workflow

Each column has an **owner agent**, **entry criteria** (what must be true to be here) and **exit criteria** (what must be true to leave).

| Column | Owner agent | Entry criteria | Exit criteria | WIP limit |
|---|---|---|---|---|
| **Inbox** | Intake | Raw idea, bug or request | Has type (`epic`/`task`/`bug`/`decision`) and a one-line goal | – |
| **Backlog** | Slicer / Planner | Linked to a milestone of the approved plan | Has acceptance criteria, points, risk, engine suggestion | – |
| **Ready** | Groomer | Points ≤ 5, dependencies done, files to touch named | A builder can start without asking questions | 2 × number of builders |
| **In Progress** | Builder | Claimed by exactly one worker | PR open, linked, CI green or explained | 1 per worker |
| **In Review** | Reviewer | PR open, CI ran | Verdict: `verdict:approved` or `verdict:changes` | – |
| **Merging** | Integrator | Approved; for `risk:high` also `human-approved` | Merged to `main`, issue closed | – |
| **Done** | Scribe | Merged | Changelog line written | – |
| **Blocked** | Janitor (watches) | Waiting on another issue (`blocked-by #N`) | Blocker closed → back to Ready | – |
| **Needs Human** | Humans | A decision, an approval, or something an agent refused to guess | Human comments a decision and moves the card | – |

## Card lifecycle rules

- A card moves **forward only by its owner agent** (or a human).
- A card moves **back** when:
  - review requests changes → back to **Ready** with label `rework` (the same builder engine gets first dibs);
  - a claim goes stale → back to **Ready** (Janitor);
  - the task turns out bigger than 5 points → back to **Backlog** with label `needs-split`.
- After **3 rework cycles** a card goes to **Needs Human**.
- Anything touching the architecture, a public API, data schemas, security or money → **Needs Human** before build.

## Points

Points measure size *and* uncertainty, not hours.

| Points | Meaning | Typical PR | Who can take it |
|---|---|---|---|
| 1 | Trivial, obvious change | < 50 lines, 1–2 files | Local |
| 2 | Small, clear | < 150 lines | Local |
| 3 | Moderate, some judgement | < 300 lines | Local (low/medium risk) or subscription |
| 5 | Significant, several files | < 400 lines | Subscription |
| 8 | Too big | – | **Split it** |

## Labels

| Group | Labels |
|---|---|
| Type | `type:epic`, `type:task`, `type:bug`, `type:decision`, `type:chore`, `type:docs` |
| Risk | `risk:low`, `risk:medium`, `risk:high` |
| Engine | `engine:any`, `engine:local`, `engine:claude`, `engine:codex` |
| Flow | `rework`, `needs-split`, `blocked`, `needs-human`, `plan-approved`, `human-approved` |
| Verdict | `verdict:approved`, `verdict:changes` |
| Area | `area:<component>` (from the plan) |

`factory/bin/bootstrap-github.sh` creates all of these.

## Definition of Ready

- [ ] Clear goal in one sentence
- [ ] Acceptance criteria as a checklist, each testable
- [ ] Files or modules likely to change are named
- [ ] Points ≤ 5, risk and engine set
- [ ] Dependencies closed (or none)
- [ ] No open design question (else → Needs Human)

## Definition of Done

- [ ] All acceptance criteria met and ticked in the PR
- [ ] Tests added or updated; CI green
- [ ] Reviewed by a different engine; high risk also human-approved
- [ ] Docs / changelog updated if behaviour changed
- [ ] Merged, issue closed, card in Done
