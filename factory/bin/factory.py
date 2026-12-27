#!/usr/bin/env python3
"""Software factory worker.

Usage:
  factory.py work --role builder --engine local [--loop|--once] [--repo OWNER/NAME] [--dry-run]
  factory.py work --role reviewer --engine claude --loop
  factory.py work --role integrator --loop
  factory.py work --role groomer --engine local --once
  factory.py run  --role slicer  --engine claude --issue 12 --milestones "M0,M1"
  factory.py run  --role intake|architect|planner|verifier|scribe --engine claude --issue 12
  factory.py janitor                      # meant for GitHub Actions (hourly)
  factory.py status                       # show board counts and this worker's budget
  factory.py move --issue 34 --stage Blocked [--remove-label needs-human] [--comment TEXT]   # human helper
  factory.py eval-reviewer --build-set | --engine local [--limit N] [--fresh] [--no-judge]    # see eval_reviewer.py

Requires: python3 (3.9+), PyYAML, git, gh (logged in), and the engine CLIs you use.
State lives in GitHub. Local files: ~/.factory/{worker.yml,ledger.jsonl,logs/,repos/,work/}.
"""
from __future__ import annotations

import argparse
import contextlib
import dataclasses
import fcntl
import datetime as dt
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    sys.exit("PyYAML missing: python3 -m pip install pyyaml")

HERE = Path(__file__).resolve().parent
FACTORY_ROOT = HERE.parent.parent          # repo root of the kit
AGENTS_DIR = FACTORY_ROOT / "agents"
UTC = dt.timezone.utc


# ----------------------------------------------------------------- utilities
def now() -> dt.datetime:
    return dt.datetime.now(UTC)


