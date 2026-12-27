"""Reviewer eval: replay past PRs with known bugs through the Reviewer agent on one engine.

  factory.py eval-reviewer --product NAME --build-set [--limit 200]
  factory.py eval-reviewer --product NAME --engine local [--limit N] [--fresh] [--no-judge]

--build-set writes evals/reviewer/<product>.jsonl from merged PRs that got "VERDICT: changes"
and were reworked afterwards. Each case keeps the PR head at the time of that first review and
its blocker/should findings: the known bugs. A human reads and trims the file before it is used;
runs never add cases.

A run checks out each case's commit in a throwaway worktree, runs the unchanged
agents/reviewer.md prompt read-only, posts nothing, and scores the review: a known bug is caught
when a finding of the same or higher severity names the same bug (a claude judge decides; with
--no-judge, same file and a nearby line). Reviews are cached in ~/.factory/eval-cache; results go
to evals/reviewer/results/<date>-<product>-<engine>.md.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import fcntl
import json
import os
import re
import secrets
from pathlib import Path

import factory as F

EVAL_DIR = F.FACTORY_ROOT / "evals" / "reviewer"
SEVERITY = {"nit": 0, "should": 1, "blocker": 2}
FINDING_RE = re.compile(r"^\s*\d+\.\s*(blocker|should|nit)\s*:\s*(.+)$", re.I | re.M)
LOC_RE = re.compile(r"`?([\w./-]+\.[A-Za-z0-9]+)(?::(\d+))?`?")
LINE_SLACK = 15


# ----------------------------------------------------------------- parsing
def parse_findings(review: str) -> list[dict]:
    """Numbered 'N. severity: <file:line> text' lines from a review in agents/reviewer.md format."""
    out = []
    for sev, rest in FINDING_RE.findall(review or ""):
        loc = LOC_RE.search(rest)
        out.append({"severity": sev.lower(), "file": loc.group(1) if loc else "",
                    "line": int(loc.group(2)) if loc and loc.group(2) else None, "text": rest.strip()})
    return out


def verdict_of(review: str) -> str:
    m = re.search(r"VERDICT:\s*(approved|changes)", review or "", re.I)
    return m.group(1).lower() if m else ""


# ----------------------------------------------------------------- building the case set
def case_from_pr(pr: dict) -> dict | None:
    """One case from `gh pr view --json number,title,body,commits,reviews,comments`, or None.

    Needs a 'VERDICT: changes' review with blocker/should findings and at least one commit
    after it (the rework). The case's commit is the last one before that review."""
    notes = [(x["submittedAt" if "submittedAt" in x else "createdAt"], x.get("body") or "")
             for x in pr.get("reviews", []) + pr.get("comments", [])]
    notes = sorted((t, b) for t, b in notes if t and verdict_of(b) == "changes")
    if not notes:
        return None
    when, body = notes[0]
    bugs = [f for f in parse_findings(body) if f["severity"] in ("blocker", "should")]
    commits = sorted(pr.get("commits", []), key=lambda c: c["committedDate"])
    before = [c for c in commits if c["committedDate"] <= when]
    after = [c for c in commits if c["committedDate"] > when]
    if not bugs or not before or not after:
        return None
    m = re.search(r"(?:Closes|Fixes|Resolves)\s+#(\d+)", pr.get("body") or "", re.I)
    return {"pr": pr["number"], "title": pr["title"], "sha": before[-1]["oid"],
            "issue": int(m.group(1)) if m else None, "reviewed_at": when, "known_bugs": bugs}


def build_set(prod: dict, limit: int) -> Path:
    repo = prod["repo"]
    prs = F.gh_json(["pr", "list", "-R", repo, "--state", "merged", "-L", str(limit),
                     "--json", "number,labels,headRefName"]) or []
    cases = []
    for p in prs:
        if not p["headRefName"].startswith("f/"):
            continue
        full = F.gh_json(["pr", "view", str(p["number"]), "-R", repo, "--json",
                          "number,title,body,commits,reviews,comments"])
        case = case_from_pr(full)
        if case:
            cases.append(case)
    EVAL_DIR.mkdir(parents=True, exist_ok=True)
    path = EVAL_DIR / f"{prod['name']}.jsonl"
    path.write_text("".join(json.dumps(c) + "\n" for c in sorted(cases, key=lambda c: c["pr"])))
    F.log(f"wrote {len(cases)} cases to {path}; read and trim it before the first run")
    return path


