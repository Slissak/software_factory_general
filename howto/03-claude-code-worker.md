# How-to 03 · Claude Code worker (subscription)

## 1. Install and log in
Install Claude Code using the official instructions (`https://code.claude.com/docs`), then run `claude` once interactively and log in with **your own** Claude subscription. Don't share the login.

Check headless mode works in any git repo:
```bash
claude -p "List the files in this directory and print FACTORY-RESULT: ok test" --max-turns 3
```

## 2. How the worker calls it
For each job the worker runs, inside a fresh worktree:
```bash
claude -p "<agent prompt>" \
  --max-turns 40 \
  --output-format text \
  --permission-mode acceptEdits \
  --allowedTools "Read,Edit,Write,Glob,Grep,Bash(git commit *),Bash(make *),…" \
  --disallowedTools "Bash(git push *),Bash(rm -rf *),Bash(curl *),Bash(wget *)"
```
- `-p` runs non-interactively and exits.
- `--allowedTools` uses Claude Code's permission rule syntax; `Bash(make *)` allows any command starting with `make `. Anything not allowed is refused rather than prompted.
- Reviews and verification use the read-only `review_tools` list and `--permission-mode default` (no edits).
- The worker, not Claude, pushes branches and opens PRs.

## 3. Repo-level settings (optional)
You can also commit `.claude/settings.json` in the product repo to deny sensitive reads for every Claude session:
```json
{ "permissions": { "deny": ["Read(./.env)", "Read(./.env.*)", "Bash(git push *)"] } }
```

## 4. Start shifts
```bash
cd ~/factory
# reviews first — subscription time is most valuable there
python3 factory/bin/factory.py work --role reviewer --engine claude --loop
# or build the harder issues
python3 factory/bin/factory.py work --role builder --engine claude --loop
# or planning on demand
python3 factory/bin/factory.py run --role planner --engine claude --issue 12
```

## 5. Usage limits
Subscriptions have rolling usage windows. The worker:
- stops starting new jobs when `pace.max_jobs_per_window` / `max_jobs_per_week` is reached,
- on a usage-limit error, pushes whatever was committed, posts a `factory-handoff:` comment, releases the issue and cools down for `cooldown_minutes_on_limit`.

Tune `max_turns_per_job` down (e.g. 25) if single jobs eat too much of your window.
