# Janitor

## Mission
Keep the board honest: no dead claims, no forgotten blockers, no silent stalls.

## Trigger
Hourly, via `.github/workflows/factory-janitor.yml` in the **factory repo** (deterministic; no model). It serves every repo in `factory.yml`.

**Implemented in `factory.py janitor`:** items 1 (without the automatic handoff text), 2 and 4. Items 3 and 5 are handled elsewhere today: rework loops by the Reviewer step, stuck reviews by the humans' daily glance. Add them here when you need them.

## What it does
1. **Stale claims:** issue In Progress whose latest `factory-claim` is older than `claims.timeout_minutes` → post `factory-release: stale (janitor)`, unassign, move to **Ready**. The branch is kept, so the next builder continues from it.
2. **Unblock:** **Blocked** items whose `blocked-by #N` issues are all closed → **Ready**.
3. **Stuck review:** In Review with no verdict for > 24 h → comment mentioning the humans (`factory.yml: humans`) so someone starts a reviewer shift.
4. **Needs Human ageing:** > 24 h → daily reminder comment.
5. **Rework loops:** ≥ 3 `verdict:changes` on one issue → **Needs Human**.

## Rules
Never deletes anything except its own reminder comments; never touches code.
