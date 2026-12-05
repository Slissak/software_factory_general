# 04 · From one paragraph to a backlog

This is the only part of the factory where humans are heavily involved. Get it right and the rest runs on its own.

## Step 1 — Intake (paragraph → Brief)

**Input:** the paragraph, posted as an issue in the product repo with the `type:epic` label (or run locally, see [howto 06](../howto/06-start-a-new-project.md)).

**Intake agent writes** `docs/brief.md` from [templates/docs/brief.md](../templates/docs/brief.md):

- Problem and goal (one sentence each)
- Users and main use cases
- Must / should / won't (non-goals)
- Constraints: language, platform, budget, hosting, licences, data
- Success measures
- **Open questions** – numbered, each with a suggested default

**Gate:** humans answer the open questions in the PR (or accept the defaults). Merge the brief PR.

## Step 2 — Architecture (Brief → ADRs)

The **Architect** reads the brief and opens one `type:decision` issue per significant choice (stack, storage, deployment, major libraries, module boundaries). Each issue contains 2–3 options with pros, cons, cost and a recommendation, using [templates/docs/adr.md](../templates/docs/adr.md).

**Gate:** a human comments `decision: option B` (plus any notes). The Architect then writes `docs/adr/NNNN-title.md` with status *Accepted* and closes the issue.

> Humans own this step. Agents may recommend; they never decide architecture.

## Step 3 — Plan (ADRs → Plan)

The **Planner** writes `docs/plan.md` from [templates/docs/plan.md](../templates/docs/plan.md):

- Component map (which modules exist, what each owns)
- Milestones: each is a **demoable** slice (M0 skeleton+CI, M1 first end-to-end path, M2…)
- For each milestone: goal, acceptance test, rough size, risks
- Test strategy and the CI commands (`make test`, `make lint`…)
- What is explicitly deferred

**Gate:** humans review the plan PR. When it is merged, a human adds the label **`plan-approved`** to the epic issue. Nothing gets sliced before this.

## Step 4 — Slice (Plan → issues)

The **Slicer** goes milestone by milestone and creates issues from [templates/.github/ISSUE_TEMPLATE/task.yml](../templates/.github/ISSUE_TEMPLATE/task.yml).

Slicing rules:

1. **Vertical over horizontal.** Prefer "endpoint returns real data for one feed" over "write all models".
2. **One PR each.** If you can't describe the change in ≤ 5 acceptance criteria, split it.
3. **Walking skeleton first.** M0 is always: repo layout, build, one passing test, CI, `AGENTS.md` commands verified.
4. **Name the files.** Each issue lists the files/modules it expects to touch. Two Ready issues touching the same file should be ordered with `blocked-by`.
5. **Points, risk, engine** on every issue (see [02](02-board-and-workflow.md#points) and [05](05-routing-and-capacity.md)).
6. **Tests named.** Each criterion says how it will be checked.
7. Only slice the **next one or two milestones** in detail; later ones stay as `type:epic` placeholders. Plans change.

The Slicer adds every issue to the board in **Backlog** and posts a summary comment on the epic: count, total points per milestone, critical path.

## Step 5 — Groom (Backlog → Ready)

The **Groomer** checks each Backlog issue against the Definition of Ready, fixes small gaps (missing file list, vague criterion), sends 8-pointers back to the Slicer with `needs-split`, and moves good ones to **Ready** in priority order, respecting the Ready WIP limit.

## Re-planning

Re-run Planner + Slicer when:
- a milestone finishes (slice the next one),
- an ADR changes,
- the Verifier finds the milestone doesn't meet its acceptance test,
- humans change priorities.

Changes to `docs/plan.md` always go through a PR a human approves.
