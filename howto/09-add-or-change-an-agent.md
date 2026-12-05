# How-to 09 · Add or change an agent

## Change a prompt
1. Edit `agents/<role>.md` (only the `## Prompt` code block is sent to the engine; the other sections are documentation for humans and for the agent to read).
2. Keep the output markers (`=== PR BODY ===`, `=== REVIEW ===`, `FACTORY-RESULT:` …) — the script parses them.
3. Open a PR in the factory repo with the reason and the metric you expect to move. Merge.
4. Workers `git pull` the factory repo when they start, so restart long-running loops.

## Add a new role (example: "Security reviewer")
1. Create `agents/security-reviewer.md` with the standard sections (Mission, Trigger, Inputs, Outputs, Rules, Exit, Prompt).
2. Decide where it sits:
   - **Extra gate on existing column** (e.g. runs on `risk:high` PRs in In Review before the normal reviewer) — simplest; add a label like `security:passed`.
   - **New column** — add it to `board.columns` in `factory.yml` and as an option of the Stage field (Project settings → Stage → add option).
3. Implement selection + post-processing in `factory/bin/factory.py`: copy the closest existing role method (`reviewer()` for a gate, `groomer()` for a board-column role) and add the role name to the `--role` choices.
4. Add it to [docs/03-agents.md](../docs/03-agents.md) and routing in [docs/05](../docs/05-routing-and-capacity.md).
5. Try it with `--once --dry-run`, then `--once` on a real card.

## Add a new engine
See [04 · Switching to Gemini (or any other CLI)](04-codex-worker.md#4-switching-to-gemini-or-any-other-cli-later).

## Factory improvements are factory work
Put factory changes on the factory repo's own board (or a simple issue list) and treat them like product work: small PRs, reviewed by a different engine, `risk:high` (they change how every agent behaves).
