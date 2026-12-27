# How-to 10 · Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `gh: … missing required scopes [project]` | gh token lacks Projects scope | `gh auth refresh -s project` |
| `several products in factory.yml: pass --product NAME` | `run` needs to know which product | Add `--product <name>` |
| `project has no field 'Stage'` | Board not bootstrapped | Rerun `bootstrap-github.sh … --project-number N` |
| Worker finds nothing to do but Ready has cards | Engine/points/risk don't match routing, or issue author not in `allowed_authors` | Check labels on the card and `routing.builder.<engine>` in `factory.yml` |
| `not starting a … job: only … GB disk free` or `critical memory pressure` | The machine is low on resources ([howto 02](02-worker-machine-setup.md#7-keep-an-always-on-mac-healthy)) | Free disk space, or load a smaller local model. Work resumes by itself |
| Two workers on the same card | Clock skew or a manual claim | Claims resolve to the earliest; the loser releases. If both ran, close the duplicate PR |
| `factory-error: … another job on this machine is still on this branch` | Two jobs on one machine wanted the same branch (e.g. a rework while a rebase runs, or an engine still alive after its worker died) | Nothing to do: the second job released the card and a later pass picks it up. If it repeats, look for a leftover engine process (`ps`) |
| `refusing to push: worktree is on '…'` / `HEAD no longer contains …` | The engine switched branches or reset history in its worktree | Nothing was pushed. The work is kept under `refs/factory/saved/<branch>/…`; check the engine log, and tighten the engine's tool rules if it ran git commands it shouldn't |
| Push rejected: `stale info` | Someone else pushed to the branch while the job ran | Nothing was overwritten. The card goes back to Ready and the next job starts from the new remote branch |
| `~/.factory/work` keeps growing | Leftover worktrees whose branch is still locked (an engine outlived its worker), or clean-up turned off | `python3 factory/bin/factory.py cleanup --dry-run` shows what it would remove; `pgrep -fl claude` finds a leftover engine. Check `cleanup_hours` isn't 0 |
| Card stuck In Progress | Worker died | Wait for Janitor (timeout) or comment `factory-release: janitor <time> manual` and move to Ready |
| Local model: "model not found" | Wrong model id | Copy the exact id from LM Studio into `worker.yml` |
| Local model: tools don't work / edits fail | Model lacks tool calling or context too small | Use a tool-capable coding model, raise context length, update LM Studio |
| Local model: very slow | Model too large for memory, or groomer + builder sharing | Smaller quant/model; run one local role at a time |
| `no FACTORY-RESULT line` | Engine hit turn limit, crashed, or ignored format | Check `~/.factory/logs/…`; raise `max_turns_per_job` or simplify the task |
| Local builds run out of turns while shortening files, or drop tests | A line limit written into the card | Take the limit out of the card; CI's 400 lines is the real one (`agents/builder.md`) |
| Many handoffs from a subscription engine | Turn budget too small for the task size | Slice smaller, or raise `max_turns_per_job` a little |
| "cooling down after usage limit" | Subscription limit hit | Wait; lower `max_jobs_per_window` so it happens less |
| Reviewer approves its own engine's work | PR body missing `Built-by:` line | Builder PRs always add it; for human PRs add it manually |
| `gh pr review --approve` fails | You can't approve your own PR | The script falls back to a comment + verdict label automatically |
| `tests on main are append-only` | The PR changed, deleted, renamed or skipped an existing test | Add new tests instead. If the old test is really wrong, a human adds `tests-change-ok` (the PR becomes `risk:high`) |
| `adds or extends no tests` | Code changed without tests | Add tests; for a behaviour-neutral change, label the issue `no-new-tests` |
| `tests pass with its code change reverted` | The new tests don't exercise the change | Rework: tests must call the new code and fail without it |
| `no 'test' target` | Code PR in a repo without `make test` | Add the test target in the same PR (the walking skeleton should) |
| PR blocked by size gate | Task too big | Close PR, mark issue `needs-split`, move to Backlog |
| Merges never happen | Integrator not running, checks pending, or `risk:high` without `human-approved` | Run `work --role integrator --once` and read its log lines |
| Janitor workflow fails | `FACTORY_GH_TOKEN` missing/expired | Recreate the token (howto 01, step 6) |
| Direct push to main issue created | Someone pushed without a PR | Review the commit; revert if needed; remind the team |
| CI is green but a generated command (e.g. ffmpeg) fails for real | Tests only compared strings; CI doesn't have the tool | Before merging, run the command on small made-up inputs. If it fails, post a review with `VERDICT: changes`, label the PR `verdict:changes` and the issue `rework`, comment `factory-rework: round N (PR #P)` on the issue, and move the card to Ready |
| Log says `PR #N was merged or closed during the review` | Someone merged or closed the PR while a worker was reviewing it | Read the review on the PR: if it found a real problem, make a new card. The finished card is not moved |

## Reading logs
Every engine run is saved to `~/.factory/logs/<time>_<engine>_<job>.log`. The board's issue timeline shows the claim / handoff / release comments in order — start there.

## Resetting a card completely
1. Close any PR for it and delete its `f/<issue>-…` branch.
2. Remove labels `rework`, `verdict:*`, `needs-human`.
3. Comment `factory-release: janitor <time> reset`.
4. Move it to Backlog.
