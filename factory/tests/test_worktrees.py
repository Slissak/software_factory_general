"""Tests for per-job worktrees, branch locks, push checks and engine process groups.

Run: python3 -m unittest discover -s factory/tests
Needs git and PyYAML; no network, no gh (the shared clone is made from a local repo).
"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("factory", HERE.parent / "bin" / "factory.py")
factory = importlib.util.module_from_spec(spec)
sys.modules["factory"] = factory  # dataclasses look the module up here
spec.loader.exec_module(factory)

REPO = "acme/app"


def git(cwd, *args) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class Cfg:
    def __init__(self, work_dir: Path):
        self.work_dir = work_dir
        self.shared = {"base_branch": "main"}
        for sub in ("logs", "repos", "work"):
            (work_dir / sub).mkdir(parents=True, exist_ok=True)


class WorktreeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        for k, v in {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                     "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": str(root / "gitconfig")}.items():
            os.environ[k] = v
        (root / "gitconfig").write_text("[init]\n\tdefaultBranch = main\n")
        self.origin = root / "origin.git"
        git(root, "init", "-q", "--bare", str(self.origin))
        seed = root / "seed"
        git(root, "clone", "-q", str(self.origin), str(seed))
        (seed / "README").write_text("hi\n")
        git(seed, "add", "-A"); git(seed, "commit", "-qm", "init"); git(seed, "push", "-q", "origin", "main")
        git(seed, "checkout", "-qb", "f/1-x"); (seed / "a").write_text("1\n")
        git(seed, "add", "-A"); git(seed, "commit", "-qm", "a"); git(seed, "push", "-q", "origin", "f/1-x")
        self.seed = seed
        self.cfg = Cfg(root / "factory")
        self.base = self.cfg.work_dir / "repos" / REPO.replace("/", "__")
        git(root, "clone", "-q", str(self.origin), str(self.base))

    def tearDown(self):
        self.tmp.cleanup()

    def commit(self, wt, name="b"):
        (wt / name).write_text("x\n")
        git(wt, "add", "-A"); git(wt, "commit", "-qm", name)

    # ---- one folder per job, branch lock for the whole job
    def test_second_job_on_same_branch_is_refused_not_destructive(self):
        with factory.job_worktree(self.cfg, REPO, "f/1-x", True) as wt:
            (wt / "work-in-progress").write_text("keep me\n")
            with self.assertRaises(factory.BranchBusy):
                with factory.job_worktree(self.cfg, REPO, "f/1-x", True):
                    pass
            self.assertTrue((wt / "work-in-progress").exists())

    def test_jobs_get_distinct_folders_and_folders_are_removed(self):
        with factory.job_worktree(self.cfg, REPO, "f/1-x", True) as wt1:
            pass
        with factory.job_worktree(self.cfg, REPO, "f/1-x", True) as wt2:
            self.assertNotEqual(wt1, wt2)
        self.assertFalse(wt1.exists())
        self.assertFalse(wt2.exists())

    def test_other_branches_run_side_by_side(self):
        with factory.job_worktree(self.cfg, REPO, "f/1-x", True) as a:
            with factory.job_worktree(self.cfg, REPO, "f/2-y", False) as b:
                self.assertEqual(git(a, "symbolic-ref", "--short", "HEAD"), "f/1-x")
                self.assertEqual(git(b, "symbolic-ref", "--short", "HEAD"), "f/2-y")

    def test_unpushed_work_is_kept_under_a_private_ref(self):
        with factory.job_worktree(self.cfg, REPO, "f/1-x", True) as wt:
            self.commit(wt)
            (wt / "dirty").write_text("not committed\n")
        refs = git(self.base, "for-each-ref", "--format=%(refname)", "refs/factory/saved/")
        self.assertIn("refs/factory/saved/f/1-x/", refs)
        files = git(self.base, "ls-tree", "--name-only", refs.splitlines()[0])
        self.assertIn("b", files.split())
        self.assertIn("dirty", files.split())

    def test_nothing_saved_when_nothing_changed(self):
        with factory.job_worktree(self.cfg, REPO, "f/1-x", True):
            pass
        self.assertEqual(git(self.base, "for-each-ref", "refs/factory/saved/"), "")

    def test_stale_worktree_of_a_dead_job_is_saved_and_cleared(self):
        stale = self.cfg.work_dir / "work" / "acme__app__f_1-x"  # the old folder naming
        git(self.base, "worktree", "add", "-q", "-B", "f/1-x", str(stale), "origin/f/1-x")
        self.commit(stale, "stale-work")
        with factory.job_worktree(self.cfg, REPO, "f/1-x", True) as wt:
            self.assertNotEqual(wt, stale.resolve())
        self.assertFalse(stale.exists())
        self.assertIn("refs/factory/saved/f/1-x/",
                      git(self.base, "for-each-ref", "--format=%(refname)", "refs/factory/saved/"))

    # ---- push checks
    def test_push_happy_path(self):
        with factory.job_worktree(self.cfg, REPO, "f/1-x", True) as wt:
            self.commit(wt)
            factory.push(wt, "f/1-x")
        self.assertEqual(git(self.origin, "log", "-1", "--format=%s", "f/1-x"), "b")

    def test_push_new_branch(self):
        with factory.job_worktree(self.cfg, REPO, "f/3-new", False) as wt:
            self.commit(wt)
            factory.push(wt, "f/3-new")
        self.assertEqual(git(self.origin, "log", "-1", "--format=%s", "f/3-new"), "b")

    def test_push_refused_when_head_switched_branch(self):
        with factory.job_worktree(self.cfg, REPO, "f/1-x", True) as wt:
            git(wt, "checkout", "-qb", "something-else")
            self.commit(wt)
            with self.assertRaisesRegex(RuntimeError, "worktree is on 'something-else'"):
                factory.push(wt, "f/1-x")

    def test_push_refused_when_start_commit_lost(self):
        with factory.job_worktree(self.cfg, REPO, "f/1-x", True) as wt:
            git(wt, "reset", "-q", "--hard", "origin/main")
            self.commit(wt)
            with self.assertRaisesRegex(RuntimeError, "no longer contains"):
                factory.push(wt, "f/1-x")
            factory.push(wt, "f/1-x", allow_rewrite=True)  # a rebase may rewrite

    def test_push_refused_when_remote_moved_meanwhile(self):
        with factory.job_worktree(self.cfg, REPO, "f/1-x", True) as wt:
            self.commit(wt)
            self.commit(self.seed, "from-another-machine")
            git(self.seed, "push", "-q", "origin", "f/1-x")
            with self.assertRaises(RuntimeError):
                factory.push(wt, "f/1-x", allow_rewrite=True)
        self.assertEqual(git(self.origin, "log", "-1", "--format=%s", "f/1-x"), "from-another-machine")

    def test_sigterm_mid_job_stops_engine_and_cleans_up(self):
        pidfile = Path(self.tmp.name) / "engine.pid"
        script = f"""
