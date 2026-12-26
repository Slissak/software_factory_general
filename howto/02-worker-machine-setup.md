# How-to 02 · Prepare a worker machine

Every human whose machine will run agents does this once.

## 1. Prerequisites
- macOS or Linux, always-on enough to be useful (a laptop that sleeps is fine; claims just expire)
- `git`, `gh`, `jq`, `python3` + PyYAML (see [01](01-github-setup.md#3-install-tools-on-the-machine-youre-using))
- The engine CLIs you'll offer: Claude Code ([03](03-claude-code-worker.md)), Codex ([04](04-codex-worker.md)), LM Studio ([05](05-local-model-worker.md))
- Your own `gh` login with access to the org (`gh auth status`)

## 2. Get the factory
```bash
git clone git@github.com:<ORG>/software-factory.git ~/factory
mkdir -p ~/.factory
cp ~/factory/factory/worker.example.yml ~/.factory/worker.yml
```

## 3. Edit `~/.factory/worker.yml`
- `worker_id`: unique, e.g. `ben-laptop`, `carol-mac`
- `github_user`: your GitHub login
- `engines`: delete the ones this machine doesn't have
- `allowed_tools`: add your product's own commands (e.g. `Bash(cargo test *)`)
- `pace`: start conservative; raise later (see [docs/05](../docs/05-routing-and-capacity.md#capacity-and-pace-limits))

## 4. Optional but recommended: a separate OS user
Run workers as a dedicated user (e.g. `factory`) with its own `gh` login and CLI logins. That keeps agents away from your personal files and makes logs easy to find. On macOS: System Settings → Users & Groups → add a Standard user; log in once to set up the CLIs.

## 5. Dry run
```bash
cd ~/factory
python3 factory/bin/factory.py status
python3 factory/bin/factory.py work --role builder --engine local --once --dry-run
```
`--dry-run` reads the board and prints what it *would* claim and do, without writing anything except local logs.

## 6. Where things go on disk
| Path | What |
|---|---|
| `~/.factory/worker.yml` | this machine's settings |
| `~/.factory/ledger.jsonl` | jobs and limit events per engine (for pace limits) |
| `~/.factory/logs/` | full engine output per job; workers delete those older than `log_retention_days` (default 30) |
| `~/.factory/repos/` | one clone per product repo |
| `~/.factory/work/` | one git worktree per running job, removed when the job ends |
| `~/.factory/locks/` | one lock file per branch, held while a job works on it (empty files; safe to leave) |
| `refs/factory/saved/…` in `~/.factory/repos/<repo>` | unpushed work kept from removed worktrees — `git for-each-ref refs/factory/saved/` to list, `git update-ref -d <ref>` to drop |

## 7. Keep an always-on Mac healthy
- **Low disk or memory:** below `min_free_disk_gb` (default 20), or when macOS reports critical memory pressure, workers start no builds, reviews or grooming. Merges continue. `factory.py status` shows the reason on its `machine` line.
- **Spotlight:** System Settings → Spotlight → Search Privacy: add `~/factory`, `~/.factory` and `~/.claude` (Cmd+Shift+. shows hidden folders). Every job creates a fresh checkout that would otherwise be indexed.
- **iCloud:** keep these folders out of Desktop and Documents if iCloud syncs them.
- **Don't clean up by folder age.** A folder's date doesn't change when files deeper inside it do, so deleting "old" folders in `~/.factory/work` can hit a running job. The worker clears its own leftovers.