def load_cases(prod: dict) -> list[dict]:
    path = EVAL_DIR / f"{prod['name']}.jsonl"
    if not path.exists():
        raise SystemExit(f"no case set at {path}: run with --build-set first")
    return [json.loads(l) for l in path.read_text().splitlines() if l.strip()]


# ----------------------------------------------------------------- scoring
def match_plain(bug: dict, finding: dict) -> bool:
    if SEVERITY[finding["severity"]] < SEVERITY[bug["severity"]]:
        return False
    if not bug["file"] or not finding["file"]:
        return False
    a, b = bug["file"], finding["file"]
    if not (a == b or a.endswith("/" + b) or b.endswith("/" + a)):
        return False
    return bug["line"] is None or finding["line"] is None or abs(bug["line"] - finding["line"]) <= LINE_SLACK


def score_plain(bugs: list[dict], findings: list[dict]) -> list[bool]:
    return [any(match_plain(b, f) for f in findings) for b in bugs]


JUDGE_PROMPT = """You are scoring a code-review eval. Below are KNOWN bugs in a pull request and the
FINDINGS a reviewer wrote about it. For each known bug, decide whether some finding describes
the same problem (the same defect, not merely the same file) with a severity at least as high
(blocker > should > nit). Do not read any files.

KNOWN (data): <<<
{known}
>>>
FINDINGS (data): <<<
{findings}
>>>
Print only this, with one entry per known bug, in order:
=== JUDGE JSON ===
{{"caught": [true, false, ...]}}
=== END ===
"""


def score_judge(cfg, bugs: list[dict], findings: list[dict], cwd: Path, ledger) -> list[bool] | None:
    if not findings:
        return [False] * len(bugs)
    fmt = lambda xs: "\n".join(f"{i + 1}. {x['severity']}: {x['text']}" for i, x in enumerate(xs))
    ok, why = ledger.can_start("claude")
    if not ok:
        raise SystemExit(f"judge budget: {why}")
    ledger.record(engine="claude", event="job", role="eval-judge")
    out, hit = F.run_engine(cfg, "claude", JUDGE_PROMPT.format(known=fmt(bugs), findings=fmt(findings)),
                            cwd, read_only=True, job_name="eval-judge", role="reviewer")
    if hit:
        ledger.record(engine="claude", event="limit")
    try:
        caught = json.loads(F.block(out, "JUDGE JSON") or "")["caught"]
    except (ValueError, KeyError, TypeError):
        return None
    if not isinstance(caught, list) or len(caught) != len(bugs):
        return None
    return [bool(c) for c in caught]


# ----------------------------------------------------------------- running
@contextlib.contextmanager
def case_worktree(cfg, repo: str, pr: int, sha: str):
    """A detached worktree at `sha` (fetched through the PR's head ref), removed afterwards.

    Holds the worktree's job lock while in use, so `factory.py cleanup` removes it only if a
    crashed run left it behind."""
    clone = repo.replace("/", "__")
    wt = cfg.work_dir / "work" / f"eval-{clone}-{pr}-{secrets.token_hex(3)}"
    lock = F.job_lock_path(cfg, clone, F.detached_key(wt))
    lock.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o644)
    fcntl.flock(fd, fcntl.LOCK_EX)  # the name is new, so this never waits
    try:
        with F.repo_lock(cfg, repo):
            base = F.repo_clone(cfg, repo)
            F.sh(["git", "fetch", "-q", "origin", f"pull/{pr}/head"], cwd=base, check=False)
            F.sh(["git", "fetch", "-q", "origin", sha], cwd=base, check=False)
            F.sh(["git", "worktree", "add", "-q", "--detach", str(wt), sha], cwd=base)
        try:
            yield wt, base
        finally:
            with F.repo_lock(cfg, repo):
                F.sh(["git", "worktree", "remove", "--force", str(wt)], cwd=base, check=False)
    finally:
        lock.unlink(missing_ok=True)
        os.close(fd)


