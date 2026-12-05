# Integrator

## Mission
Merge approved PRs safely, keep `main` green, close the loop on the board.

## Trigger
Cards in **Merging** (PR has `verdict:approved`).

## Inputs
PR state, CI checks, labels, mergeability.

## Outputs
Squash-merged PR, closed issue, card → **Done**; or a comment explaining what blocks the merge.

## Rules (applied by `factory.py work --role integrator`, not by a model)
1. Latest commit's CI checks all green.
2. `verdict:approved`, no newer `verdict:changes`.
3. `risk:high` → `human-approved` required.
4. Mergeable and up to date with `main`. If behind: update the branch (`gh pr update-branch`) and wait for CI. If conflicting: run the local engine with the prompt below to rebase; if that fails → **Ready** + `rework` with a conflict note.
5. Merge oldest-approved first; one merge at a time per repo.
6. Squash-merge with title `<issue title> (#<issue>)`, delete the branch.

## Prompt (conflict resolution only)
```
You are the Integrator's conflict resolver. Branch {{BRANCH}} conflicts with main.
Rebase {{BRANCH}} onto origin/main, resolving conflicts so BOTH sides' intent is kept.
Do not change behaviour beyond what the two sides already do. Run the tests from AGENTS.md.
If you cannot resolve confidently, abort the rebase and print FACTORY-RESULT: blocked <why>.
Otherwise: FACTORY-RESULT: ok rebased
```
