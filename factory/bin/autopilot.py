#!/usr/bin/env python3
"""Keep the factory moving with nobody at the keyboard. Runs next to local-worker.sh.

  autopilot.py                 # run forever (this is what the service runs)
  autopilot.py --plist         # print a macOS LaunchAgent for this machine
  autopilot.py --triage        # one pass: flag PRs that only a human can move

local-worker.sh covers the local model. This covers everything else, in parallel lanes:
  flow      integrator; triage and the janitor every 30 min (GitHub's cron often runs it hours late)
  <engine>  one lane per subscription engine in worker.yml: reviews first, then builds,
            within that engine's `pace` budget. When idle, claude plans ahead (planning.py)
Each job is a separate process, so a `git pull` reaches the next job without a restart.
Pause: touch ~/.factory/PAUSE (running jobs finish). Log: ~/.factory/logs/autopilot.log.
"""
from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from xml.sax.saxutils import escape

import factory

BIN = Path(__file__).resolve().parent
JANITOR_EVERY_S = 1800
FLOW_POLL_S = 120
GRAPHQL_FLOOR = 600  # leave this much of the hourly GitHub budget for running jobs
GREEN = {"SUCCESS", "NEUTRAL", "SKIPPED"}


# ----------------------------------------------------------------- triage
def human_reason(pr: dict, rules: dict, engines: set[str]) -> str | None:
    """Why no agent can move this PR, or None if one still can."""
    labels = factory.labels_of(pr)
    if "needs-human" in labels or "verdict:changes" in labels or pr["isDraft"]:
        return None
    risk = factory.label_value(labels, "risk", "medium")
    if "verdict:approved" in labels:
        if risk == "high" and "human-approved" not in labels:
            return "it is approved but high risk. Read it, then add the label `human-approved` to merge it."
        states = {(c.get("conclusion") or c.get("state") or "").upper()
                  for c in pr.get("statusCheckRollup") or []}
        if "CANCELLED" in states:
            return "a CI check was cancelled. Re-run it and the merge continues."
        if pr.get("mergeStateStatus") == "BLOCKED" and states <= GREEN:
            return "CI is green but a branch rule on GitHub blocks the merge."
        return None
    m = factory.BUILT_BY_RE.search(pr["body"] or "")
    built = m.group(1) if m else None
    if any(e != built and risk in (rules.get(e) or {}).get("risks", [])
           and factory.review_failures(pr["comments"], e) < factory.MAX_REVIEW_FAILURES for e in engines):
        return None
    extra = " and `human-approved`" if risk == "high" else ""
    return (f"no engine on this machine may review it ({risk} risk, built by {built or 'unknown'}). "
            f"Review it, then add the label `verdict:approved`{extra} to merge it.")


def triage(cfg: factory.Config) -> None:
    engines = set(cfg.worker.get("engines") or {})
    for prod in cfg.products():
        prs = factory.gh_json(["pr", "list", "-R", prod["repo"], "--state", "open", "-L", "50", "--json",
                               "number,body,labels,isDraft,headRefName,mergeStateStatus,statusCheckRollup,comments"])
        for pr in prs:
            if not pr["headRefName"].startswith("f/"):
                continue
            why = human_reason(pr, prod["routing"]["reviewer"], engines)
            if why:
                humans = " ".join(f"@{h}" for h in prod.get("humans", []))
                factory.comment(prod["repo"], pr["number"], f"Needs a human {humans}: {why}", kind="pr")
                factory.edit_labels(prod["repo"], pr["number"], add=["needs-human"], kind="pr")