import importlib.util, signal, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("factory", {str(HERE.parent / "bin" / "factory.py")!r})
f = importlib.util.module_from_spec(spec); sys.modules["factory"] = f; spec.loader.exec_module(f)
def on_signal(n, _): raise f.Terminated(n)
signal.signal(signal.SIGTERM, on_signal)
class Cfg: work_dir = Path({str(self.cfg.work_dir)!r}); shared = {{"base_branch": "main"}}
try:
    with f.job_worktree(Cfg, {REPO!r}, "f/1-x", True) as wt:
        print(wt, flush=True)
        f.run_process_group(["sh", "-c", "echo $$ > {pidfile}; sleep 60"], wt, None, 300)
except f.Terminated:
    sys.exit(143)
"""
        proc = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, text=True)
        wt = Path(proc.stdout.readline().strip())
        for _ in range(100):
            if pidfile.exists() and pidfile.read_text().strip():
                break
            time.sleep(0.05)
        engine = int(pidfile.read_text())
        proc.terminate()
        self.assertEqual(proc.wait(timeout=30), 143)
        state = subprocess.run(["ps", "-o", "stat=", "-p", str(engine)], capture_output=True, text=True).stdout.strip()
        self.assertTrue(state == "" or state.startswith("Z"), f"engine still running: {state}")
        self.assertFalse(wt.exists())
        with factory.job_worktree(self.cfg, REPO, "f/1-x", True):
            pass  # lock was released

    def test_push_refused_outside_a_job(self):
        with self.assertRaises(RuntimeError):
            factory.push(self.base, "f/1-x")


class ProcessGroupTests(unittest.TestCase):
    def test_timeout_kills_the_whole_group(self):
        with tempfile.TemporaryDirectory() as d:
            pidfile = Path(d) / "child.pid"
            t = time.monotonic()
            out, code, timed_out = factory.run_process_group(
                ["sh", "-c", f"sleep 60 & echo $! > {pidfile}; echo started; wait"], Path(d), dict(os.environ), 1)
            self.assertTrue(timed_out)
            self.assertEqual(code, 124)
            self.assertIn("started", out)
            self.assertLess(time.monotonic() - t, 20)
            child = int(pidfile.read_text())
            time.sleep(0.2)
            # gone, or a zombie waiting for init to reap it: either way no longer running
            state = subprocess.run(["ps", "-o", "stat=", "-p", str(child)],
                                   capture_output=True, text=True).stdout.strip()
            self.assertTrue(state == "" or state.startswith("Z"), f"child still running: {state}")

    def test_engine_inherits_the_branch_lock(self):
        with tempfile.TemporaryDirectory() as d:
            r, w = os.pipe()
            try:
                factory._JOBS[Path(d).resolve()] = factory.Job("r", "b", Path(d), Path(d), "", "", r)
                out, code, _ = factory.run_process_group(
                    [sys.executable, "-c", f"import os; os.fstat({r}); print('held')"], Path(d), dict(os.environ), 30)
                self.assertEqual(code, 0, out)
                self.assertIn("held", out)
            finally:
                factory._JOBS.pop(Path(d).resolve(), None)
                os.close(r); os.close(w)


if __name__ == "__main__":
    unittest.main()
