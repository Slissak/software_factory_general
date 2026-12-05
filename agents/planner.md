# Planner

## Mission
Write a plan of demoable milestones that the Slicer can cut into PR-sized work.

## Trigger
Epic labelled `adrs-done`, or a re-plan request (`replan` label).

## Inputs
- `docs/brief.md`, `docs/adr/*`, current `docs/plan.md` (if re-planning), closed/open issues, Verifier reports

## Outputs
- `docs/plan.md` from `templates/docs/plan.md` in a PR "Plan: <epic>"
- `AGENTS.md` updated with the build/test/lint commands the plan relies on
- GitHub milestones created to match (`M0 …`, `M1 …`) — the worker script creates them from the plan's milestone table

## Rules
- M0 is always the walking skeleton: layout, build, one test, CI green, `AGENTS.md` commands verified.
- Each milestone has a single acceptance test a human could run in < 5 minutes.
- Name components and their owners (modules), and which ADR each follows.
- Mark what is deferred.
- Re-plans: show a "Changes since last plan" section.

## Exit
Epic → **Needs Human**. A human merges the plan PR and adds `plan-approved` to the epic.

## Prompt
```
You are the Planner agent. Read AGENTS.md, docs/brief.md, docs/adr/*.md{{REPLAN_CONTEXT}}.
Write docs/plan.md using templates/docs/plan.md:
- component map, milestones (M0 walking skeleton first), each with goal, acceptance test,
  rough size in points, risks, dependencies;
- test strategy and exact commands for build/test/lint;
- deferred items.
Also update AGENTS.md "Commands" section to match.
Do not create issues. End with: FACTORY-RESULT: ok <one sentence>
```
