# How-to 08 · Human decisions

Humans are the factory's architects and approvers. Everything you decide should end up written down where agents read it.

## What only humans do
| Decision | How you do it | Where it's recorded |
|---|---|---|
| Answer brief questions | Edit the table / comment in the brief PR, then merge | `docs/brief.md` |
| Architecture choices | Comment `decision: <option>` + notes on the decision issue | `docs/adr/NNNN-*.md` |
| Approve the plan | Merge plan PR, add `plan-approved` to the epic | `docs/plan.md` |
| Approve a high-risk PR | Read it, add `human-approved` (and a GitHub approval if you didn't author it) | PR labels |
| Priorities | Reorder **Ready**/**Backlog**, add `priority:now` | Board |
| Conventions | Write `convention: …` in a review comment; the Scribe adds it to `AGENTS.md` | `AGENTS.md` |
| Unblock | Answer the question on a **Needs Human** card, remove `needs-human`, move it to Ready or Backlog | Issue thread |

## Good decision comments
```
decision: B
notes: SQLite for now; revisit if we need concurrent writers. No ORM.
```
Short, explicit, with the *why* and any limits. Agents copy this into the ADR.

## Reviewing a plan — 6 questions
1. Is M0 a walking skeleton that proves build + test + CI?
2. Does every milestone end in something a human can run and see?
3. Are risky parts early, not last?
4. Is anything in the plan not in the brief (scope creep)?
5. Are the test commands real and cheap to run?
6. What's deferred, and is that OK?

## Changing your mind
- Architecture: open a new decision issue; the new ADR **supersedes** the old one. Then add `replan` to the epic.
- Plan: edit `docs/plan.md` via PR or add `replan`; the Planner shows "Changes since last plan".
- Never edit an Accepted ADR in place — supersede it.