def iso(t: dt.datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s: str) -> dt.datetime:
    return dt.datetime.strptime(s.replace(".000", ""), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def log(msg: str) -> None:
    print(f"[{iso(now())}] {msg}", flush=True)


def sh(cmd: list[str], cwd: str | Path | None = None, check: bool = True,
       env: dict | None = None, input_text: str | None = None, timeout: int | None = None) -> str:
    """Run a command, return stdout. Raise on failure if check."""
    res = subprocess.run(cmd, cwd=cwd, env=env, input=input_text, text=True,
                         capture_output=True, timeout=timeout)
    if check and res.returncode != 0:
        raise RuntimeError(f"command failed ({res.returncode}): {' '.join(cmd)}\n{res.stderr.strip()}")
    return res.stdout


def gh_json(args: list[str]):
    out = sh(["gh", *args])
    return json.loads(out) if out.strip() else None


def block(text: str, name: str) -> str | None:
    """Return text between '=== NAME ===' and the next '=== END ==='."""
    m = re.search(rf"===\s*{re.escape(name)}\s*===\s*\n(.*?)\n===\s*END\s*===", text, re.S)
    return m.group(1).strip() if m else None


def result_line(text: str) -> tuple[str, str]:
    lines = [l for l in text.splitlines() if l.strip().startswith("FACTORY-RESULT:")]
    if not lines:
        return "failed", "no FACTORY-RESULT line in engine output"
    parts = lines[-1].split(":", 1)[1].strip().split(" ", 1)
    status = parts[0].lower()
    if status not in {"ok", "handoff", "blocked", "failed"}:
        status = "failed"
    return status, parts[1] if len(parts) > 1 else ""


def load_prompt(role: str) -> str:
    text = (AGENTS_DIR / f"{role}.md").read_text()
    m = re.search(r"## Prompt.*?```[a-z]*\n(.*?)```", text, re.S)
    if not m:
        raise SystemExit(f"agents/{role}.md has no ## Prompt code block")
    # The worker runs in the product repo, where agents/*.md does not exist, so send the
    # role's guide (Mission, Rules, exact output format) with the prompt.
    guide = text[:text.index("## Prompt")].strip()
    return (f"{m.group(1)}\n\nRole guide: this is agents/{role}.md. Follow its Rules and "
            f"its output format exactly.\n<<<\n{guide}\n>>>\n" + standards_block())


def standards_block() -> str:
    """Taste files and human gates, sent with every role's prompt (the product repo has neither)."""
    parts = []
    taste = FACTORY_ROOT / "taste"
    if taste.is_dir():
        for f in sorted(taste.glob("*.md")):
            if f.name != "README.md":
                parts.append(f.read_text().strip())
    try:
        gates = yaml.safe_load((FACTORY_ROOT / "factory" / "factory.yml").read_text()).get("human_gates") or []
    except Exception:
        gates = []
    out = "\nFactory standards (decided by the humans; follow them and do not ask about what they answer):\n<<<\n"
    out += "\n\n".join(parts) if parts else "(none recorded)"
    out += "\n>>>\n"
    if gates:
        out += ("Human gates: never decide these yourself. If your task needs one, raise it for a human "
                "the way your role guide says, or end with FACTORY-RESULT: blocked and name the gate.\n")
        out += "".join(f"- {g}\n" for g in gates)
    out += ("Lessons: if this job taught you something a future job should know (a tool quirk, a missing "
            "permission, a repeated failure, a preference the human stated), write one line per lesson "
            "before your FACTORY-RESULT line, as: FACTORY-LESSON: <one sentence>. Write none if nothing new.\n")
    return out


def fill(template: str, values: dict) -> str:
    def rep(m):
        return str(values.get(m.group(1), ""))
    return re.sub(r"\{\{([A-Z_]+)\}\}", rep, template)


# ----------------------------------------------------------------- config
def deep_merge(base: dict, over: dict) -> dict:
    """Return base updated with over; nested dicts are merged, everything else replaced."""
    out = dict(base)
    for k, v in over.items():
        out[k] = deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


class Config:
    def __init__(self, worker_path: str | None):
        self.shared = yaml.safe_load((FACTORY_ROOT / "factory" / "factory.yml").read_text())
        wp = Path(os.path.expanduser(worker_path or "~/.factory/worker.yml"))
        self.worker = yaml.safe_load(wp.read_text()) if wp.exists() else {}
        self.work_dir = Path(os.path.expanduser(self.worker.get("work_dir", "~/.factory")))
        for sub in ("logs", "repos", "work"):
            (self.work_dir / sub).mkdir(parents=True, exist_ok=True)

    def products(self, only: str | None = None) -> list[dict]:
        """Products from factory.yml, each merged with the shared defaults."""
        prods = self.shared.get("products") or []
        if not prods:
            raise SystemExit("factory.yml has no products: list")
        out = []
        for pr in prods:
            if only and pr["name"] != only:
                continue
            merged = deep_merge({k: v for k, v in self.shared.items() if k != "products"}, pr)
            merged.setdefault("project_owner", pr["repo"].split("/")[0])
            out.append(merged)
        if only and not out:
            raise SystemExit(f"no product named '{only}' in factory.yml")
        return out

    @property
    def worker_id(self) -> str:
        return self.worker.get("worker_id") or os.uname().nodename

    def engine(self, name: str) -> dict:
        engines = self.worker.get("engines", {})
        if name not in engines:
            raise SystemExit(f"engine '{name}' not configured in worker.yml")
        return engines[name]

    @staticmethod
    def tools(s: str | None) -> str:
        return ",".join(t.strip() for t in (s or "").split(",") if t.strip())


# ----------------------------------------------------------------- board (GitHub Projects)
class Board:
    def __init__(self, cfg: Config, product: dict):
        self.cfg = cfg
        self.product = product
        self.org = product["project_owner"]
        self.number = str(product["project_number"])
        self.field_name = product["board"]["field"]
        self._meta = None
        self._cache_dir = cfg.work_dir / "cache"

    # Board reads go through GraphQL, whose 5,000/h budget is shared by every worker and the
    # operator on this GitHub login. One idle cycle runs three roles back to back; a short
    # on-disk cache lets them share one listing. Every board write drops it.
    ITEMS_TTL_S = 240
    META_TTL_S = 3600

    def _cache_path(self, kind: str) -> Path:
        return self._cache_dir / f"board-{self.org}-{self.number}-{kind}.json"

    def _cache_get(self, kind: str, ttl: float):
        p = self._cache_path(kind)
        try:
            if time.time() - p.stat().st_mtime < ttl:
                return json.loads(p.read_text())
        except (OSError, ValueError):
            pass
        return None

    def _cache_put(self, kind: str, value) -> None:
        try:
            self._cache_dir.mkdir(parents=True, exist_ok=True)
            tmp = self._cache_path(kind).with_suffix(f".{os.getpid()}.tmp")
            tmp.write_text(json.dumps(value))
            tmp.replace(self._cache_path(kind))
        except OSError:
            pass

    def invalidate(self) -> None:
        self._cache_path("items").unlink(missing_ok=True)

    def meta(self) -> dict:
        if self._meta is None:
            self._meta = self._cache_get("meta", self.META_TTL_S)
        if self._meta is None:
            proj = gh_json(["project", "view", self.number, "--owner", self.org, "--format", "json"])
            fields = gh_json(["project", "field-list", self.number, "--owner", self.org,
                              "--format", "json", "-L", "100"])["fields"]
            self._meta = {"project_id": proj["id"], "fields": {f["name"]: f for f in fields}}
            self._cache_put("meta", self._meta)
        return self._meta

    def items(self) -> list[dict]:
        cached = self._cache_get("items", self.ITEMS_TTL_S)
        if cached is not None:
            return cached
        data = gh_json(["project", "item-list", self.number, "--owner", self.org,
                        "--format", "json", "-L", "1000"])
        items = []
        for it in data.get("items", []):
            norm = {k.lower(): v for k, v in it.items()}
            items.append(norm)
        self._cache_put("items", items)
        return items

    def stage_of(self, item: dict) -> str:
        return item.get(self.field_name.lower(), "") or ""

    _ITEM_QUERY = """query($url: URI!) { resource(url: $url) {
      ... on Issue { projectItems(first: 20) { nodes { id project { number owner {
        ... on Organization { login } ... on User { login } } } } } }
      ... on PullRequest { projectItems(first: 20) { nodes { id project { number owner {
        ... on Organization { login } ... on User { login } } } } } } } }"""

    def find_item(self, url: str) -> dict | None:
        """This board's item for an issue/PR URL, or None. Asks for that one issue's project
        items (a few GraphQL points) instead of listing the whole board (hundreds)."""
        try:
            data = gh_json(["api", "graphql", "-f", f"query={self._ITEM_QUERY}", "-f", f"url={url}"])
            nodes = ((((data or {}).get("data") or {}).get("resource") or {})
                     .get("projectItems") or {}).get("nodes") or []
            for n in nodes:
                p = n.get("project") or {}
                if (str(p.get("number")) == str(self.number)
                        and ((p.get("owner") or {}).get("login") or "").lower() == self.org.lower()):
                    return {"id": n["id"]}
            return None
        except Exception:  # fall back to the full listing
            pass
        for it in self.items():
            if (it.get("content") or {}).get("url") == url:
                return it
        return None

    def add(self, url: str) -> str:
        out = gh_json(["project", "item-add", self.number, "--owner", self.org, "--url", url,
                       "--format", "json"])
        self.invalidate()
        return out["id"]

    def _set_select(self, item_id: str, field: str, value: str) -> None:
        f = self.meta()["fields"].get(field)
        if not f:
            raise RuntimeError(f"project has no field '{field}'")
        opt = next((o for o in f.get("options", []) if o["name"].lower() == value.lower()), None)
        if not opt:
            raise RuntimeError(f"field '{field}' has no option '{value}'")
        sh(["gh", "project", "item-edit", "--id", item_id, "--field-id", f["id"],
            "--project-id", self.meta()["project_id"], "--single-select-option-id", opt["id"]])
        self.invalidate()

    def set_number(self, item_id: str, field: str, value: float) -> None:
        f = self.meta()["fields"].get(field)
        if f:
            sh(["gh", "project", "item-edit", "--id", item_id, "--field-id", f["id"],
                "--project-id", self.meta()["project_id"], "--number", str(value)])
            self.invalidate()

    def move(self, url: str, stage: str, dry: bool = False) -> None:
        log(f"move {url} -> {stage}")
        if dry:
            return
        it = self.find_item(url)
        item_id = it["id"] if it else self.add(url)
        self._set_select(item_id, self.field_name, stage)

    def set_select(self, url: str, field: str, value: str) -> None:
        it = self.find_item(url)
        item_id = it["id"] if it else self.add(url)
        try:
            self._set_select(item_id, field, value)
        except RuntimeError as e:
            log(f"warn: {e}")


# ----------------------------------------------------------------- issues, labels, claims
def issue_view(repo: str, number: int) -> dict:
    return gh_json(["issue", "view", str(number), "-R", repo, "--json",
                    "number,title,body,url,labels,assignees,comments,author,state"])


def labels_of(obj: dict) -> set[str]:
    return {l["name"] for l in obj.get("labels", [])}


def label_value(labels: set[str], prefix: str, default: str = "") -> str:
    for l in labels:
        if l.startswith(prefix + ":"):
            return l.split(":", 1)[1]
    return default


def edit_labels(repo: str, number: int, add=(), remove=(), kind="issue", dry=False) -> None:
    if dry:
        log(f"labels #{number} +{list(add)} -{list(remove)}")
        return
    cmd = ["gh", kind, "edit", str(number), "-R", repo]
    for l in add:
        cmd += ["--add-label", l]
    for l in remove:
        cmd += ["--remove-label", l]
    if add or remove:
        sh(cmd, check=False)


def comment(repo: str, number: int, body: str, kind="issue", dry=False) -> None:
    log(f"comment #{number}: {body.splitlines()[0][:100]}")
    if not dry:
        sh(["gh", kind, "comment", str(number), "-R", repo, "--body-file", "-"], input_text=body)


CLAIM_RE = re.compile(r"^factory-(claim|heartbeat|release):\s*(\S+)\s+(\S+)?\s*(\S+)?", re.M)


def claim_events(comments: list[dict]) -> list[tuple[str, str, str, str]]:
    """(kind, worker, timestamp, nonce) in order."""
    ev = []
    for c in comments:
        for m in CLAIM_RE.finditer(c.get("body", "")):
            ev.append((m.group(1), m.group(2), m.group(3) or c.get("createdAt", ""), m.group(4) or ""))
    return ev


def current_claim(comments: list[dict]):
    """Return (worker, nonce, last_activity_ts) of the live claim, or None."""
    owner = None
    for kind, worker, ts, nonce in claim_events(comments):
        if kind == "release":
            if owner and (worker == owner[0] or worker == "janitor"):
                owner = None
        elif kind == "claim":
            if owner is None:
                owner = [worker, nonce, ts]
        elif kind == "heartbeat" and owner and worker == owner[0]:
            owner[2] = ts
    return tuple(owner) if owner else None


def try_claim(cfg: Config, repo: str, number: int, kind="issue", dry=False) -> str | None:
    nonce = secrets.token_hex(4)
    comment(repo, number, f"factory-claim: {cfg.worker_id} {iso(now())} {nonce}", kind, dry)
    if dry:
        return nonce
    time.sleep(3)
    data = gh_json([kind, "view", str(number), "-R", repo, "--json", "comments"])
    cur = current_claim(data["comments"])
    if cur and cur[0] == cfg.worker_id and cur[1] == nonce:
        if kind == "issue":
            sh(["gh", "issue", "edit", str(number), "-R", repo, "--add-assignee", "@me"], check=False)
        return nonce
    comment(repo, number, f"factory-release: {cfg.worker_id} {iso(now())} {nonce} (lost race)", kind)
    return None


def release(cfg: Config, repo: str, number: int, nonce: str, note="", kind="issue", dry=False) -> None:
    comment(repo, number, f"factory-release: {cfg.worker_id} {iso(now())} {nonce} {note}".strip(), kind, dry)
    if kind == "issue" and not dry:
        sh(["gh", "issue", "edit", str(number), "-R", repo, "--remove-assignee", "@me"], check=False)


def free_of_claims(cfg: Config, prod: dict, repo: str, number: int, comments: list[dict], kind="issue",
                   dry=False) -> bool:
    """True if nobody holds a live claim. A claim past the timeout belongs to a dead worker: release
    it here, because the janitor only looks at In Progress cards (not at PRs, Backlog or Ready)."""
    cur = current_claim(comments)
    if not cur:
        return True
    limit = dt.timedelta(minutes=prod["claims"]["timeout_minutes"])
    if not cur[2] or now() - parse_iso(cur[2]) <= limit:
        return False
    comment(repo, number, f"factory-release: janitor {iso(now())} - stale claim released", kind, dry)
    return True


BUILT_BY_RE = re.compile(r"^Built-by:\s*(\S+)", re.M)
MAX_REVIEW_FAILURES = 2  # reviews without a usable verdict before an engine gives up on a PR


def review_failures(comments: list[dict], engine: str) -> int:
    """Failed reviews by this engine since the PR's last rework."""
    n = 0
    for c in comments:
        if c["body"].startswith("Rework pushed by"):
            n = 0
        elif c["body"].startswith(f"factory-review-failed: {engine} "):
            n += 1
    return n


MAX_ATTEMPTS = 4  # failures, script errors or handoffs on one card before a human is asked


def attempts(comments: list[dict], prefix: str, allowed: set[str]) -> int:
    """Comments starting with prefix since the last human answer, usage-limit handoffs excluded."""
    n = 0
    for c in comments:
        if answers([c], allowed):
            n = 0
        elif c["body"].startswith(prefix) and "Usage limit reached" not in c["body"]:
            n += 1
    return n


QUESTION_RE = re.compile(r"^(factory-blocked:|factory-rework:|Question for humans:)")
ANSWER_RE = re.compile(r"^(answer|decision):", re.I)


def answers(comments: list[dict], allowed: set[str]) -> list[str]:
    """Comments a human wrote as `answer: ...` or `decision: ...`. Workers may share the human's
    login, so the prefix (never written by a worker) is what tells them apart. They go into prompts,
    so with no allowed_authors nobody is trusted."""
    return [c["body"] for c in comments if ANSWER_RE.match(c["body"])
            and (c.get("author") or {}).get("login") in allowed]


def with_answers(iss: dict, allowed: set[str]) -> str:
    """The issue body plus the humans' answers, so the next agent sees them."""
    got = answers(iss.get("comments", []), allowed)
    return (iss["body"] or "") + ("\n\n### Answers from the humans\n" + "\n\n".join(got) if got else "")


def latest_marked_comment(comments: list[dict], marker: str) -> str:
    bodies = [c["body"] for c in comments if c.get("body", "").startswith(marker)]
    return bodies[-1] if bodies else ""


# ----------------------------------------------------------------- pace ledger
class Ledger:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.path = cfg.work_dir / "ledger.jsonl"

    def entries(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(l) for l in self.path.read_text().splitlines() if l.strip()]

    def record(self, **kw) -> None:
        kw["ts"] = iso(now())
        kw["worker"] = self.cfg.worker_id
        with self.path.open("a") as f:
            f.write(json.dumps(kw) + "\n")

    def can_start(self, engine: str) -> tuple[bool, str]:
        pace = self.cfg.engine(engine).get("pace", {})
        ents = [e for e in self.entries() if e.get("engine") == engine]
        t = now()
        for e in reversed(ents):
            if e.get("event") == "limit":
                until = parse_iso(e["ts"]) + dt.timedelta(minutes=pace.get("cooldown_minutes_on_limit", 60))
                if t < until:
                    return False, f"cooling down after usage limit until {iso(until)}"
                break
        jobs = [parse_iso(e["ts"]) for e in ents if e.get("event") == "job"]
        win = dt.timedelta(hours=pace.get("window_hours", 5))
        if sum(1 for j in jobs if t - j < win) >= pace.get("max_jobs_per_window", 10**6):
            return False, "window job cap reached"
        if sum(1 for j in jobs if t - j < dt.timedelta(days=7)) >= pace.get("max_jobs_per_week", 10**6):
            return False, "weekly job cap reached"
        return True, ""


# ----------------------------------------------------------------- machine health
def low_resources(cfg: Config) -> str | None:
    """Why this machine should not start an engine job now, or None if it is fine."""
    floor = float(cfg.worker.get("min_free_disk_gb", 20))
    free = shutil.disk_usage(cfg.work_dir).free / 1e9
    if free < floor:
        return f"only {free:.0f} GB disk free (min_free_disk_gb: {floor:g})"
    if sys.platform == "darwin":
        try:  # 1 normal, 2 warning, 4 critical. A loaded local model often causes a warning.
            level = sh(["/usr/sbin/sysctl", "-n", "kern.memorystatus_vm_pressure_level"], timeout=10).strip()
        except Exception:  # an unreadable gauge must not stop the factory
            return None
        if level == "4":
            return "macOS reports critical memory pressure"
    return None


JOB_LOG_RE = re.compile(r"^\d{4}-\d\d-\d\dT\d{6}Z_[^_]+_.+\.log$")


def clean_logs(cfg: Config) -> int:
    """Delete engine job logs older than log_retention_days (0 keeps them all). Service logs stay."""
    days = float(cfg.worker.get("log_retention_days", 30))
    if days <= 0:
        return 0
    old, n = time.time() - days * 86400, 0
    for p in (cfg.work_dir / "logs").iterdir():
        try:
            if JOB_LOG_RE.match(p.name) and p.stat().st_mtime < old:
                p.unlink()
                n += 1
        except FileNotFoundError:  # another worker got there first
            pass
    if n:
        log(f"deleted {n} job logs older than {days:g} days")
    return n


# ----------------------------------------------------------------- git worktrees
# Several worker processes can run on one machine and share one clone per repo.
# Each job gets its own worktree folder and holds a lock on its branch for the whole
# job, not just while the worktree is made. The engine process inherits that lock, so
# if this script dies and the engine keeps running, no other job on this machine can
# take the branch (and delete the folder under it) until the engine has exited too.

class BranchBusy(RuntimeError):
    """Another job on this machine is still working on this branch."""


class Terminated(RuntimeError):
    """The worker got SIGTERM or SIGHUP, e.g. from the local-worker watchdog."""


@dataclasses.dataclass
class Job:
    repo: str
    branch: str
    path: Path
    base: Path           # the shared clone
    start: str           # commit the worktree started at
    remote_start: str    # origin/<branch> when the job started; "" = no remote branch
    lock_fd: int


_JOBS: dict[Path, Job] = {}


def job_for(wt: Path) -> Job:
    job = _JOBS.get(Path(wt).resolve())
    if not job:
        raise RuntimeError(f"{wt} is not the worktree of a running job")
    return job


@contextlib.contextmanager
def repo_lock(cfg: Config, repo: str):
    """Serialize git operations on the shared clone between worker processes on this machine."""
    lock = cfg.work_dir / "repos" / (repo.replace("/", "__") + ".lock")
    with open(lock, "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def repo_clone(cfg: Config, repo: str) -> Path:
    path = cfg.work_dir / "repos" / repo.replace("/", "__")
    if not path.exists():
        sh(["gh", "repo", "clone", repo, str(path)])
    sh(["git", "fetch", "--prune", "origin"], cwd=path)
    return path


def rev(cwd: Path, ref: str) -> str:
    return sh(["git", "rev-parse", "--verify", f"{ref}^{{commit}}"], cwd=cwd).strip()


def is_ancestor(cwd: Path, a: str, b: str) -> bool:
    return subprocess.run(["git", "merge-base", "--is-ancestor", a, b], cwd=cwd,
                          capture_output=True).returncode == 0


@contextlib.contextmanager
def job_worktree(cfg: Config, repo: str, branch: str, from_existing: bool):
    """A fresh worktree for one job, on `branch`, removed when the job ends.

    Raises BranchBusy if another job on this machine holds the branch."""
    locks = cfg.work_dir / "locks"
    locks.mkdir(parents=True, exist_ok=True)
    key = f"{repo.replace('/', '__')}__{branch.replace('/', '_')}"
    fd = os.open(locks / f"{key}.lock", os.O_RDWR | os.O_CREAT, 0o644)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise BranchBusy(f"branch {branch} of {repo} is in use by another job on this machine") from None
        base_branch = cfg.shared.get("base_branch", "main")
        with repo_lock(cfg, repo):
            base = repo_clone(cfg, repo)
            _clear_stale_worktrees(base, branch, base_branch)
            remote_start = rev(base, f"refs/remotes/origin/{branch}") if from_existing else ""
            start = f"origin/{branch}" if from_existing else f"origin/{base_branch}"
            wt = cfg.work_dir / "work" / f"{key}__{secrets.token_hex(3)}"
            sh(["git", "worktree", "add", "-B", branch, str(wt), start], cwd=base)
        wt = wt.resolve()
        _JOBS[wt] = Job(repo, branch, wt, base, rev(wt, "HEAD"), remote_start, fd)
        try:
            yield wt
        finally:
            _JOBS.pop(wt, None)
            with repo_lock(cfg, repo):
                _remove_worktree(base, wt, branch, base_branch)
    finally:
        os.close(fd)  # releases the branch lock, unless an engine still holds it


def _save_unpushed(base: Path, wt: Path, branch: str, base_branch: str) -> bool:
    """Keep work that is in `wt` but not on origin under refs/factory/saved/. False if that failed."""
    try:
        if sh(["git", "status", "--porcelain"], cwd=wt).strip():
            sh(["git", "add", "-A"], cwd=wt)
            sh(["git", "commit", "-q", "--no-verify", "-m", "factory: uncommitted work saved before cleanup"], cwd=wt)
        head = rev(wt, "HEAD")
        for known in (f"refs/remotes/origin/{branch}", f"refs/remotes/origin/{base_branch}"):
            if sh(["git", "rev-parse", "--verify", "-q", known], cwd=base, check=False).strip() \
                    and is_ancestor(base, head, known):
                return True  # nothing that origin doesn't have
        ref = f"refs/factory/saved/{branch}/{iso(now()).replace(':', '')}-{head[:8]}"
        sh(["git", "update-ref", ref, head], cwd=base)
        log(f"kept unpushed work of {branch} at {ref}")
        return True
    except Exception as e:
        log(f"could not save the work in {wt}, leaving it in place: {e}")
        return False


def _remove_worktree(base: Path, wt: Path, branch: str, base_branch: str) -> None:
    if wt.exists() and not _save_unpushed(base, wt, branch, base_branch):
        return
    sh(["git", "worktree", "remove", "--force", str(wt)], cwd=base, check=False)
    shutil.rmtree(wt, ignore_errors=True)
    sh(["git", "worktree", "prune"], cwd=base, check=False)


def _clear_stale_worktrees(base: Path, branch: str, base_branch: str) -> None:
    """Remove worktrees left on `branch` by jobs that died. Only call with the branch lock held:
    then no live job, and no engine of a dead one, can be using them."""
    sh(["git", "worktree", "prune"], cwd=base, check=False)
    path = None
    for line in sh(["git", "worktree", "list", "--porcelain"], cwd=base).splitlines():
        if line.startswith("worktree "):
            path = Path(line[len("worktree "):])
        elif line == f"branch refs/heads/{branch}" and path and path.resolve() != base.resolve():
            log(f"removing stale worktree {path}")
            _remove_worktree(base, path, branch, base_branch)


# ----------------------------------------------------------------- local clean-up
# Jobs remove their own worktrees, but a job killed with SIGKILL, or a machine that lost
# power, leaves its worktree behind; a branch that is never worked on again (a merged PR)
# keeps it forever. Work that was never pushed is kept under refs/factory/saved/, which
# also only grows. prune_local_state() clears both, and never touches a branch whose lock
# is held, so a running job or a still-running engine of a dead one is safe.

SAVED_REF_TS = re.compile(r"/(\d{4}-\d{2}-\d{2}T\d{6}Z)-[0-9a-f]+$")


def job_lock_path(cfg: Config, clone: str, key: str) -> Path:
    """The lock a job holds while it uses a worktree: key is its branch, or detached_key() for a
    detached worktree. Same naming as job_worktree()."""
    return cfg.work_dir / "locks" / f"{clone}__{key.replace('/', '_')}.lock"


def detached_key(wt: Path) -> str:
    """Lock key for a worktree with no branch (the reviewer eval checks out old commits detached)."""
    return f"detached-{wt.name}"


def _branch_lock_free(cfg: Config, clone: str, branch: str) -> int | None:
    """Take a branch's job lock without waiting. Returns the fd (caller closes it), or None if busy."""
    lock = job_lock_path(cfg, clone, branch)
    if not lock.exists():
        return os.open(os.devnull, os.O_RDONLY)  # nobody has ever locked it
    fd = os.open(lock, os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd
    except BlockingIOError:
        os.close(fd)
        return None


def prune_local_state(cfg: Config, dry: bool = False) -> list[str]:
    """Remove leftover job worktrees and old saved refs. Returns what was (or would be) done."""
    done: list[str] = []
    keep_days = float(cfg.worker.get("saved_refs_keep_days", 14))
    stale_h = float(cfg.worker.get("stale_worktree_hours", 6))
    base_branch = cfg.shared.get("base_branch", "main")
    work = (cfg.work_dir / "work").resolve()
    registered: set[Path] = set()
    for clone_dir in sorted(p for p in (cfg.work_dir / "repos").iterdir() if (p / ".git").exists()):
        clone = clone_dir.name
        with repo_lock(cfg, clone):  # repo_lock keys on the clone's folder name
            if not dry:
                sh(["git", "worktree", "prune"], cwd=clone_dir, check=False)
            path, branch = None, None
            entries = []
            for line in sh(["git", "worktree", "list", "--porcelain"], cwd=clone_dir).splitlines() + [""]:
                if line.startswith("worktree "):
                    path, branch = Path(line[len("worktree "):]).resolve(), None
                elif line.startswith("branch refs/heads/"):
                    branch = line[len("branch refs/heads/"):]
                elif not line and path:
                    entries.append((path, branch))
                    path = None
            for wt, branch in entries:
                registered.add(wt)
                if wt == clone_dir.resolve() or work not in wt.parents:
                    continue
                try:
                    age_h = (time.time() - wt.stat().st_mtime) / 3600
                except FileNotFoundError:
                    continue
                if age_h < stale_h:
                    continue
                fd = _branch_lock_free(cfg, clone, branch or detached_key(wt))
                if fd is None:
                    continue  # a job, or an engine that outlived its worker, is still on it
                try:
                    done.append(f"remove leftover worktree {wt} ({branch or 'detached'}, {age_h:.0f} h old)")
                    if dry:
                        pass
                    elif branch:
                        _remove_worktree(clone_dir, wt, branch, base_branch)
                    else:  # no branch to save work on; detached worktrees hold only disposable files
                        sh(["git", "worktree", "remove", "--force", str(wt)], cwd=clone_dir, check=False)
                        job_lock_path(cfg, clone, detached_key(wt)).unlink(missing_ok=True)
                finally:
                    os.close(fd)
            cutoff = now() - dt.timedelta(days=keep_days)
            for ref in sh(["git", "for-each-ref", "--format=%(refname)", "refs/factory/saved/"],
                          cwd=clone_dir).split():
                m = SAVED_REF_TS.search(ref)
                if not m or dt.datetime.strptime(m.group(1), "%Y-%m-%dT%H%M%SZ").replace(tzinfo=UTC) > cutoff:
                    continue
                done.append(f"delete saved ref {clone}:{ref}")
                if not dry:
                    sh(["git", "update-ref", "-d", ref], cwd=clone_dir)
    # folders in work/ that no clone knows about (a crash between mkdir and worktree add, say)
    if work.exists():
        for d in work.iterdir():
            if d.resolve() in registered or not d.is_dir():
                continue
            if (time.time() - d.stat().st_mtime) / 3600 < stale_h:
                continue
            done.append(f"remove unregistered folder {d}")
            if not dry:
                shutil.rmtree(d, ignore_errors=True)
    for line in done:
        log(("would " if dry else "") + line)
    return done


def prune_if_due(cfg: Config) -> None:
    """Run prune_local_state at most every cleanup_hours (default 6); never fail a worker over it."""
    stamp = cfg.work_dir / "last-cleanup"
    every = float(cfg.worker.get("cleanup_hours", 6))
    if every <= 0 or (stamp.exists() and time.time() - stamp.stat().st_mtime < every * 3600):
        return
    try:
        prune_local_state(cfg)
    except Exception as e:
        log(f"clean-up skipped: {e}")
    stamp.touch()


def remote_branch_exists(cfg: Config, repo: str, branch: str) -> bool:
    with repo_lock(cfg, repo):
        base = repo_clone(cfg, repo)
    return bool(sh(["git", "ls-remote", "--heads", "origin", branch], cwd=base).strip())


def commit_all(wt: Path, message: str) -> None:
    if sh(["git", "status", "--porcelain"], cwd=wt).strip():
        sh(["git", "add", "-A"], cwd=wt)
        sh(["git", "commit", "-m", message], cwd=wt)


def has_new_commits(cfg: Config, wt: Path) -> bool:
    base_branch = cfg.shared.get("base_branch", "main")
    return bool(sh(["git", "log", f"origin/{base_branch}..HEAD", "--oneline"], cwd=wt).strip())


def push(wt: Path, branch: str, allow_rewrite=False, dry=False) -> None:
    """Push the job's branch, after checking the worktree is still what the job started.

    - HEAD must still be `branch` (an agent or a second job may have switched it).
    - HEAD must still contain the job's start commit, unless allow_rewrite (a rebase).
    - The remote branch must still be where it was when the job started (explicit lease),
      so a push never overwrites work another machine pushed meanwhile."""
    if branch in {"main", "master"}:
        raise SystemExit("refusing to push to the base branch")
    job = job_for(wt)
    if branch != job.branch:
        raise RuntimeError(f"refusing to push: job is on {job.branch}, asked to push {branch}")
    head = sh(["git", "symbolic-ref", "-q", "--short", "HEAD"], cwd=wt, check=False).strip()
    if head != branch:
        raise RuntimeError(f"refusing to push: worktree is on '{head or 'a detached HEAD'}', expected '{branch}'")
    if not allow_rewrite and not is_ancestor(wt, job.start, "HEAD"):
        raise RuntimeError(f"refusing to push {branch}: HEAD no longer contains the commit "
                           f"this job started from ({job.start[:8]})")
    if dry:
        log(f"push {branch}")
        return
    sh(["git", "push", "-u", f"--force-with-lease=refs/heads/{branch}:{job.remote_start}",
        "origin", f"refs/heads/{branch}:refs/heads/{branch}"], cwd=wt)


# ----------------------------------------------------------------- engines
def _kill_group(proc: subprocess.Popen) -> None:
    """Stop a process and everything it started (it leads its own process group)."""
    for sig, wait in ((signal.SIGTERM, 10), (signal.SIGKILL, 5)):
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            return
        try:
            proc.wait(timeout=wait)
            return
        except subprocess.TimeoutExpired:
            continue


def run_process_group(cmd: list[str], cwd: Path, env: dict, timeout_s: int) -> tuple[str, int, bool]:
    """Run an engine in its own process group, so a timeout or a stopped worker ends the
    engine and every tool it started, not just the top process. The engine inherits the
    job's branch lock: while any of it is still alive, no other job can take the branch.
    Returns (stdout + stderr, exit code, timed_out)."""
    job = _JOBS.get(Path(cwd).resolve())
    proc = subprocess.Popen(cmd, cwd=cwd, env=env, text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, start_new_session=True,
                            pass_fds=(job.lock_fd,) if job else ())
    try:
        out, err = proc.communicate(timeout=timeout_s)
        return (out or "") + "\n" + (err or ""), proc.returncode, False
    except subprocess.TimeoutExpired:
        _kill_group(proc)
        try:
            out, err = proc.communicate(timeout=30)
        except subprocess.TimeoutExpired:  # a tool that left the group still holds the pipes
            out, err = "", ""
        return (out or "") + "\n" + (err or ""), 124, True
    except BaseException:  # Terminated, KeyboardInterrupt, ...: never leave the engine running
        _kill_group(proc)
        raise


def run_engine(cfg: Config, engine: str, prompt: str, cwd: Path, read_only=False,
               job_name="job", role: str | None = None) -> tuple[str, bool]:
    """Run the engine headless. Returns (combined output, hit_limit)."""
    ec = cfg.engine(engine)
    env = os.environ.copy()
    logf = cfg.work_dir / "logs" / f"{iso(now()).replace(':', '')}_{engine}_{job_name}.log"
    if engine in ("claude", "local"):
        tools = Config.tools(cfg.worker.get("review_tools" if read_only else "allowed_tools"))
        cmd = [ec.get("command", "claude"), "-p", prompt,
               "--max-turns", str(ec.get("max_turns_per_job", 40)),
               "--output-format", "text"]
        cmd += ["--permission-mode", "default" if read_only else "acceptEdits"]
        if tools:
            cmd += ["--allowedTools", tools]
        dis = Config.tools(cfg.worker.get("disallowed_tools"))
        if dis:
            cmd += ["--disallowedTools", dis]
        if engine == "claude":
            # Optional model pin: worker.yml role_models.<role> beats engines.claude.model.
            # With neither set, Claude Code uses your account's default model.
            model = (cfg.worker.get("role_models") or {}).get(role) or ec.get("model")
            if model:
                cmd += ["--model", str(model)]
        if engine == "local":
            env["ANTHROPIC_BASE_URL"] = ec["base_url"]
            env["ANTHROPIC_AUTH_TOKEN"] = str(ec.get("auth_token", "lmstudio"))
            env.pop("ANTHROPIC_API_KEY", None)
            for var in ("ANTHROPIC_MODEL", "ANTHROPIC_DEFAULT_OPUS_MODEL",
                        "ANTHROPIC_DEFAULT_SONNET_MODEL", "ANTHROPIC_DEFAULT_HAIKU_MODEL"):
                env[var] = ec["model"]
            # Claude Code doesn't know local model ids and assumes a 1M window; tell it the
            # context length the model was loaded with so auto-compact fires in time.
            if ec.get("context_tokens"):
                env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] = str(ec["context_tokens"])
            cmd += ["--model", ec["model"]]
    elif engine == "codex":
        cmd = [ec.get("command", "codex"), "exec",
               "--sandbox", "read-only" if read_only else "workspace-write",
               "-C", str(cwd), prompt]
    else:
        raise SystemExit(f"no adapter for engine '{engine}' — add one in run_engine()")
    log(f"engine {engine} start ({job_name}); log: {logf}")
    out, code, timed_out = run_process_group(cmd, cwd, env, int(ec.get("timeout_minutes", 90)) * 60)
    if timed_out:  # treated as a failed job; partial commits get pushed
        out += "\nFACTORY-RESULT: failed engine timed out"
    logf.write_text(out)
    record_lessons(cfg, out, engine, role, job_name)
    pats = cfg.shared.get("limit_error_patterns", [])
    hit = code != 0 and any(p.lower() in out.lower() for p in pats)
    if "FACTORY-RESULT:" not in out and any(p.lower() in out.lower() for p in pats):
        hit = True
    return out, hit


def record_lessons(cfg: Config, out: str, engine: str, role: str | None, job_name: str) -> None:
    """Append FACTORY-LESSON lines to ~/.factory/lessons.jsonl for the operator to review."""
    lessons = [l.strip().split(":", 1)[1].strip() for l in out.splitlines()
               if l.strip().startswith("FACTORY-LESSON:")]
    lessons = [l for l in lessons if l]
    if not lessons:
        return
    with (cfg.work_dir / "lessons.jsonl").open("a") as fh:
        for text in lessons:
            fh.write(json.dumps({"ts": iso(now()), "engine": engine, "role": role,
                                 "job": job_name, "lesson": text[:500]}) + "\n")


# ----------------------------------------------------------------- selection helpers
def risk_points(labels: set[str], item: dict) -> tuple[str, int]:
    risk = label_value(labels, "risk", "medium")
    pts = item.get("points")
    try:
        pts = int(float(pts)) if pts not in (None, "") else 3
    except ValueError:
        pts = 3
    return risk, pts


def eligible_builder(prod: dict, engine: str, labels: set[str], item: dict) -> bool:
    rule = prod["routing"]["builder"].get(engine)
    if not rule:
        return False
    want = label_value(labels, "engine", "any")
    if want not in ("any", engine):
        return False
    risk, pts = risk_points(labels, item)
    return pts <= rule["max_points"] and risk in rule["risks"]


def board_issues_in(board: Board, stage: str) -> list[dict]:
    repos = {board.product["repo"]}
    out = []
    for it in board.items():
        c = it.get("content") or {}
        if board.stage_of(it) == stage and c.get("type") == "Issue" and c.get("repository") in repos:
            out.append(it)
    return out


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40]


# ----------------------------------------------------------------- roles
class Worker:
    def __init__(self, cfg: Config, engine: str | None, dry: bool, product: str | None = None):
        self.cfg, self.engine, self.dry = cfg, engine, dry
        self.ledger = Ledger(cfg)
        self.jobs: contextlib.ExitStack | None = None  # worktrees of the current pass
        self.boards = [Board(cfg, p) for p in cfg.products(product)]
        self.use(self.boards[0])

    def use(self, board: Board) -> None:
        """Switch the worker to one product: its board, repo and rules."""
        self.board, self.prod, self.repo = board, board.product, board.product["repo"]
        self.allowed = set(self.prod.get("allowed_authors", []))

    def run(self, role: str) -> bool:
        """One pass of a role over every product this worker serves; True if it did work."""
        why = None if role == "integrator" else low_resources(self.cfg)  # merging rarely needs an engine
        if why:
            log(f"not starting a {role} job: {why}")
            return False
        for b in self.boards:
            self.use(b)
            log(f"[{self.prod['name']}] {role}")
            with self.job_scope():
                did = getattr(self, role)()
            if did:
                return True
        return False

    @contextlib.contextmanager
    def job_scope(self):
        """Worktrees made inside this scope are removed (and their branch locks freed) at its end."""
        try:
            with contextlib.ExitStack() as self.jobs:
                yield
        finally:
            self.jobs = None

    def worktree(self, repo: str, branch: str, from_existing: bool) -> Path:
        if self.jobs is None:
            raise RuntimeError("worktree requested outside a job scope")
        return self.jobs.enter_context(job_worktree(self.cfg, repo, branch, from_existing))

    # ---------- builder
    def builder(self) -> bool:
        for it in board_issues_in(self.board, "Ready"):
            c = it["content"]
            repo, num = c["repository"], c["number"]
            iss = issue_view(repo, num)
            labels = labels_of(iss)
            if self.allowed and iss["author"]["login"] not in self.allowed:
                continue
            if not eligible_builder(self.prod, self.engine, labels, it):
                continue
            if not free_of_claims(self.cfg, self.prod, repo, num, iss["comments"], dry=self.dry):
                continue
            ok, why = self.ledger.can_start(self.engine)
            if not ok:
                log(f"budget: {why}")
                return False
            if self.dry:  # report the pick only: no claim, ledger entry, worktree or engine job
                log(f"dry-run: would build {repo}#{num} with {self.engine} on f/{num}-{slug(iss['title'])}")
                return True
            nonce = try_claim(self.cfg, repo, num, dry=self.dry)
            if not nonce:
                continue
            self.board.move(iss["url"], "In Progress", self.dry)
            try:
                self._build(repo, iss, labels, nonce)
            except Exception as e:  # never leave a claim dangling
                log(f"error: {e}")
                if isinstance(e, BranchBusy):
                    why = f"{self.cfg.worker_id}: another job on this machine is still on this branch; released"
                elif isinstance(e, Terminated):
                    why = f"{self.cfg.worker_id}: worker stopped mid-job ({e}); released"
                else:
                    why = f"{self.cfg.worker_id} script error (not counted as a model failure): {e}"
                comment(repo, num, f"factory-error: {why}", dry=self.dry)
                if "script error" in why:
                    self._retry_or_ask(repo, iss, f"factory-error: {self.cfg.worker_id} script error", str(e))
                else:
                    self.board.move(iss["url"], "Ready", self.dry)
                release(self.cfg, repo, num, nonce, "error", dry=self.dry)
                if isinstance(e, Terminated):
                    raise
            return True
        return False

    def _build(self, repo: str, iss: dict, labels: set[str], nonce: str) -> None:
        num = iss["number"]
        branch = f"f/{num}-{slug(iss['title'])}"
        existing = remote_branch_exists(self.cfg, repo, branch)
        wt = self.worktree(repo, branch, existing)
        handoff = latest_marked_comment(iss["comments"], "factory-handoff:")
        feedback = ""
        pr = self._pr_for_branch(repo, branch)
        if pr and "rework" in labels:
            prv = gh_json(["pr", "view", str(pr), "-R", repo, "--json", "comments,reviews"])
            texts = [c["body"] for c in prv.get("comments", []) + prv.get("reviews", [])
                     if "VERDICT: changes" in c.get("body", "")]
            feedback = texts[-1] if texts else ""
        prompt = fill(load_prompt("builder"), {
            "REPO": repo, "ISSUE_NUMBER": num, "ISSUE_TITLE": iss["title"],
            "ISSUE_BODY": with_answers(iss, self.allowed), "BRANCH": branch, "WORKER_ID": self.cfg.worker_id,
            "ENGINE": self.engine, "HANDOFF_NOTES": handoff, "REVIEW_FEEDBACK": feedback})
        self.ledger.record(engine=self.engine, event="job", role="builder", issue=f"{repo}#{num}")
        out, hit = run_engine(self.cfg, self.engine, prompt, wt, job_name=f"build{num}", role="builder")
        status, summary = result_line(out)
        commit_all(wt, f"#{num}: work in progress ({self.engine})")
        if hit:
            self.ledger.record(engine=self.engine, event="limit")
            status = "handoff"
        if status == "ok" and has_new_commits(self.cfg, wt):
            push(wt, branch, dry=self.dry)
            body = block(out, "PR BODY") or summary
            body = f"{body}\n\nCloses #{num}\n\nBuilt-by: {self.engine}\nWorker: {self.cfg.worker_id}\n"
            if pr:
                comment(repo, pr, f"Rework pushed by {self.engine}.\n\n{body}", kind="pr", dry=self.dry)
                edit_labels(repo, pr, remove=["verdict:changes", "verdict:approved", "needs-human"],
                            kind="pr", dry=self.dry)
            elif not self.dry:
                url = sh(["gh", "pr", "create", "-R", repo, "--head", branch,
                          "--base", self.prod.get("base_branch", "main"),
                          "--title", f"{iss['title']} (#{num})", "--body-file", "-"],
                         input_text=body).strip()
                pr_labels = [l for l in labels if l.startswith(("risk:", "type:", "area:"))]
                if pr_labels:
                    edit_labels(repo, int(url.rstrip("/").split("/")[-1]), add=pr_labels, kind="pr")
            edit_labels(repo, num, remove=["rework"], dry=self.dry)
            self.board.move(iss["url"], "In Review", self.dry)
            release(self.cfg, repo, num, nonce, "pr-opened", dry=self.dry)
        elif status == "blocked":
            comment(repo, num, f"factory-blocked: {summary}\n\n@{' @'.join(self.prod['humans'])}",
                    dry=self.dry)
            edit_labels(repo, num, add=["needs-human"], dry=self.dry)
            self.board.move(iss["url"], "Needs Human", self.dry)
            release(self.cfg, repo, num, nonce, "blocked", dry=self.dry)
        elif status == "handoff":
            if has_new_commits(self.cfg, wt):
                push(wt, branch, dry=self.dry)
            notes = block(out, "HANDOFF") or ("Usage limit reached; branch pushed as-is." if hit else summary)
            comment(repo, num, f"factory-handoff: {self.engine} on {self.cfg.worker_id}\n"
                               f"Branch: `{branch}`\n\n{notes}", dry=self.dry)
            if hit:
                self.board.move(iss["url"], "Ready", self.dry)
            else:
                self._retry_or_ask(repo, iss, "factory-handoff:", summary)
            release(self.cfg, repo, num, nonce, "handoff", dry=self.dry)
        else:  # failed, or "ok" without any commits
            if status == "ok":
                summary = "engine reported ok but produced no commits"
            if has_new_commits(self.cfg, wt):  # e.g. turn limit hit mid-task: keep the work
                push(wt, branch, dry=self.dry)
                comment(repo, num, f"factory-handoff: {self.engine} on {self.cfg.worker_id} stopped early "
                                   f"({summary}). Partial work is on branch `{branch}`.", dry=self.dry)
            fails = sum(1 for c in iss["comments"] if c["body"].startswith(f"factory-failed: {self.engine}")) + 1
            comment(repo, num, f"factory-failed: {self.engine} attempt {fails}: {summary}", dry=self.dry)
            r = self.prod["routing"]
            if self.engine == "local" and fails >= r.get("escalate_local_after_failures", 2):
                to = r.get("escalate_to", "claude")
                edit_labels(repo, num, add=[f"engine:{to}"],
                            remove=[l for l in labels if l.startswith("engine:")], dry=self.dry)
                comment(repo, num, f"Escalated to engine:{to} after {fails} local attempts.", dry=self.dry)
            self._retry_or_ask(repo, iss, f"factory-failed: {self.engine}", summary)
            release(self.cfg, repo, num, nonce, "failed", dry=self.dry)

    def _retry_or_ask(self, repo: str, iss: dict, prefix: str, why: str) -> None:
        """Back to Ready, or to a human once this keeps happening: unattended workers would
        otherwise spend the whole usage budget on one hopeless card. iss predates this attempt."""
        tries = attempts(iss["comments"], prefix, self.allowed) + 1
        if tries < MAX_ATTEMPTS:
            self.board.move(iss["url"], "Ready", self.dry)
            return
        comment(repo, iss["number"], f"factory-blocked: {tries} attempts did not finish this. Last: {why}\n\n"
                f"Reply `answer: <guidance>` to try again. @{' @'.join(self.prod['humans'])}", dry=self.dry)
        edit_labels(repo, iss["number"], add=["needs-human"], dry=self.dry)
        self.board.move(iss["url"], "Needs Human", self.dry)

    def _pr_for_branch(self, repo: str, branch: str) -> int | None:
        prs = gh_json(["pr", "list", "-R", repo, "--head", branch, "--state", "open", "--json", "number"])
        return prs[0]["number"] if prs else None

    # ---------- reviewer
    def reviewer(self) -> bool:
        rule = self.prod["routing"]["reviewer"].get(self.engine)
        if not rule:
            log(f"engine {self.engine} is not allowed to review")
            return False
        for repo in [self.repo]:
            prs = gh_json(["pr", "list", "-R", repo, "--state", "open", "--json",
                           "number,title,body,labels,headRefName,author,isDraft,url"])
            for pr in prs:
                labels = labels_of(pr)
                if pr["isDraft"] or not pr["headRefName"].startswith("f/"):
                    continue
                if labels & {"verdict:approved", "verdict:changes"}:
                    continue
                built = BUILT_BY_RE.search(pr["body"] or "")
                if built and built.group(1) == self.engine:
                    continue
                if label_value(labels, "risk", "medium") not in rule["risks"]:
                    continue
                prv = gh_json(["pr", "view", str(pr["number"]), "-R", repo, "--json", "comments"])
                if review_failures(prv["comments"], self.engine) >= MAX_REVIEW_FAILURES:
                    continue
                if not free_of_claims(self.cfg, self.prod, repo, pr["number"], prv["comments"], "pr", self.dry):
                    continue
                ok, why = self.ledger.can_start(self.engine)
                if not ok:
                    log(f"budget: {why}")
                    return False
                if self.dry:
                    log(f"dry-run: would review {repo} PR #{pr['number']} with {self.engine}")
                    return True
                nonce = try_claim(self.cfg, repo, pr["number"], kind="pr", dry=self.dry)
                if not nonce:
                    continue
                try:
                    self._review(repo, pr, labels)
                finally:
                    release(self.cfg, repo, pr["number"], nonce, "reviewed", kind="pr", dry=self.dry)
                return True
        return False

    def _review(self, repo: str, pr: dict, labels: set[str]) -> None:
        n = pr["number"]
        m = re.search(r"(?:Closes|Fixes|Resolves)\s+#(\d+)", pr["body"] or "", re.I)
        iss = issue_view(repo, int(m.group(1))) if m else {"title": "", "body": "", "url": None}
        try:
            wt = self.worktree(repo, pr["headRefName"], True)
        except BranchBusy as e:
            log(f"{e}; leaving PR #{n} for later")
            return
        # Put the diff INSIDE the worktree (engines may only read their working folder),
        # and hide it from git so it can never be committed.
        diff_path = wt / ".factory-pr.diff"
        diff_path.write_text(sh(["gh", "pr", "diff", str(n), "-R", repo]))
        exclude = Path(sh(["git", "rev-parse", "--git-path", "info/exclude"], cwd=wt).strip())
        if not exclude.is_absolute():
            exclude = wt / exclude
        exclude.parent.mkdir(parents=True, exist_ok=True)
        if ".factory-pr.diff" not in (exclude.read_text() if exclude.exists() else ""):
            with exclude.open("a") as f:
                f.write("\n.factory-pr.diff\n")
        prompt = fill(load_prompt("reviewer"), {
            "REPO": repo, "PR_NUMBER": n, "PR_BODY": pr["body"], "PR_DIFF_PATH": diff_path,
            "ISSUE_TITLE": iss["title"], "ISSUE_BODY": with_answers(iss, self.allowed), "ENGINE": self.engine})
        self.ledger.record(engine=self.engine, event="job", role="reviewer", pr=f"{repo}#{n}")
        out, hit = run_engine(self.cfg, self.engine, prompt, wt, read_only=True, job_name=f"review{n}", role="reviewer")
        if hit:
            self.ledger.record(engine=self.engine, event="limit")
        review = block(out, "REVIEW")
        if not review or "VERDICT:" not in review:
            log("no usable review produced; leaving PR for another reviewer")
            if not hit:  # a usage limit says nothing about this PR
                comment(repo, n, f"factory-review-failed: {self.engine} gave no usable verdict", "pr", self.dry)
            return
        approved = re.search(r"VERDICT:\s*approved", review, re.I) is not None
        body = f"{review}\n\n_Reviewed-by: {self.engine} on {self.cfg.worker_id}_"
        me = self.cfg.worker.get("github_user")
        own = pr["author"]["login"] == me
        # A person or the operator may have merged or closed the PR while the engine was reading it.
        still_open = gh_json(["pr", "view", str(n), "-R", repo, "--json", "state"])["state"] == "OPEN"
        if not self.dry:
            flag = "--comment" if own or not still_open else ("--approve" if approved else "--request-changes")
            sh(["gh", "pr", "review", str(n), "-R", repo, flag, "--body-file", "-"], input_text=body)
        if not still_open:
            log(f"PR #{n} was merged or closed during the review; posted the review, card left alone")
            return
        verdict = "verdict:approved" if approved else "verdict:changes"
        edit_labels(repo, n, add=[verdict], kind="pr", dry=self.dry)
        if iss.get("url"):
            if approved:
                self.board.move(iss["url"], "Merging", self.dry)
            else:
                self._send_back(repo, iss, n)

    def _send_back(self, repo: str, iss: dict, n: int) -> None:
        """Return a card to Ready for rework, or to a human after too many rounds."""
        rounds = attempts(iss.get("comments", []), "factory-rework:", self.allowed) + 1
        comment(repo, iss["number"], f"factory-rework: round {rounds} (PR #{n})", dry=self.dry)
        if rounds >= self.prod["limits"].get("max_rework_cycles", 3):
            edit_labels(repo, iss["number"], add=["needs-human"], dry=self.dry)
            self.board.move(iss["url"], "Needs Human", self.dry)
        else:
            edit_labels(repo, iss["number"], add=["rework"], dry=self.dry)
            self.board.move(iss["url"], "Ready", self.dry)

    # ---------- integrator (rules, not a model)
    def integrator(self) -> bool:
        did = False
        for repo in [self.repo]:
            prs = gh_json(["pr", "list", "-R", repo, "--state", "open", "--label", "verdict:approved",
                           "--json", "number,body,labels,headRefName,mergeStateStatus,statusCheckRollup,createdAt"])
            for pr in sorted(prs, key=lambda p: p["createdAt"]):
                labels = labels_of(pr)
                n = pr["number"]
                m = re.search(r"(?:Closes|Fixes|Resolves)\s+#(\d+)", pr["body"] or "", re.I)
                iss = issue_view(repo, int(m.group(1))) if m else None
                risk = label_value(labels | (labels_of(iss) if iss else set()), "risk", "medium")
                if risk == "high" and "human-approved" not in labels | (labels_of(iss) if iss else set()):
                    continue
                checks = pr.get("statusCheckRollup") or []
                states = {(c.get("conclusion") or c.get("state") or "").upper() for c in checks}
                red = states & {"FAILURE", "ERROR", "TIMED_OUT"}
                if red and iss and not states & {"PENDING", "IN_PROGRESS", "QUEUED", ""}:
                    self._ci_red(repo, pr, iss, checks)
                    did = True
                    continue
                if red or "CANCELLED" in states:
                    continue
                if states & {"PENDING", "IN_PROGRESS", "QUEUED", ""} and checks:
                    continue
                mss = pr.get("mergeStateStatus", "")
                if mss == "BEHIND":
                    log(f"PR #{n} behind; updating branch")
                    if not self.dry:
                        sh(["gh", "pr", "update-branch", str(n), "-R", repo], check=False)
                    did = True
                    continue
                if mss == "DIRTY":
                    did = self._resolve_conflict(repo, pr, iss) or did
                    continue
                if mss in ("CLEAN", "HAS_HOOKS", "UNSTABLE", "UNKNOWN"):
                    log(f"merging PR #{n}")
                    if not self.dry:
                        sh(["gh", "pr", "merge", str(n), "-R", repo, "--squash", "--delete-branch"])
                    if iss:
                        self.board.move(iss["url"], "Done", self.dry)
                    return True  # one merge per pass
        return did

    def _ci_red(self, repo: str, pr: dict, iss: dict, checks: list[dict]) -> None:
        """An approved PR with failing CI goes back to a builder instead of waiting forever."""
        bad = [f"{i}. blocker: CI check `{c.get('name') or c.get('context')}` fails → make it pass "
               f"({c.get('detailsUrl') or c.get('targetUrl') or 'see the PR checks'})"
               for i, c in enumerate((c for c in checks if (c.get("conclusion") or c.get("state") or "").upper()
                                      in {"FAILURE", "ERROR", "TIMED_OUT"}), 1)]
        n = pr["number"]
        comment(repo, n, "VERDICT: changes\nSUMMARY: approved in review, but CI is red.\nFINDINGS:\n"
                + "\n".join(bad), kind="pr", dry=self.dry)
        edit_labels(repo, n, add=["verdict:changes"], remove=["verdict:approved"], kind="pr", dry=self.dry)
        self._send_back(repo, iss, n)

    def _resolve_conflict(self, repo: str, pr: dict, iss: dict | None) -> bool:
        """Rebase a conflicting PR. False if nothing was done and it should wait for a later pass."""
        engine = self.engine or ("local" if "local" in self.cfg.worker.get("engines", {}) else None)
        branch = pr["headRefName"]
        if not engine:
            comment(repo, pr["number"], "Merge conflict; needs a builder to rebase.", kind="pr", dry=self.dry)
            return True
        ok, why = self.ledger.can_start(engine)
        if not ok:
            log(f"PR #{pr['number']} conflicts; not rebasing yet: {why}")
            return False
        if self.dry:
            log(f"dry-run: would rebase {repo} PR #{pr['number']} ({branch}) with {engine}")
            return True
        try:
            wt = self.worktree(repo, branch, True)
        except BranchBusy as e:
            log(f"{e}; trying PR #{pr['number']} again next pass")
            return False
        self.ledger.record(engine=engine, event="job", role="integrator", pr=f"{repo}#{pr['number']}")
        prompt = fill(load_prompt("integrator"), {"BRANCH": branch})
        out, hit = run_engine(self.cfg, engine, prompt, wt, job_name=f"rebase{pr['number']}", role="builder")
        if hit:  # says nothing about the conflict; the ledger now cools the engine down
            self.ledger.record(engine=engine, event="limit")
            return False
        status, summary = result_line(out)
        if status == "ok":
            push(wt, branch, allow_rewrite=True, dry=self.dry)
            edit_labels(repo, pr["number"], remove=["verdict:approved"], kind="pr", dry=self.dry)
            comment(repo, pr["number"], "Rebased onto main to resolve conflicts; needs a fresh review.",
                    kind="pr", dry=self.dry)
            if iss:
                self.board.move(iss["url"], "In Review", self.dry)
        else:
            comment(repo, pr["number"], f"Could not resolve conflicts automatically: {summary}",
                    kind="pr", dry=self.dry)
            if iss:
                edit_labels(repo, iss["number"], add=["rework"], dry=self.dry)
                self.board.move(iss["url"], "Ready", self.dry)
        return True

    # ---------- groomer
    def groomer(self) -> bool:
        ready = len(board_issues_in(self.board, "Ready"))
        if ready >= self.prod["board"].get("ready_wip", 6):
            log("Ready is full")
            return False
        for it in board_issues_in(self.board, "Backlog"):
            c = it["content"]
            repo, num = c["repository"], c["number"]
            iss = issue_view(repo, num)
            labels = labels_of(iss)
            if labels & {"type:epic", "needs-split", "needs-human"}:
                continue
            if not free_of_claims(self.cfg, self.prod, repo, num, iss["comments"], dry=self.dry):
                continue
            if self.dry:
                log(f"dry-run: would groom {repo}#{num} with {self.engine}")
                return True
            nonce = try_claim(self.cfg, repo, num, dry=self.dry)
            if not nonce:
                continue
            try:
                self._groom(repo, iss, labels)
            finally:
                release(self.cfg, repo, num, nonce, "groomed", dry=self.dry)
            return True
        return False

    def _groom(self, repo: str, iss: dict, labels: set[str]) -> None:
        num = iss["number"]
        wt = self.worktree(repo, f"groom-{num}", False)
        prompt = fill(load_prompt("groomer"), {"ISSUE_NUMBER": num, "ISSUE_TITLE": iss["title"],
                                               "ISSUE_BODY": with_answers(iss, self.allowed)})
        self.ledger.record(engine=self.engine, event="job", role="groomer", issue=f"{repo}#{num}")
        out, _ = run_engine(self.cfg, self.engine, prompt, wt, read_only=True, job_name=f"groom{num}", role="groomer")
        raw = block(out, "GROOM JSON")
        try:
            g = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            g = None
        if not g:
            log("groomer produced no JSON")
            return
        if g.get("new_body") and not self.dry:
            sh(["gh", "issue", "edit", str(num), "-R", repo, "--body-file", "-"], input_text=g["new_body"])
        old = [l for l in labels if l.startswith(("risk:", "engine:"))]
        new = [f"risk:{g.get('risk', 'medium')}", f"engine:{g.get('engine', 'any')}"]
        edit_labels(repo, num, add=new, remove=[l for l in old if l not in new], dry=self.dry)
        if not self.dry and g.get("points"):
            it = self.board.find_item(iss["url"])
            if it:
                self.board.set_number(it["id"], "Points", g["points"])
        comment(repo, num, f"factory-groom: {g.get('decision')} — {g.get('reason', '')}", dry=self.dry)
        d = g.get("decision")
        if d == "ready":
            self.board.move(iss["url"], "Ready", self.dry)
        elif d == "split":
            edit_labels(repo, num, add=["needs-split"], dry=self.dry)
        elif d == "blocked":
            refs = " ".join(f"#{b}" for b in g.get("blocked_by", []))
            comment(repo, num, f"blocked-by {refs}", dry=self.dry)
            self.board.move(iss["url"], "Blocked", self.dry)
        else:
            comment(repo, num, f"Question for humans: {g.get('question', '')}", dry=self.dry)
            edit_labels(repo, num, add=["needs-human"], dry=self.dry)
            self.board.move(iss["url"], "Needs Human", self.dry)

    # ---------- one-shot roles
    def run_role(self, role: str, repo: str, issue: int | None, milestones: str) -> dict | None:
        """Run one planning role. The slicer and verifier return what they did (see planning.py)."""
        iss = issue_view(repo, issue) if issue else {"number": 0, "title": role, "body": "", "url": None,
                                                     "comments": []}
        branch = f"f/{iss['number']}-{role}"
        if self.dry:
            log(f"dry-run: would run {role} on {repo}#{iss['number']} with {self.engine} on {branch}")
            return
        wt = self.worktree(repo, branch, False)
        open_issues = ""
        if role in ("slicer", "verifier"):
            lst = gh_json(["issue", "list", "-R", repo, "--state", "open", "-L", "300",
                           "--json", "number,title"])
            open_issues = "\n".join(f"#{i['number']} {i['title']}" for i in lst)
        decision = latest_marked_comment(iss.get("comments", []), "decision:")
        adr_dir = wt / "docs" / "adr"
        # ADR numbers: highest on main + 1, plus ADR PRs still open from other decision issues,
        # so several decisions recorded before the first PR is merged never share a number.
        nums = [int(m.group(1)) for f in (adr_dir.glob("*.md") if adr_dir.exists() else [])
                if (m := re.match(r"(\d+)-", f.name))]
        pending = 0
        if role == "architect":
            try:
                lst = gh_json(["pr", "list", "-R", repo, "--state", "open", "-L", "100",
                               "--json", "headRefName"])
                pending = sum(1 for p in lst if re.match(r"f/\d+-architect$", p["headRefName"])
                              and p["headRefName"] != branch)
            except Exception as e:  # numbering is best effort; humans can renumber in review
                log(f"could not count open ADR PRs: {e}")
        adr_num = f"{(max(nums) if nums else 0) + 1 + pending:04d}"
        merged = ""
        if role == "scribe":
            lst = gh_json(["pr", "list", "-R", repo, "--state", "merged", "-L", "30",
                           "--json", "number,title,body"])
            merged = "\n\n".join(f"#{p['number']} {p['title']}\n{(p['body'] or '')[:800]}" for p in lst)
        prompt = fill(load_prompt(role), {
            "REPO": repo, "ISSUE_NUMBER": iss["number"], "ISSUE_TITLE": iss["title"],
            "ISSUE_BODY": iss["body"], "MILESTONES": milestones, "MILESTONE": milestones,
            "OPEN_ISSUES": open_issues, "HUMAN_DECISION": decision, "ADR_NUMBER": adr_num,
            "MERGED_PRS": merged, "ENGINE": self.engine, "WORKER_ID": self.cfg.worker_id})
        ok, why = self.ledger.can_start(self.engine)
        if not ok:
            raise SystemExit(f"budget: {why}")
        self.ledger.record(engine=self.engine, event="job", role=role, issue=f"{repo}#{iss['number']}")
        out, hit = run_engine(self.cfg, self.engine, prompt, wt,
                              read_only=role in ("slicer", "verifier"), job_name=role, role=role)
        if hit:
            self.ledger.record(engine=self.engine, event="limit")
        status, summary = result_line(out)
        log(f"{role}: {status} {summary}")
        if role in ("slicer", "verifier"):
            if role == "verifier" and issue:
                comment(repo, issue, f"### Verifier report\n\n{block(out, 'VERIFY') or summary}", dry=self.dry)
            raw = block(out, "ISSUES JSON")
            created = create_issues(self, repo, json.loads(raw), epic=issue) if raw else []
            return {"status": status, "summary": summary, "created": created, "hit_limit": hit}
        if role == "architect" and not decision:
            for m in re.finditer(r"===\s*DECISION:\s*(.+?)\s*===\s*\n(.*?)(?====\s*(?:DECISION:|END)|\Z)",
                                 out, re.S):
                title, body = m.group(1).strip(), m.group(2).strip()
                body += f"\n\n---\nReply with `decision: <option>` and notes. Epic: #{issue}"
                if self.dry:
                    log(f"would create decision issue: {title}")
                    continue
                url = sh(["gh", "issue", "create", "-R", repo, "--title", f"Decision: {title}",
                          "--label", "type:decision", "--label", "needs-human", "--body-file", "-"],
                         input_text=body).strip()
                self.board.move(url, "Needs Human")
            return
        commit_all(wt, f"#{iss['number']}: {role} ({self.engine})")
        if has_new_commits(self.cfg, wt):
            push(wt, branch, dry=self.dry)
            body = (f"{role.title()} output for #{iss['number']}.\n\n{summary}\n\n"
                    f"Refs #{iss['number']}\n\nBuilt-by: {self.engine}\n")
            if not self.dry:
                sh(["gh", "pr", "create", "-R", repo, "--head", branch,
                    "--base", self.prod.get("base_branch", "main"),
                    "--title", f"{role.title()}: {iss['title']}", "--body-file", "-",
                    "--label", "type:docs"], input_text=body, check=False)
            if iss.get("url") and role in ("intake", "planner"):
                edit_labels(repo, iss["number"], add=["needs-human"], dry=self.dry)
                self.board.move(iss["url"], "Needs Human", self.dry)


def blockers_first(specs: list[dict]) -> list[dict]:
    """Order new cards so each one comes after the cards it is blocked by.

    create_issues() can only link to cards that already have a number, so a card listed before
    its blocker would lose that link. The given order is kept wherever possible; cards in a
    dependency loop keep their order at the end, with a warning.
    """
    keys = {s.get("key") for s in specs if s.get("key")}
    waiting, ordered, done = list(specs), [], set()
    while waiting:
        ready = next((s for s in waiting
                      if all(k in done or k not in keys for k in s.get("blocked_by") or [])), None)
        if ready is None:
            log(f"dependency loop between new cards {[s.get('key') for s in waiting]}; check their blocked-by links")
            return ordered + waiting
        waiting.remove(ready)
        ordered.append(ready)
        done.add(ready.get("key"))
    return ordered


def create_issues(w: Worker, repo: str, specs: list[dict], epic: int | None) -> list[int]:
    key_to_num: dict[str, int] = {}
    existing_ms = {m["title"] for m in gh_json(["api", f"repos/{repo}/milestones?state=all&per_page=100"]) or []}
    total = 0
    for s in blockers_first(specs):
        ms = s.get("milestone")
        if ms and ms not in existing_ms and not w.dry:
            sh(["gh", "api", f"repos/{repo}/milestones", "-f", f"title={ms}"], check=False)
            existing_ms.add(ms)
        blocked = [f"#{key_to_num[k]}" for k in s.get("blocked_by") or [] if k in key_to_num]
        unknown = [k for k in s.get("blocked_by") or [] if k not in key_to_num]
        if unknown and not w.dry:
            log(f"{s.get('key') or s.get('title')}: no card for blocked_by {unknown}; link left out")
        body = "\n".join([
            f"**Goal:** {s.get('goal', '')}", "",
            "### Acceptance criteria", *[f"- [ ] {a}" for a in s.get("acceptance", [])], "",
            "### Files likely to change", *[f"- `{f}`" for f in s.get("files", [])], "",
            f"Points: {s.get('points', 3)} · Risk: {s.get('risk', 'medium')} · Engine: {s.get('engine', 'any')}",
            f"Key: {s.get('key', '')}" + (f" · Epic: #{epic}" if epic else ""),
            *([f"blocked-by {' '.join(blocked)}"] if blocked else []),
        ])
        labels = [f"type:{s.get('type', 'task')}", f"risk:{s.get('risk', 'medium')}",
                  f"engine:{s.get('engine', 'any')}"]
        if s.get("area"):
            labels.append(f"area:{s['area']}")
        if s.get("tests") == "none":  # behaviour-neutral: test-integrity skips "adds tests"
            labels.append("no-new-tests")
        if w.dry:
            log(f"would create: {s.get('title')} {labels}")
            continue
        cmd = ["gh", "issue", "create", "-R", repo, "--title", s["title"], "--body-file", "-"]
        for l in labels:
            if l.startswith("area:"):  # area labels are created on demand
                sh(["gh", "label", "create", l, "-R", repo, "--force"], check=False)
            cmd += ["--label", l]
        if ms:
            cmd += ["--milestone", ms]
        url = sh(cmd, input_text=body).strip()
        num = int(url.rstrip("/").split("/")[-1])
        key_to_num[s.get("key", url)] = num
        item_id = w.board.add(url)
        w.board._set_select(item_id, w.board.field_name, "Blocked" if blocked else "Backlog")
        w.board.set_number(item_id, "Points", s.get("points", 3))
        total += int(s.get("points", 3))
    if epic:
        comment(repo, epic, f"factory-slice: created {len(key_to_num)} issues, {total} points.", dry=w.dry)
    return list(key_to_num.values())


# ----------------------------------------------------------------- janitor (Actions)
def janitor(cfg: Config) -> None:
    for prod in cfg.products():
        log(f"[{prod['name']}] janitor")
        try:
            janitor_product(cfg, prod)
        except Exception as e:  # one broken product must not stop the others
            log(f"[{prod['name']}] janitor error: {e}")


def janitor_product(cfg: Config, prod: dict) -> None:
    board = Board(cfg, prod)
    timeout = dt.timedelta(minutes=prod["claims"]["timeout_minutes"])
    humans = " ".join(f"@{h}" for h in prod.get("humans", []))
    for it in board.items():
        c = it.get("content") or {}
        if c.get("type") != "Issue" or c.get("repository") != prod["repo"]:
            continue
        repo, num, stage = c["repository"], c["number"], board.stage_of(it)
        if stage == "In Progress":
            iss = issue_view(repo, num)
            cur = current_claim(iss["comments"])
            last = parse_iso(cur[2]) if cur and cur[2] else None
            if cur and last and now() - last > timeout:
                comment(repo, num, f"factory-release: janitor {iso(now())} - stale claim released")
                for a in iss.get("assignees", []):
                    sh(["gh", "issue", "edit", str(num), "-R", repo, "--remove-assignee", a["login"]], check=False)
                board.move(iss["url"], "Ready")
        elif stage == "Blocked":
            iss = issue_view(repo, num)
            refs = re.findall(r"blocked-by\s+((?:#\d+\s*)+)", iss["body"] + "\n" +
                              "\n".join(cm["body"] for cm in iss["comments"]))
            nums = {int(n) for r in refs for n in re.findall(r"#(\d+)", r)}
            if nums and all(issue_view(repo, n)["state"] == "CLOSED" for n in nums):
                comment(repo, num, "Unblocked: all blockers closed.")
                board.move(iss["url"], "Ready")
        elif stage in ("Needs Human",):
            iss = issue_view(repo, num)
            if resume_answered(prod, board, iss):
                continue
            last = max([parse_iso(cm["createdAt"]) for cm in iss["comments"]] or [now()])
            if now() - last > dt.timedelta(hours=24):
                comment(repo, num, f"Reminder {humans}: this card is waiting for a human decision.")


def resume_answered(prod: dict, board: Board, iss: dict) -> bool:
    """Put a Needs Human card back to work once a human replied `answer: ...` to its question."""
    if labels_of(iss) & {"type:decision", "type:epic"}:  # these need `run --role architect|planner`
        return False
    asked = [i for i, c in enumerate(iss["comments"]) if QUESTION_RE.match(c["body"])]
    if not asked or not answers(iss["comments"][asked[-1] + 1:], set(prod.get("allowed_authors", []))):
        return False
    # The groomer asks before a card is ready to build, so its cards are groomed again.
    groomed = iss["comments"][asked[-1]]["body"].startswith("Question for humans:")
    edit_labels(prod["repo"], iss["number"], remove=["needs-human"],
                add=["rework"] if iss["comments"][asked[-1]]["body"].startswith("factory-rework:") else [])
    comment(prod["repo"], iss["number"], "Answer received; back to work.")
    board.move(iss["url"], "Backlog" if groomed else "Ready")
    return True


def status(cfg: Config, product: str | None) -> None:
    for prod in cfg.products(product):
        board = Board(cfg, prod)
        counts: dict[str, int] = {}
        for it in board.items():
            s = board.stage_of(it) or "(none)"
            counts[s] = counts.get(s, 0) + 1
        print(f"== {prod['name']}  ({prod['repo']}, board #{prod['project_number']})")
        for col in prod["board"]["columns"]:
            print(f"   {col:12} {counts.get(col, 0)}")
    led = Ledger(cfg)
    for eng in cfg.worker.get("engines", {}):
        ok, why = led.can_start(eng)
        print(f"engine {eng:7} {'ready' if ok else why}")
    print(f"machine        {low_resources(cfg) or 'ok'}")


# ----------------------------------------------------------------- main
def main() -> None:
    p = argparse.ArgumentParser(description="software factory worker")
    p.add_argument("--worker-config", default=None)
    sub = p.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("work")
    w.add_argument("--role", required=True, choices=["builder", "reviewer", "integrator", "groomer"])
    w.add_argument("--engine", default=None)
    g = w.add_mutually_exclusive_group()
    g.add_argument("--loop", action="store_true")
    g.add_argument("--once", action="store_true")
    w.add_argument("--dry-run", action="store_true")
    w.add_argument("--idle-exit", action="store_true", help="with --once: exit 3 if there was nothing to do")
    w.add_argument("--product", default=None, help="serve only this product (default: all)")
    r = sub.add_parser("run")
    r.add_argument("--role", required=True,
                   choices=["intake", "architect", "planner", "slicer", "verifier", "scribe"])
    r.add_argument("--engine", required=True)
    r.add_argument("--product", default=None, help="required when factory.yml lists several products")
    r.add_argument("--issue", type=int, default=None)
    r.add_argument("--milestones", default="")
    r.add_argument("--dry-run", action="store_true")
    sub.add_parser("janitor")
    c = sub.add_parser("cleanup", help="remove leftover job worktrees and old saved refs on this machine")
    c.add_argument("--dry-run", action="store_true")
    s = sub.add_parser("status")
    s.add_argument("--product", default=None)
    m = sub.add_parser("move", help="human helper: move a card, drop a label, add a comment")
    m.add_argument("--product", default=None)
    m.add_argument("--issue", type=int, required=True)
    m.add_argument("--stage", default=None, help="board column, e.g. Blocked")
    m.add_argument("--remove-label", action="append", default=[])
    m.add_argument("--comment", default=None)
    e = sub.add_parser("eval-reviewer", help="replay known-bug PRs through the reviewer (see eval_reviewer.py)")
    e.add_argument("--product", default=None)
    e.add_argument("--build-set", action="store_true", help="write evals/reviewer/<product>.jsonl from merged PRs")
    e.add_argument("--engine", default=None)
    e.add_argument("--limit", type=int, default=None)
    e.add_argument("--fresh", action="store_true", help="ignore cached reviews")
    e.add_argument("--no-judge", action="store_true", help="score by file/line only, no claude judge call")
    a = p.parse_args()

    def on_signal(signum, _frame):
        raise Terminated(f"stopped by signal {signum}")
    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGHUP, on_signal)

    cfg = Config(a.worker_config)
    if a.cmd == "janitor":
        return janitor(cfg)
    if a.cmd == "cleanup":
        prune_local_state(cfg, dry=a.dry_run) or log("nothing to clean up")
        return
    if a.cmd == "status":
        return status(cfg, a.product)
    if a.cmd == "eval-reviewer":
        import eval_reviewer  # lives next to this file
        return eval_reviewer.main(cfg, a)
    if a.cmd == "move":
        prods = cfg.products(a.product)
        if len(prods) > 1:
            raise SystemExit("several products in factory.yml: pass --product NAME")
        prod = prods[0]
        url = f"https://github.com/{prod['repo']}/issues/{a.issue}"
        if a.comment:
            comment(prod["repo"], a.issue, a.comment)
        if a.remove_label:
            edit_labels(prod["repo"], a.issue, remove=a.remove_label)
        if a.stage:
            Board(cfg, prod).move(url, a.stage)
        return
    if a.cmd == "run":
        prods = cfg.products(a.product)
        if len(prods) > 1:
            raise SystemExit("several products in factory.yml: pass --product NAME")
        why = None if a.dry_run else low_resources(cfg)
        if why:
            raise SystemExit(f"not starting a {a.role} job: {why}")
        wk = Worker(cfg, a.engine, a.dry_run, prods[0]["name"])
        with wk.job_scope():
            return wk.run_role(a.role, wk.repo, a.issue, a.milestones)

    if a.role != "integrator" and not a.engine:
        raise SystemExit("--engine is required for this role")
    if a.engine:
        cfg.engine(a.engine)  # validate
    if not a.dry_run:
        prune_if_due(cfg)  # leftover worktrees and old saved refs, at most every cleanup_hours
    wk = Worker(cfg, a.engine, a.dry_run, a.product)
    sh(["git", "pull", "--ff-only"], cwd=FACTORY_ROOT, check=False)  # pick up prompt changes
    if not a.dry_run:
        clean_logs(cfg)
    while True:
        try:
            did = wk.run(a.role)
        except Terminated:
            raise SystemExit(143)
        except Exception as e:  # keep the loop alive
            log(f"error: {e}")
            did = False
        if not a.loop:
            if a.idle_exit and not did:
                raise SystemExit(3)
            break
        if not did:
            time.sleep(int(cfg.worker.get("poll_seconds", 300)))


if __name__ == "__main__":
    main()
