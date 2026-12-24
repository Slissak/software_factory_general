"""Dry runs must not claim, write the ledger, make a worktree or start an engine (issue #7).

Run: python3 -m unittest discover -s factory/tests
Needs PyYAML; no network, no gh, no git.
"""
from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("factory", HERE.parent / "bin" / "factory.py")
factory = importlib.util.module_from_spec(spec)
sys.modules["factory"] = factory  # dataclasses look the module up here
spec.loader.exec_module(factory)

REPO = "acme/app"


def boom(*a, **k):
    raise AssertionError("must not be called in a dry run")


class Ledger:
    def can_start(self, engine):
        return True, ""

    record = staticmethod(boom)


class DryRunTests(unittest.TestCase):
    def worker(self):
        w = object.__new__(factory.Worker)  # skip __init__: no config, ledger file or board
        w.cfg = mock.Mock(worker_id="test", worker={"engines": {"claude": {}}})
        w.engine, w.dry = "claude", True
        w.ledger = Ledger()
        w.board = mock.Mock()
        w.repo, w.allowed = REPO, set()
        w.prod = {"name": "app", "repo": REPO, "board": {"ready_wip": 6},
                  "routing": {"reviewer": {"claude": {"risks": ["low", "medium", "high"]}}}}
        w.worktree = boom
        return w

    def setUp(self):
        issue = {"number": 34, "title": "Add a thing", "body": "", "url": "u", "comments": [],
                 "author": {"login": "someone"}, "labels": []}
        card = {"content": {"repository": REPO, "number": 34}}
        pr = {"number": 49, "title": "t", "body": "", "labels": [], "headRefName": "f/34-add-a-thing",
              "author": {"login": "x"}, "isDraft": False, "url": "u"}
        self.patches = [
            mock.patch.object(factory, "board_issues_in", return_value=[card]),
            mock.patch.object(factory, "issue_view", return_value=issue),
            mock.patch.object(factory, "eligible_builder", return_value=True),
            mock.patch.object(factory, "current_claim", return_value=None),
            mock.patch.object(factory, "gh_json", side_effect=lambda args: [pr] if args[1] == "list"
                              else {"comments": []}),
            mock.patch.object(factory, "try_claim", side_effect=boom),
            mock.patch.object(factory, "run_engine", side_effect=boom),
            mock.patch.object(factory, "comment", side_effect=boom),
            mock.patch.object(factory, "log"),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def test_builder_reports_pick_only(self):
        self.assertTrue(self.worker().builder())
        factory.log.assert_called_with("dry-run: would build acme/app#34 with claude on f/34-add-a-thing")

    def test_reviewer_reports_pick_only(self):
        self.assertTrue(self.worker().reviewer())
        factory.log.assert_called_with("dry-run: would review acme/app PR #49 with claude")

    def test_groomer_reports_pick_only(self):
        self.assertTrue(self.worker().groomer())
        factory.log.assert_called_with("dry-run: would groom acme/app#34 with claude")

    def test_conflict_rebase_reports_only(self):
        self.worker()._resolve_conflict(REPO, {"number": 49, "headRefName": "f/34-add-a-thing"}, None)
        factory.log.assert_called_with("dry-run: would rebase acme/app PR #49 (f/34-add-a-thing) with claude")

    def test_one_shot_role_reports_only(self):
        self.worker().run_role("verifier", REPO, 34, "")
        factory.log.assert_called_with("dry-run: would run verifier on acme/app#34 with claude on f/34-verifier")


if __name__ == "__main__":
    unittest.main()
