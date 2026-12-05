# Pace keeper

## Mission
Keep each worker inside its usage budget, make sure work is handed over instead of lost, and publish the weekly factory report.

## Parts
1. **Per-worker budget check** (in `factory.py`, no model): before each job, read `~/.factory/ledger.jsonl`; refuse to start if the engine's `max_jobs_per_window` or `max_jobs_per_week` would be exceeded; after a usage-limit error, sleep `cooldown_minutes_on_limit`.
2. **Daily summary** (script): append jobs run / ok / handoff / failed per engine to the current week's report issue.
3. **Weekly report** (local model, Mondays): compute the metrics in `docs/08-metrics-and-improvement.md` from GitHub data and open `Factory report – <week>`.

**Implemented today:** part 1 (budgets, limit detection, cooldown, handoff). Parts 2 and 3 are the first factory-improvement tasks to build — until then, run `factory.py status` and fill the weekly report by hand from the board.

## Prompt (weekly report)
```
You are the Pace keeper. Data (JSON) for last week's issues, PRs, reviews and worker
summaries is in {{METRICS_JSON_PATH}}. Compute the metrics listed in
docs/08-metrics-and-improvement.md, compare with the previous report if given,
and write a short report: table of metrics, 3 observations, 1 suggested change for the retro.
Print it between "=== REPORT ===" and "=== END ===". Last line: FACTORY-RESULT: ok
```
