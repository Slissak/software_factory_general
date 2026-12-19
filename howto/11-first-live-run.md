# How-to 11 · First live run (a trial repo, about an hour)

The worker script has unit tests, but its GitHub side (claims, board moves, PRs, reviews, merges) has never run against a real org. Do this once, on a throwaway repo, before pointing workers at a real product. Every step says what you should see; the first one that doesn't match is the first bug to fix.

You need: a machine set up per [howto 02](02-worker-machine-setup.md), with the `local` engine ([05](05-local-model-worker.md)) and the `claude` engine ([03](03-claude-code-worker.md)) in `~/.factory/worker.yml`, and `gh` logged in with the `project` scope.

Keep a terminal on `~/.factory/logs/` and the trial board open side by side.

## 1. Create the trial repo and board (5 min)

```bash
cd ~/factory && git pull
factory/bin/bootstrap-github.sh <ORG> factory-trial --private
```

Add the printed entry to `products:` in `factory/factory.yml` with `name: trial`. Don't commit it yet; it only needs to be on this machine.

**Check:**
- [ ] The repo exists, with `AGENTS.md`, `.github/workflows/factory-gates.yml` and `.github/scripts/test-integrity.sh` on `main`.
- [ ] The labels exist, including `no-new-tests` and `tests-change-ok`.
- [ ] `python3 factory/bin/factory.py status --product trial` prints the board's columns with zeros, plus your engines as `ready`.

In the trial repo's `AGENTS.md`, set the Test command to `make test`. Commit that on `main`; it's the only manual edit.

## 2. Issue 1: walking skeleton, local builder (15 min)

Create an issue in `factory-trial`:

> **Title:** Walking skeleton: greet() and a `make test` target
>
> **Goal:** The repo has one function and a test suite that CI runs.
>
> ### Acceptance criteria
> - [ ] `src/trial/hello.py` has `greet(name)` returning `"Hello, <name>!"`
> - [ ] `make test` runs `python3 -m unittest discover -s tests -v` and passes
> - [ ] `tests/test_hello.py` tests `greet("Ada") == "Hello, Ada!"`
>
> ### Files likely to change
> - `Makefile`, `src/trial/__init__.py`, `src/trial/hello.py`, `tests/test_hello.py`

Label it `type:task`, `risk:low`, `engine:local`. Add it to the board, then:

```bash
python3 factory/bin/factory.py move --product trial --issue 1 --stage Ready
python3 factory/bin/factory.py work --role builder --engine local --product trial --once --dry-run
```

**Check (dry run):**
- [ ] The log says it would claim issue #1. Nothing is written to GitHub.

```bash
python3 factory/bin/factory.py work --role builder --engine local --product trial --once
```

**Check:**
- [ ] The issue gets a `factory-claim:` comment and moves to **In Progress**.
- [ ] While it runs, `~/.factory/work/` has one folder named `…factory-trial__f_1-…__<random>`, and `~/.factory/locks/` has a matching lock file.
- [ ] Afterwards a PR exists with `Closes #1` and `Built-by: local`, and the card is **In Review**.
- [ ] The worktree folder is gone, and `git -C ~/.factory/repos/<ORG>__factory-trial for-each-ref refs/factory/saved/` prints nothing.
- [ ] On the PR, `factory-gates` runs. `test-integrity` passes. The "New tests fail without the change" step says it was *skipped*, because `main` has no test target yet.

## 3. Review and merge (10 min)

```bash
python3 factory/bin/factory.py work --role reviewer --engine claude --product trial --once
python3 factory/bin/factory.py work --role integrator --product trial --once
```

**Check:**
- [ ] The review comment lists each acceptance criterion, and the PR gets `verdict:approved` (or `verdict:changes` with numbered blockers).
- [ ] If approved, the card moves to **Merging**. The integrator then squash-merges it and the card moves to **Done**.
- [ ] If changes were requested, the card moves back to **Ready** with `rework`. Run the builder again and check the rework is pushed to the same PR.

## 4. Issue 2: the test gates on a real change (15 min)

Create a second issue, same labels:

> **Title:** farewell(name)
>
> ### Acceptance criteria
> - [ ] `src/trial/hello.py` has `farewell(name)` returning `"Goodbye, <name>."`
> - [ ] A test covers it
>
> ### Files likely to change
> - `src/trial/hello.py`, `tests/test_hello.py`

Move it to Ready and run the builder once, as in step 2.

**Check:**
- [ ] On the PR, "New tests fail without the change" says `ok: tests fail without the change`.

Now check the gate rejects what it should. Push each of these from your own clone to a scratch branch, open a PR, then close it:

- [ ] Change the expected value of the existing `greet` test → `test-integrity` fails with `append-only`.
- [ ] Add `@unittest.skip("x")` above an existing test → it fails with `skip/only markers`.
- [ ] Add a new function to `hello.py` with no test → it fails with `adds or extends no tests`.
- [ ] Add a test that never calls the new code, e.g. `self.assertEqual(1 + 1, 2)` → "New tests fail without the change" fails.
- [ ] Add the label `tests-change-ok` to the first PR → it passes and is relabelled `risk:high`.

## 5. Kill a job mid-run (10 min)

Move a third trivial issue to Ready, start the builder **without** `--once` in one terminal, and once the engine is running, stop the worker:

```bash
pkill -TERM -f "factory.py work --role builder"
```

**Check:**
- [ ] The worker exits within about 15 seconds, and no `claude` process is left (`pgrep -fl claude`).
- [ ] The issue gets a `factory-error: … worker stopped mid-job …` comment, is released and goes back to **Ready**.
- [ ] Any work the engine had done is under `refs/factory/saved/` in the shared clone, and the worktree folder is gone.

If you run `local-worker.sh`, also check its log for the watchdog limit. It should be your `timeout_minutes` + 15 (105 with the default), not 15.

## 6. Report back

Copy this into an issue in the factory repo, filled in:

```
First live run — <date>, <machine>
Step 1 bootstrap: ok / failed: <what>
Step 2 builder (local): ok / failed: <what>
Step 3 review + merge: ok / failed: <what>
Step 4 gates: good PR ok? each bad PR blocked? <list>
Step 5 kill mid-run: ok / failed: <what>
Logs: attach the matching ~/.factory/logs/*.log for anything that failed
```

Then delete the `trial` product entry (or keep the repo for future smoke tests).

## Bringing an existing product repo up to date

Repos bootstrapped before the test-integrity gate need:

1. `.github/scripts/test-integrity.sh` and `.github/workflows/factory-gates.yml` copied from `templates/` in this repo, in one PR (it touches high-risk paths, so it needs `human-approved`).
2. The two labels: rerun `factory/bin/bootstrap-github.sh <ORG> <repo>` (it's idempotent), or create `no-new-tests` and `tests-change-ok` by hand.
3. The test line from the `AGENTS.md` template's Conventions, added to the repo's `AGENTS.md`.
4. Open issues that are behaviour-neutral (refactors, chores) labelled `no-new-tests`.
