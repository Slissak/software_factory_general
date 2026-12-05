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
