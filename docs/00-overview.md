# 00 · Overview

## The idea

A software factory treats building software like a production line. Work enters as a short description, gets shaped into a plan, is cut into small standard-sized units, and flows across a kanban board. At each station (board column) a specialised agent does one job and passes the unit on. Humans stand at a few gates: they approve the plan, make architecture decisions, and sign off on risky changes.

The factory itself is **general**: nothing in it is tied to one product. Each product gets its own repo and board; the factory supplies the agents, rules, templates and scripts.

## What you give it

One paragraph. For example:

> Build a small web service that pulls the day's top headlines from three RSS feeds, writes a 60-second script for each, and publishes a JSON feed the video pipeline can read. Python, runs on a Mac, daily cron, no paid APIs.

## What you get back

1. A **Brief** (`docs/brief.md`): goals, users, constraints, non-goals, open questions.
2. A **Plan** (`docs/plan.md`): architecture sketch, milestones, risks — approved by humans.
3. **Architecture Decision Records** (`docs/adr/`): each important choice, decided by humans.
4. A **GitHub repo** with the factory templates installed, and a **Project board**.
5. A **backlog** of PR-sized issues, each with acceptance criteria, points, risk and a suggested engine.
6. A stream of **pull requests**, built, reviewed and merged by agents, with a changelog.

## Who does what

| Actor | Does | Never does |
|---|---|---|
| Humans | Write the paragraph, answer open questions, decide architecture (ADRs), approve the plan, approve high-risk PRs, set priorities | Routine coding, routine review, moving cards by hand (except to unblock) |
| Planning agents (Intake, Architect, Planner, Slicer) | Turn the paragraph into brief → plan → backlog | Merge code, decide architecture alone |
| Flow agents (Groomer, Builder, Reviewer, Integrator, Verifier, Scribe) | Move tasks from Ready to Done | Change the plan or ADRs without a human |
| Housekeeping (Janitor, Pace keeper) | Release stale claims, enforce limits, report health | Write code |

## Design principles

- **Pull, not push.** Workers pull the next task they are allowed and able to do. No central server has to be up for the factory to run.
- **Small batches.** Small PRs are cheaper to review, safer to merge and suit weaker (local) models.
- **Cross-checking.** Different engines catch different mistakes, so the reviewer is never the builder's engine.
- **Explicit contracts.** Every column has entry and exit criteria; every agent has a written mission.
- **Graceful slowness.** Subscription limits make the factory slower, not broken: work waits on the board until someone has capacity.
- **Cheap work goes to the free worker.** The local model takes as much as it can do well; subscription models handle what needs more judgement.

## Lifecycle at a glance

1. **Intake** – paragraph → brief + open questions (humans answer).
2. **Design** – Architect proposes options → humans decide → ADRs.
3. **Plan** – Planner writes milestones → humans approve (`plan-approved`).
4. **Slice** – Slicer creates issues in **Backlog** with points and risk.
5. **Groom** – Groomer checks each issue is buildable → **Ready**.
6. **Build** – a Builder claims it → branch + PR → **In Review**.
7. **Review** – a Reviewer on another engine approves or requests changes.
8. **Merge** – Integrator merges when checks + verdicts are green → **Done**.
9. **Learn** – Scribe updates changelog/docs; metrics feed the weekly retro.
