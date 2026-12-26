# How-to 07 · Run worker shifts day to day

## Picking a shift
Each human chooses what their subscription does today by the role they start:

| If the board shows… | Start |
|---|---|
| Many cards in **In Review** | `--role reviewer` with your subscription engine |
| **Ready** full of `engine:claude`/`engine:codex` | `--role builder` with that engine |
| Few cards in **Ready**, many in **Backlog** | Groomer (local) — or `run --role slicer` if Backlog is empty too |
| **Needs Human** cards | Read and decide (no worker needed) |
| Milestone finished | `run --role verifier`, then `run --role slicer` for the next milestone |

Rule of thumb: **reviews first, then planning, then builds** for subscription engines; the local model builds all the time.

## Commands
```bash
cd ~/factory
python3 factory/bin/factory.py status                                   # board + your budgets
python3 factory/bin/factory.py work --role builder  --engine local  --loop
python3 factory/bin/factory.py work --role reviewer --engine claude --once
python3 factory/bin/factory.py work --role integrator --loop           # one per team is enough
python3 factory/bin/factory.py cleanup --dry-run                        # what leftover worktrees / saved work would go
```
Workers serve every product in `factory.yml`, checking each board in turn; add `--product <name>` to focus on one. `--once` does one job and exits; `--loop` keeps going, sleeping `poll_seconds` when there's nothing to do. Stop with Ctrl-C — the current job's claim is released when it ends; if you kill it mid-job, the Janitor releases it after the timeout.

## Daily human routine (10 minutes)
1. Look at **Needs Human**: answer questions, decide, add `human-approved` to high-risk PRs you've read.
2. Glance at **In Review** age; start a reviewer shift if things are piling up.
3. Skim merged PRs from the last day.

## Etiquette with three people
- Never claim a card by hand that a worker holds (check the latest `factory-claim` comment).
- To take a card yourself (human build), comment `factory-claim: <your-login> <utc-time> manual`, assign yourself, and move it to In Progress.
- Rebooting your machine mid-job is fine — work in progress is in the worktree, and the Janitor puts the card back after the timeout. Handoff notes help the next worker.
- Leftovers clean themselves up. A worktree left by a job that died is removed within `cleanup_hours` (default 6) once no job holds its branch, and anything unpushed in it is first kept under `refs/factory/saved/` for `saved_refs_keep_days` (default 14). To recover such work: `git -C ~/.factory/repos/<repo> for-each-ref refs/factory/saved/`, then `git -C ~/.factory/repos/<repo> branch rescue <ref>`.