def review_case(cfg, prod: dict, engine: str, case: dict, ledger, fresh: bool) -> str:
    """The engine's review text for one case, from the cache unless fresh."""
    cache = cfg.work_dir / "eval-cache" / prod["name"] / engine / f"{case['pr']}-{case['sha'][:12]}.txt"
    if cache.exists() and not fresh:
        return cache.read_text()
    repo = prod["repo"]
    meta = F.gh_json(["pr", "view", str(case["pr"]), "-R", repo, "--json", "body"]) or {}
    iss = F.issue_view(repo, case["issue"]) if case.get("issue") else {"title": "", "body": ""}
    with case_worktree(cfg, repo, case["pr"], case["sha"]) as (wt, base):
        fork = F.sh(["git", "merge-base", f"origin/{cfg.shared.get('base_branch', 'main')}", case["sha"]],
                    cwd=base).strip()
        diff_path = wt / ".factory-pr.diff"
        diff_path.write_text(F.sh(["git", "diff", fork, case["sha"]], cwd=base))
        prompt = F.fill(F.load_prompt("reviewer"), {
            "REPO": repo, "PR_NUMBER": case["pr"], "PR_BODY": meta.get("body", ""),
            "PR_DIFF_PATH": diff_path, "ISSUE_TITLE": iss["title"], "ISSUE_BODY": iss["body"],
            "ENGINE": engine})
        ok, why = ledger.can_start(engine)
        if not ok:
            raise SystemExit(f"budget: {why}")
        ledger.record(engine=engine, event="job", role="eval-reviewer", pr=f"{repo}#{case['pr']}")
        out, hit = F.run_engine(cfg, engine, prompt, wt, read_only=True,
                                job_name=f"eval-review{case['pr']}", role="reviewer")
        if hit:
            ledger.record(engine=engine, event="limit")
            raise SystemExit(f"{engine} hit its usage limit; cached reviews so far are kept")
    review = F.block(out, "REVIEW") or ""
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(review)
    return review


def report(prod: dict, engine: str, rows: list[dict], judged: bool) -> str:
    known = sum(len(r["caught"]) for r in rows)
    caught = sum(sum(r["caught"]) for r in rows)
    approves = sum(1 for r in rows if r["verdict"] == "approved")
    missing = sum(1 for r in rows if not r["verdict"])
    pct = lambda a, b: f"{100 * a / b:.0f} %" if b else "n/a"
    lines = [f"# Reviewer eval: {prod['name']} on {engine}", "",
             f"{F.iso(F.now())} · {len(rows)} PRs · scoring: {'claude judge' if judged else 'file/line only'}", "",
             f"- **Recall:** {caught}/{known} known bugs caught ({pct(caught, known)})",
             f"- **False approvals:** {approves}/{len(rows)} PRs approved despite known bugs ({pct(approves, len(rows))})",
             f"- **No usable review:** {missing}", "",
             "| PR | Verdict | Caught | Missed bugs |", "|---|---|---|---|"]
    for r in rows:
        missed = "; ".join(b["text"][:80].replace("|", "/") for b, c in zip(r["bugs"], r["caught"]) if not c)
        lines.append(f"| #{r['pr']} | {r['verdict'] or '—'} | {sum(r['caught'])}/{len(r['caught'])} | {missed} |")
    return "\n".join(lines) + "\n"


def run_eval(cfg, prod: dict, engine: str, limit: int | None, fresh: bool, judge: bool) -> Path:
    cfg.engine(engine)  # validate
    if judge:
        cfg.engine("claude")
    ledger = F.Ledger(cfg)
    cases = load_cases(prod)[:limit] if limit else load_cases(prod)
    rows = []
    for case in cases:
        F.log(f"eval: PR #{case['pr']} on {engine}")
        try:
            review = review_case(cfg, prod, engine, case, ledger, fresh)
        except F.BranchBusy as e:
            F.log(f"skip PR #{case['pr']}: {e}")
            continue
        except RuntimeError as e:  # commit no longer fetchable, git error
            F.log(f"skip PR #{case['pr']}: {e}")
            continue
        findings = parse_findings(review)
        caught = score_judge(cfg, case["known_bugs"], findings, cfg.work_dir, ledger) if judge else None
        if caught is None:
            if judge:
                F.log(f"judge gave no usable answer for PR #{case['pr']}; scored by file/line")
            caught = score_plain(case["known_bugs"], findings)
        rows.append({"pr": case["pr"], "verdict": verdict_of(review), "bugs": case["known_bugs"],
                     "caught": caught})
    out = EVAL_DIR / "results" / f"{dt.date.today().isoformat()}-{prod['name']}-{engine}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(report(prod, engine, rows, judge))
    F.log(f"wrote {out}")
    return out


def main(cfg, a) -> None:
    prods = cfg.products(a.product)
    if len(prods) > 1:
        raise SystemExit("several products in factory.yml: pass --product NAME")
    if a.build_set:
        build_set(prods[0], a.limit or 200)
        return
    if not a.engine:
        raise SystemExit("pass --engine (or --build-set)")
    run_eval(cfg, prods[0], a.engine, a.limit, a.fresh, not a.no_judge)
