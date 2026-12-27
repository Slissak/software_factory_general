"""Tests for prune_local_state / prune_if_due: leftover job worktrees and old saved refs.

Run: python3 -m unittest discover -s factory/tests   (needs git; no network, no gh)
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
spec = importlib.util.spec_from_file_location("factory_cleanup", HERE.parent / "bin" / "factory.py")
factory = importlib.util.module_from_spec(spec)
sys.modules["factory_cleanup"] = factory
spec.loader.exec_module(factory)

REPO = "acme/app"
OLD = time.time() - 48 * 3600


def git(cwd, *args) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class Cfg:
    def __init__(self, work_dir: Path):
        self.work_dir = work_dir
        self.shared = {"base_branch": "main"}
        self.worker: dict = {}
        for sub in ("logs", "repos", "work"):
            (work_dir / sub).mkdir(parents=True, exist_ok=True)


class CleanupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        for k, v in {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                     "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": str(root / "gitconfig")}.items():
            os.environ[k] = v
        (root / "gitconfig").write_text("[init]\n\tdefaultBranch = main\n")
        origin = root / "origin.git"
        git(root, "init", "-q", "--bare", str(origin))
        seed = root / "seed"
        git(root, "clone", "-q", str(origin), str(seed))
        (seed / "README").write_text("hi\n")
        git(seed, "add", "-A"); git(seed, "commit", "-qm", "init"); git(seed, "push", "-q", "origin", "main")
        self.cfg = Cfg(root / "factory")
        self.base = self.cfg.work_dir / "repos" / REPO.replace("/", "__")
        git(root, "clone", "-q", str(origin), str(self.base))

    def tearDown(self):
        self.tmp.cleanup()

    def leftover(self, branch="f/1-x", age=OLD, commit=True) -> Path:
        """A worktree as a job killed with SIGKILL leaves it: registered, maybe with unpushed work."""
        wt = self.cfg.work_dir / "work" / f"acme__app__{branch.replace('/', '_')}__dead01"
        git(self.base, "worktree", "add", "-q", "-B", branch, str(wt), "origin/main")
        if commit:
            (wt / "work").write_text("unpushed\n")
            git(wt, "add", "-A"); git(wt, "commit", "-qm", "wip")
        os.utime(wt, (age, age))
        return wt

    def saved_refs(self) -> list[str]:
        return git(self.base, "for-each-ref", "--format=%(refname)", "refs/factory/saved/").split()

    def test_old_leftover_worktree_is_saved_and_removed(self):
        wt = self.leftover()
        done = factory.prune_local_state(self.cfg)
        self.assertFalse(wt.exists())
        self.assertTrue(any("leftover worktree" in d for d in done))
        self.assertEqual(len(self.saved_refs()), 1)  # its unpushed commit was kept
        self.assertNotIn(str(wt), git(self.base, "worktree", "list"))

    def test_worktree_whose_branch_lock_is_held_is_left_alone(self):
        wt = self.leftover()
        locks = self.cfg.work_dir / "locks"
        locks.mkdir(exist_ok=True)
        fd = os.open(locks / "acme__app__f_1-x.lock", os.O_RDWR | os.O_CREAT)
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_EX)  # e.g. an engine that outlived its worker
        try:
            factory.prune_local_state(self.cfg)
            self.assertTrue(wt.exists())
        finally:
            os.close(fd)

    def test_young_worktree_is_left_alone(self):
        wt = self.leftover(age=time.time())
        factory.prune_local_state(self.cfg)
        self.assertTrue(wt.exists())

    def test_live_job_worktree_is_left_alone(self):
        with factory.job_worktree(self.cfg, REPO, "f/2-y", False) as wt:
            os.utime(wt, (OLD, OLD))
            factory.prune_local_state(self.cfg)
            self.assertTrue(wt.exists())

    def detached(self, age=OLD) -> Path:
        """A worktree as a crashed reviewer-eval run leaves it: detached, with an untracked file."""
        wt = self.cfg.work_dir / "work" / "eval-acme__app-49-dead01"
        git(self.base, "worktree", "add", "-q", "--detach", str(wt), "origin/main")
        (wt / ".factory-pr.diff").write_text("diff\n")
        os.utime(wt, (age, age))
        return wt

    def test_old_detached_worktree_is_removed_without_saving(self):
        wt = self.detached()
        done = factory.prune_local_state(self.cfg)
        self.assertFalse(wt.exists())
        self.assertTrue(any("detached" in d for d in done))
        self.assertEqual(self.saved_refs(), [])  # nothing to save on a detached checkout
        self.assertNotIn(str(wt), git(self.base, "worktree", "list"))

    def test_detached_worktree_whose_lock_is_held_is_left_alone(self):
        import fcntl
        wt = self.detached()
        lock = factory.job_lock_path(self.cfg, "acme__app", factory.detached_key(wt))
        lock.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(lock, os.O_RDWR | os.O_CREAT)
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            factory.prune_local_state(self.cfg)
        finally:
            os.close(fd)
        self.assertTrue(wt.exists())

    def test_young_detached_worktree_is_left_alone(self):
        wt = self.detached(age=time.time())
        factory.prune_local_state(self.cfg)
        self.assertTrue(wt.exists())

    def test_old_saved_refs_go_recent_ones_stay(self):
        head = git(self.base, "rev-parse", "HEAD")
        old = "refs/factory/saved/f/1-x/2026-01-01T000000Z-aaaaaaaa"
        new_ts = factory.iso(factory.now()).replace(":", "")
        new = f"refs/factory/saved/f/1-x/{new_ts}-bbbbbbbb"
        git(self.base, "update-ref", old, head)
        git(self.base, "update-ref", new, head)
        factory.prune_local_state(self.cfg)
        self.assertEqual(self.saved_refs(), [new])

    def test_unregistered_old_folder_is_removed(self):
        stray = self.cfg.work_dir / "work" / "acme__app__f_9-z__crash1"
        stray.mkdir()
        (stray / "half").write_text("x")
        os.utime(stray, (OLD, OLD))
        factory.prune_local_state(self.cfg)
        self.assertFalse(stray.exists())

    def test_dry_run_changes_nothing(self):
        wt = self.leftover()
        git(self.base, "update-ref", "refs/factory/saved/f/1-x/2026-01-01T000000Z-aaaaaaaa", "HEAD")
        done = factory.prune_local_state(self.cfg, dry=True)
        self.assertEqual(len(done), 2)
        self.assertTrue(wt.exists())
        self.assertEqual(len(self.saved_refs()), 1)

    def test_prune_if_due_runs_at_most_every_cleanup_hours(self):
        wt = self.leftover()
        factory.prune_if_due(self.cfg)
        self.assertFalse(wt.exists())
        wt2 = self.leftover(branch="f/3-w")
        factory.prune_if_due(self.cfg)  # stamp is fresh: skipped
        self.assertTrue(wt2.exists())
        self.cfg.worker["cleanup_hours"] = 0  # 0 turns it off
        stamp = self.cfg.work_dir / "last-cleanup"
        os.utime(stamp, (OLD, OLD))
        factory.prune_if_due(self.cfg)
        self.assertTrue(wt2.exists())


if __name__ == "__main__":
    unittest.main()
