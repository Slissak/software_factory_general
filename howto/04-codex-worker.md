# How-to 04 · Codex worker (ChatGPT subscription)

## 1. Install and log in
Install the Codex CLI following OpenAI's instructions (`https://github.com/openai/codex`), then run `codex` once and **sign in with ChatGPT** using your own account. Basic tiers have tight limits — plan on Codex doing reviews, tests and medium tasks, not volume.

Test headless mode in a scratch git repo:
```bash
codex exec --sandbox workspace-write "Create hello.txt containing hi, then print FACTORY-RESULT: ok test"
```

## 2. How the worker calls it
```bash
codex exec --sandbox workspace-write -C <worktree> "<agent prompt>"    # builder
codex exec --sandbox read-only       -C <worktree> "<agent prompt>"    # reviewer / verifier / slicer
```
- `exec` is the non-interactive mode.
- `--sandbox workspace-write` lets Codex edit files only inside the worktree; `read-only` blocks edits.
- Network stays off in the sandbox unless you enable it in `~/.codex/config.toml` (`[sandbox_workspace_write] network_access = true`). Leave it off unless tests need it.
- Codex reads `AGENTS.md` in the repo automatically, which is why the factory's rules live there.

## 3. Start shifts
```bash
python3 factory/bin/factory.py work --role reviewer --engine codex --loop
python3 factory/bin/factory.py work --role builder  --engine codex --once
```

## 4. Switching to Gemini (or any other CLI) later
1. Install and log in to the CLI on that person's machine.
2. Add an engine block in `~/.factory/worker.yml` (e.g. `gemini: {command: gemini, pace: {...}}`).
3. Add an adapter branch in `run_engine()` in `factory/bin/factory.py` with that CLI's headless flags (check its current docs), and add the engine to `routing` in `factory.yml` and to the `Engine` field/labels.
