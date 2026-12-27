# 08 · Metrics and improvement

The factory improves by changing **prompts, rules and slicing** — measured, one change at a time.

## Weekly factory report

The Pace keeper opens an issue `Factory report – <ISO week>` every Monday with:

| Metric | How | Healthy |
|---|---|---|
| Throughput | Issues closed / week, and points / week | Stable or rising |
| Cycle time | Ready → Done, median and p90 | Median < 1 day for ≤ 3 pts |
| First-pass approval | PRs approved without rework / all PRs | > 70 % |
| Rework rate by builder engine | `rework` cycles per PR, per engine | Local < 1.0 |
| Escalations | Local → subscription relabels | Trending down |
| Escaped defects | Bugs filed against merged PRs within 7 days, per reviewer engine | Low; investigate spikes |
| Stale claims | Janitor releases / week | Near 0 |
| Human wait time | Time cards spend in Needs Human | < 1 day |
| Budget use | Jobs per engine vs caps (from each worker's ledger summary) | Under caps, no hard limit hits |

Each worker appends a daily summary comment to the current report (jobs run, ok/handoff/failed counts), so no ledger needs to leave the machine.

## Retro (30 minutes, weekly, humans)

1. Read the report.
2. Pick **one** problem (e.g. "local builder fails on DB code").
3. Pick **one** change: a prompt edit, a routing rule, a slicing rule, an `AGENTS.md` convention, a new CI check.
4. Make it as a PR to the factory repo with the reason in the description.
5. Next week, check whether the metric moved.

## Common tuning moves

| Symptom | Try |
|---|---|
| Local model's PRs often rejected | Smaller slices (≤ 2 pts) for local; add examples to `AGENTS.md`; give it the file list and a test to make pass first |
| Subscription limits hit mid-week | Lower `max_jobs_per_window`; route more 3-pointers to local; reserve subscriptions for planning + reviews |
| Long time in In Review | Start a reviewer shift; allow local to review `risk:low` docs/tests PRs |
| Merge conflicts | Slicer orders issues touching the same files; Integrator merges oldest first |
| Agents ask humans too much | Answer once, then write the answer into `AGENTS.md` or an ADR |
| Scope creep in PRs | Add "do not change files not listed unless required; explain why" to builder prompt; `factory-gates` size limit |

## Taste, human gates and lessons (added 2026-12-20)
- `taste/*.md` holds what the humans have already decided, by topic (security, cost, code, licensing, process). Every role's prompt carries it, so agents follow it instead of asking again. Only decided things go there, each with its source; see `taste/README.md`.
- `human_gates` in `factory/factory.yml` lists the topics no agent decides alone (money, security, accounts and domains, going public, architecture, licences, irreversible actions, CI). Agents raise them for a human; the operator follows the same list.
- Any job can end with `FACTORY-LESSON: <sentence>` lines. `run_engine` appends them to `~/.factory/lessons.jsonl`. After each session the operator (Claude Code) reviews new lessons: fixes to the factory, prompts or `howto/10-troubleshooting.md` go straight into a commit; anything that would change `taste/` waits for a human's OK.
- When the factory itself misbehaves, stop the task, fix the factory and its docs, then resume.

## Reviewer eval (added 2026-12-24)

Before you trust an engine with more reviews (for example local on `risk:medium`), measure it: replay past PRs with known bugs through the unchanged Reviewer prompt and count what it catches.

```bash
# 1. Build the case set from merged PRs that got "VERDICT: changes" and were reworked.
python3 factory/bin/factory.py eval-reviewer --product daily-highlights --build-set
#    → evals/reviewer/daily-highlights.jsonl. Read it, delete cases whose "known bugs" were
#      not real bugs, commit it. Runs never add cases.

# 2. Run one engine (posts nothing to GitHub; reviews are read-only).
python3 factory/bin/factory.py eval-reviewer --product daily-highlights --engine local
python3 factory/bin/factory.py eval-reviewer --product daily-highlights --engine claude --limit 10
```

Each run writes `evals/reviewer/results/<date>-<product>-<engine>.md` with:

- **Recall**: known bugs caught / known bugs. A bug counts as caught when a finding of the same or higher severity describes it. A `claude` judge decides; `--no-judge` uses same file and a nearby line instead (free, but cruder).
- **False approvals**: PRs the engine approved despite known bugs.
- A per-PR table of what was missed.

Reviews are cached in `~/.factory/eval-cache/`, so a second run of the same engine costs only the judge calls; `--fresh` re-reviews. Every review and judge call counts against that engine's pace caps in the ledger, like a normal job. Compare engines on the same case set, and change one thing (prompt, model, routing) between runs.
