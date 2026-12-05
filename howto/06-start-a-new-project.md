# How-to 06 · Start a new project from one paragraph

Prereqs: [01](01-github-setup.md) and at least one Claude worker ([03](03-claude-code-worker.md)).

## Step 0 — Create the repo and board (5 min)
```bash
cd ~/factory
factory/bin/bootstrap-github.sh <ORG> <product> --private
# paste the printed entry under products: in factory/factory.yml, commit, push
```

With several products, add `--product <name>` to every `run` command below (and to `work` if a worker should serve only this product).

## Step 1 — Write the paragraph (human, 5 min)
New issue in the product repo → template **"New project / epic (one paragraph)"**. Say who it's for, what it must do, and hard constraints. Add it to the board in **Inbox**.

## Step 2 — Brief (agent → humans)
```bash
python3 factory/bin/factory.py run --role intake --engine claude --issue <EPIC#>
```
A PR with `docs/brief.md` appears. Humans answer the open questions in the PR (edit the table or comment), then merge. Move the epic to **Backlog**.

## Step 3 — Architecture decisions (agent → humans)
```bash
python3 factory/bin/factory.py run --role architect --engine claude --issue <EPIC#>
```
One `Decision:` issue per choice lands in **Needs Human**. For each, a human comments:
```
decision: B
notes: use SQLite until we need more
```
Then record it:
```bash
python3 factory/bin/factory.py run --role architect --engine claude --issue <DECISION#>
```
This opens a PR with `docs/adr/NNNN-*.md` (status Accepted). Merge it and close the decision issue. When all are done, add `adrs-done` to the epic.

## Step 4 — Plan (agent → humans)
```bash
python3 factory/bin/factory.py run --role planner --engine claude --issue <EPIC#>
```
Review the plan PR. Check: is M0 a walking skeleton? Does each milestone have a 5-minute acceptance test? Merge, then add **`plan-approved`** to the epic.

## Step 5 — Slice (agent)
```bash
python3 factory/bin/factory.py run --role slicer --engine claude --issue <EPIC#> --milestones "M0,M1"
```
Issues appear in **Backlog** (or **Blocked** if they depend on another), with points, risk and engine. Skim them; delete or edit anything silly.

## Step 6 — Turn on the line
Start workers (each human on their own machine):
```bash
# Carol's Mac (local model)
python3 factory/bin/factory.py work --role groomer --engine local --loop
python3 factory/bin/factory.py work --role builder --engine local --loop
# Alice (Claude)
python3 factory/bin/factory.py work --role reviewer --engine claude --loop
# Ben (Codex)
python3 factory/bin/factory.py work --role builder --engine codex --loop
# anyone, any machine (no model needed)
python3 factory/bin/factory.py work --role integrator --loop
```
M0 should be finished first: until CI and `AGENTS.md` commands work, everything else is guesswork. Fill in the real commands in `AGENTS.md` and the `checks` job of `factory-gates.yml` as part of M0.

## Step 7 — Close the milestone
When M0/M1 cards are all Done:
```bash
python3 factory/bin/factory.py run --role verifier --engine codex --issue <EPIC#> --milestones "M1 First end-to-end path"
python3 factory/bin/factory.py run --role slicer   --engine claude --issue <EPIC#> --milestones "M2"
```

## Checklist
- [ ] Brief merged, open questions answered
- [ ] ADRs merged for every expensive-to-reverse choice
- [ ] Plan merged, `plan-approved` on the epic
- [ ] M0 sliced and done; `AGENTS.md` commands real; CI runs real tests
- [ ] Workers running for builder, reviewer, groomer, integrator
- [ ] Janitor workflow enabled in the factory repo
