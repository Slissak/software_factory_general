# 06 · Review and quality gates

Quality comes from many cheap checks, not one heroic review.

## The gates

| # | Gate | Enforced by | Blocks |
|---|---|---|---|
| G1 | Definition of Ready | Groomer | Backlog → Ready |
| G2 | Builder self-check: tests pass locally, criteria ticked, `FACTORY-RESULT: ok` | Builder prompt + worker script | Opening PR as ready (else draft) |
| G3 | CI: lint, type-check, tests, build | `factory-gates.yml` | Merge |
| G3b | Test integrity: existing tests append-only, no new skips, code changes come with tests that fail without them | `factory-gates.yml` + `.github/scripts/test-integrity.sh` | Merge |
| G4 | PR hygiene: links an issue (`Closes #N`), ≤ size limit, template filled | `factory-gates.yml` | Merge |
| G5 | Cross-engine review verdict | Reviewer | Merge |
| G6 | Human approval for `risk:high` | Human adds `human-approved` | Merge |
| G7 | Milestone acceptance test | Verifier | Starting next milestone's build |

## Test integrity (G3b)

Builders write the tests that grade their own work, so a builder could make CI green by changing the tests instead of the code, or by writing tests that pass whether or not the change works. Published studies of coding agents with editable tests found a large share of "resolved" tasks were really gamed tests. `test-integrity` closes the cheapest paths, deterministically:

| Check | Fails when | Escape hatch |
|---|---|---|
| Append-only tests | A PR changes or deletes lines in, removes, or renames a test file that is on `main` | `tests-change-ok` (human only; the PR becomes `risk:high`, so it also needs `human-approved`) |
| No new skips | Added test lines contain skip / only / xfail markers | `tests-change-ok` |
| Test target | A PR changes code and the repo has no `make test` target | — (add one; the walking-skeleton PR does) |
| Code comes with tests | A PR changes code but adds or extends no test file | `no-new-tests` (set by the Slicer for refactors, chores, dependency bumps) |
| Tests aren't vacuous | With the PR's code changes reverted and its tests kept, `make test` still passes | `no-new-tests` |

The labels count on the PR or on the issue it closes. The workflow runs the script from the **base** branch, so a PR cannot weaken its own gate, and `.github/scripts/` is a high-risk path.

Limits: it does not prove the new tests are *good*, only that they test the change. Adding a test that a builder can still satisfy with a shortcut is the reviewer's to catch (see policy below). Test files are found by path (`TEST_PATHS_REGEX` in the script); adjust it per stack.

## Review policy

The Reviewer must:

1. Read the issue's acceptance criteria and check each one against the diff and tests: each criterion needs a test that would fail if the behaviour broke.
2. Check `AGENTS.md` conventions (structure, naming, error handling, logging).
3. Look for: missing tests, unhandled errors, secrets, unnecessary dependencies, scope creep (changes not asked for), dead code, security issues (injection, unsafe file/shell use).
4. Run the tests locally in a worktree if the engine can.
5. Give **one verdict**:
   - `verdict:approved` – may include non-blocking nits;
   - `verdict:changes` – a numbered list of required changes, each concrete.
6. Never rewrite the PR itself. Reviewers comment; builders change.

Severity words used in comments: **blocker** (must fix), **should** (fix unless there's a reason), **nit** (optional).

## Merge policy

The Integrator merges (squash) when **all** are true:

- CI checks green on the latest commit,
- `verdict:approved` and no later `verdict:changes`,
- no unresolved blocker comments,
- `risk:high` → also `human-approved`,
- the branch is up to date with `main` (Integrator rebases if needed and lets CI re-run).

## GitHub plan note: branch protection

On **GitHub Free for organizations**, branch protection rules and rulesets only work on **public** repositories; private repos need GitHub Team (or higher). Options:

| Option | What you get |
|---|---|
| Make the product repo public | Real required checks and reviews on `main` |
| Upgrade the org to Team | Same, for private repos |
| Stay Free + private (convention) | `factory-gates` still runs and the Integrator only merges when gates pass, but nothing *technically* stops a push to `main`. Mitigate: agents' rules forbid it, the worker script refuses to push to `main`, and a `main-guard` job in `factory-gates.yml` flags direct pushes so a human can revert. |

Start with the convention if you must; upgrade once more than a few people or agents push to the repo.

## When review goes wrong

- **Ping-pong** (3 rework cycles) → Needs Human. Usually the issue was under-specified; fix the issue, not the code.
- **Rubber-stamping** (reviewer approves everything) → the weekly report tracks "approved PRs later reverted or bug-fixed within 7 days" per reviewer engine. If high, tighten the reviewer prompt or move that engine off reviews.
- **Disagreement between engines** → a human decides; record it in `AGENTS.md` if it's a convention.
