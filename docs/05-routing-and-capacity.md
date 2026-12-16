# 05 · Routing and capacity

## Engines

| Engine id | What it is | Cost model | Strengths | Weaknesses |
|---|---|---|---|---|
| `local` | Claude Code CLI pointed at a model served by LM Studio on a local machine | Free; limited by that machine's speed and uptime | Unlimited volume, private | Weaker reasoning, smaller effective context, slower |
| `claude` | Claude Code CLI on a person's Claude subscription | Subscription, with rolling usage limits | Strong planning, design, tricky code, reviews | Limited volume |
| `codex` | Codex CLI on a person's ChatGPT subscription | Subscription, with usage limits | Good second opinion, tests, refactors | Limited volume (esp. on basic tiers) |
| *(add)* | Any headless coding CLI (e.g. Gemini CLI) | – | – | Add an adapter in `run_engine()` in `factory/bin/factory.py` |

Routing rules (which engine may take which work) live in the shared [`factory/factory.yml`](../factory/factory.yml). Each human lists which engines **their** machine offers in its own `~/.factory/worker.yml` ([example](../factory/worker.example.yml)); logins never leave that machine.

## Routing table (defaults)

| Role | Low risk | Medium risk | High risk |
|---|---|---|---|
| Intake / Architect / Planner / Slicer | claude | claude | claude |
| Groomer | local | local | claude |
| Builder 1–2 pts | local | local | claude |
| Builder 3 pts | local | claude / codex | claude |
| Builder 5 pts | claude / codex | claude / codex | claude + human review |
| Reviewer | any engine ≠ builder | subscription engine ≠ builder | claude (≠ builder) + human |
| Integrator | script (+ local for rebase) | script | script after `human-approved` |
| Verifier | codex / claude | codex / claude | claude |
| Scribe | local | local | local |

## How a task gets matched to a model

Every issue carries three tags, set by the Slicer and checked by the Groomer:

| Tag | Where | Example |
|---|---|---|
| Points | board field `Points` | 2 |
| Risk | label `risk:*` | `risk:low` |
| Engine | label `engine:*` | `engine:local`, `engine:claude`, `engine:codex`, or `engine:any` |

A builder worker only claims an issue when **both** checks pass:

1. **The label allows its engine:** the label is its own engine or `engine:any`.
2. **The routing rule allows the size and risk** (`routing.builder` in `factory.yml`):
   ```yaml
   local:  {max_points: 3, risks: [low, medium]}       # free, weaker: small, never high risk
   claude: {max_points: 5, risks: [low, medium, high]} # strong, limited: anything
   codex:  {max_points: 5, risks: [low, medium]}
   ```

So a 2-point low-risk `engine:any` task can go to whoever is free, and the always-on local model usually wins it. A 5-point medium-risk task can never go to the local model, even if it's labelled `engine:any`. Reviews follow `routing.reviewer` the same way, and **never** go to the engine that built the PR.

Rules of thumb the Slicer follows: `engine:local` for well-specified 1–3 point low- or medium-risk work; `engine:claude`/`engine:codex` for 5 points, high risk, tricky algorithms or design-heavy code; `engine:any` when either could do it.

Each product can override these rules in its `products:` entry (e.g. trust the local model with less on a product with a tricky codebase). Humans can relabel any card at any time to steer it.

**Escalation:** if the local builder fails an issue twice (CI red after its own fix attempt, or review requests changes twice), the worker relabels it `engine:claude` (or `engine:codex`) and adds a comment explaining why. This keeps the free worker busy without burning subscription time on retries.

## Risk

| Risk | Typical content | Extra gates |
|---|---|---|
| Low | Internal code, tests, docs, isolated modules | Cross-engine review |
| Medium | Shared modules, dependencies, config, performance-sensitive code | Subscription reviewer |
| High | Architecture, public API, schema/migrations, auth, secrets, money, deleting data, CI/CD | `human-approved` before merge, and design questions resolved before build |

## Capacity and pace limits

Subscription plans have rolling usage windows (for example a few-hour window and a weekly cap). The factory doesn't try to predict them exactly; it limits itself and reacts.

Per worker, in that machine's `~/.factory/worker.yml`:

```yaml
engines:
  claude:
    max_turns_per_job: 40           # passed to the CLI
    timeout_minutes: 90             # hard stop for one job
    pace:
      max_jobs_per_window: 6        # jobs started per window
      window_hours: 5
      max_jobs_per_week: 60
      cooldown_minutes_on_limit: 60 # after a limit error
```

The local model has effectively unlimited pace; just run **one** local worker process per loaded model.

The worker keeps a small ledger in `~/.factory/ledger.jsonl` (one line per job) and refuses to start a job that would exceed a cap. When the CLI reports a usage-limit error, the worker writes a handoff, releases the claim, and sleeps for the cooldown.

**Priority under scarcity:** when choosing what to start a subscription worker on, go in this order — reviews that need your engine → planning work → `engine:claude`/`engine:codex` builds → `engine:any` builds. Local workers take everything else. (Today the human picks this by the `--role` they start; see [howto 07](../howto/07-run-worker-shifts.md).)

## Hand over before limits

A subscription job must never die halfway with no record. Each builder prompt includes:

> If you are close to the end of your turn budget, or the task is larger than expected, stop at a clean point: commit what compiles, push the branch, and post a comment starting `factory-handoff:` with (1) what is done, (2) what is left, (3) the next concrete step, (4) any traps you found.

The worker also posts a handoff automatically if the CLI exits with a limit error, and pushes any partial commits (with a handoff note) if a job stops early for another reason, such as hitting `max_turns_per_job`. The next builder that claims the issue gets `{{HANDOFF_NOTES}}` filled with the latest handoff and continues on the same branch.

## Multiple humans, no shared keys

- Each person runs workers under **their own GitHub account** and **their own model login**.
- Each product's board is shared by everyone; claims show whose machine took a task.
- Because the PR author is that person's account, a reviewer worker on a **different person's** account can leave a real GitHub approval. If the same account built and reviewed, the verdict is given with labels and a review comment instead (GitHub does not let you approve your own PR).
- Humans pick a role for each shift (e.g. "my Claude reviews this afternoon") by choosing the `--role` they start the worker with. See [howto 07](../howto/07-run-worker-shifts.md).
