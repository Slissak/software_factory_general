"""Low disk or memory stops engine jobs, and only old job logs are deleted.

Run: python3 -m unittest discover -s factory/tests
Needs PyYAML; no network, no gh, no engine.
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bin"))
import factory  # noqa: E402


class HealthCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        (self.dir / "logs").mkdir()
        self.cfg = mock.Mock(work_dir=self.dir, worker={})
        p = mock.patch.object(factory, "log")
        p.start()
        self.addCleanup(p.stop)

    def low(self, free_gb=100, level="1", platform="darwin"):
        sh = mock.Mock(side_effect=level) if isinstance(level, Exception) else mock.Mock(return_value=f"{level}\n")
        with mock.patch.object(factory.shutil, "disk_usage", return_value=mock.Mock(free=free_gb * 1e9)), \
                mock.patch.object(factory.sys, "platform", platform), mock.patch.object(factory, "sh", sh):
            return factory.low_resources(self.cfg)


class LowResourcesTests(HealthCase):
    def test_disk_floor(self):
        self.assertIn("19 GB", self.low(free_gb=19))
        self.assertIsNone(self.low(free_gb=21))
        self.cfg.worker = {"min_free_disk_gb": 60}
        self.assertIn("59 GB", self.low(free_gb=59))

    def test_only_critical_memory_pressure_stops_work(self):
        self.assertIsNone(self.low(level="2"))
        self.assertIn("memory", self.low(level="4"))
        self.assertIsNone(self.low(level=RuntimeError("no sysctl")))
        self.assertIsNone(self.low(level="4", platform="linux"))

    def test_worker_skips_engine_roles_but_still_merges(self):
        w = object.__new__(factory.Worker)
        w.cfg = self.cfg
        board = mock.Mock(product={"name": "app", "repo": "acme/app"})
        w.boards = [board]
        with mock.patch.object(factory, "low_resources", return_value="disk full"), \
                mock.patch.object(factory.Worker, "builder", return_value=True) as build, \
                mock.patch.object(factory.Worker, "integrator", return_value=True):
            self.assertFalse(w.run("builder"))
            build.assert_not_called()
            self.assertTrue(w.run("integrator"))


class CleanLogsTests(HealthCase):
    def add(self, name, days):
        p = self.dir / "logs" / name
        p.write_text("x")
        t = time.time() - days * 86400
        os.utime(p, (t, t))
        return p

    def test_deletes_only_old_job_logs(self):
        old = self.add("2026-11-01T101500Z_local_build34.log", 40)
        new = self.add("2026-12-20T101500Z_claude_review49.log", 5)
        service = self.add("local-worker.log", 40)
        self.assertEqual(factory.clean_logs(self.cfg), 1)
        self.assertEqual([old.exists(), new.exists(), service.exists()], [False, True, True])

    def test_zero_keeps_everything(self):
        old = self.add("2026-11-01T101500Z_local_build34.log", 400)
        self.cfg.worker = {"log_retention_days": 0}
        self.assertEqual(factory.clean_logs(self.cfg), 0)
        self.assertTrue(old.exists())

    def test_pattern_matches_the_names_the_worker_writes(self):
        name = f"{factory.iso(factory.now()).replace(':', '')}_local_build34.log"
        self.assertRegex(name, factory.JOB_LOG_RE)


if __name__ == "__main__":
    unittest.main()