# ----------------------------------------------------------------- lanes
class Autopilot:
    def __init__(self, cfg: factory.Config):
        self.cfg = cfg
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.children: set[subprocess.Popen] = set()
        self.pause = cfg.work_dir / "PAUSE"
        self.poll = int(cfg.worker.get("poll_seconds", 300))

    def run(self, script: str, *args: str, max_minutes: int = 20) -> bool:
        """Run one job in its own process. True if it did work."""
        with self.lock:
            if self.stop.is_set():
                return False
            p = subprocess.Popen([sys.executable, str(BIN / script), *args])
            self.children.add(p)
        try:
            return p.wait(max_minutes * 60) == 0
        except subprocess.TimeoutExpired:
            factory.log(f"autopilot: {' '.join(args)} ran over {max_minutes} min; stopping it")
            p.terminate()  # factory.py stops its engine and releases the claim
            try:
                p.wait(60)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
            return False
        finally:
            with self.lock:
                self.children.discard(p)

    def ready(self) -> bool:
        """False while paused, offline, or low on GitHub API budget."""
        if self.pause.exists():
            return False
        try:
            left = factory.sh(["gh", "api", "graphql", "-f", "query={rateLimit{remaining}}",
                               "--jq", ".data.rateLimit.remaining"], timeout=60)
            return int(left) >= GRAPHQL_FLOOR
        except Exception as e:
            factory.log(f"autopilot: GitHub not reachable: {str(e)[:200]}")
            return False

    def work(self, role: str, *args: str, max_minutes: int = 20) -> bool:
        return self.run("factory.py", "work", "--role", role, "--once", "--idle-exit", *args,
                        max_minutes=max_minutes)

    def flow_pass(self, state: dict) -> bool:
        # Conflicts go to a subscription engine: local-worker.sh keeps the one local model busy.
        engine = next((e for e in self.cfg.worker.get("engines") or {} if e != "local"), None)
        did = self.work("integrator", *(["--engine", engine] if engine else []),
                        max_minutes=self.job_minutes(engine or "local"))
        if time.monotonic() >= state.get("janitor_at", 0):
            self.run("autopilot.py", "--triage")  # both are costly in GitHub API budget
            self.run("factory.py", "janitor")
            state["janitor_at"] = time.monotonic() + JANITOR_EVERY_S
        return did

    def job_minutes(self, engine: str) -> int:
        ec = (self.cfg.worker.get("engines") or {}).get(engine) or {}
        return int(ec.get("timeout_minutes", 90)) + 15

    def engine_pass(self, engine: str) -> bool:
        mins = self.job_minutes(engine)
        return (self.work("reviewer", "--engine", engine, max_minutes=mins)
                or self.work("builder", "--engine", engine, max_minutes=mins)
                or (engine == "claude" and self.run("planning.py", "--engine", engine, max_minutes=mins)))

    def lane(self, name: str, one_pass, poll: int) -> None:
        while not self.stop.is_set():
            did = False
            try:
                did = self.ready() and one_pass()
            except Exception as e:  # a lane never dies
                factory.log(f"autopilot: {name}: {e}")
            self.stop.wait(5 if did else poll)

    def main(self) -> None:
        state: dict = {}
        lanes = [("flow", lambda: self.flow_pass(state), FLOW_POLL_S)]
        for e in self.cfg.worker.get("engines") or {}:
            if e != "local":  # local-worker.sh owns the local model
                lanes.append((e, lambda e=e: self.engine_pass(e), self.poll))
        factory.log(f"autopilot: lanes {', '.join(n for n, _, _ in lanes)}")
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            signal.signal(sig, lambda *_: self.stop.set())
        threads = [threading.Thread(target=self.lane, args=l) for l in lanes]
        for t in threads:
            t.start()
        while not self.stop.wait(1):
            pass
        with self.lock:
            for p in self.children:
                p.terminate()
        for t in threads:
            t.join()


def plist(cfg: factory.Config) -> str:
    log = cfg.work_dir / "logs" / "autopilot.log"
    args = ["/usr/bin/caffeinate", "-s", "-i", sys.executable, str(BIN / "autopilot.py")]
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.factory.autopilot</string>
  <key>ProgramArguments</key><array>{''.join(f'<string>{escape(a)}</string>' for a in args)}</array>
  <key>EnvironmentVariables</key><dict><key>PATH</key><string>{escape(os.environ['PATH'])}</string></dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>60</integer>
  <key>ExitTimeOut</key><integer>90</integer>
  <key>StandardOutPath</key><string>{escape(str(log))}</string>
  <key>StandardErrorPath</key><string>{escape(str(log))}</string>
</dict></plist>"""


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="keep the factory moving unattended")
    ap.add_argument("--plist", action="store_true")
    ap.add_argument("--triage", action="store_true")
    a = ap.parse_args()
    config = factory.Config(None)
    if a.plist:
        print(plist(config))
    elif a.triage:
        triage(config)
    else:
        Autopilot(config).main()
