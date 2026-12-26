"""A review that ends after its PR was merged or closed must not move the card again.

Run: python3 -m unittest discover -s factory/tests
Needs PyYAML and git; no network, no gh.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("factory", HERE.parent / "bin" / "factory.py")
factory = importlib.util.module_from_spec(spec)
sys.modules["factory"] = factory  # dataclasses look the module up here
spec.loader.exec_module(factory)

REPO = "acme/app"
PR = {"number": 49, "title": "t", "body": "Closes #34", "headRefName": "f/34-x", "author": {"login": "other"}}
ISSUE = {"number": 34, "title": "Add a thing", "body": "", "url": "card", "comments": [], "labels": []}


class LateReviewTests(unittest.TestCase):
    def review(self, state: str, verdict: str):
        """Run one review; returns the board, the label calls and the gh review command."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        subprocess.run(["git", "init", "-q", tmp.name], check=True)
        w = object.__new__(factory.Worker)  # skip __init__: no config, ledger file or board
        w.cfg = mock.Mock(worker_id="test", worker={"github_user": "me"})
        w.engine, w.dry, w.repo, w.allowed = "local", False, REPO, set()
        w.ledger, w.board, w.prod = mock.Mock(), mock.Mock(), {"limits": {}}
        w.worktree = lambda *a: Path(tmp.name)
        real_sh, reviews = factory.sh, []

        def sh(cmd, **k):
            if cmd[0] == "git":
                return real_sh(cmd, **k)
            if cmd[:3] == ["gh", "pr", "review"]:
                reviews.append(cmd)
            return ""

        out = f"<<<REVIEW\nVERDICT: {verdict}\nREVIEW>>>"
        with mock.patch.object(factory, "sh", side_effect=sh), \
                mock.patch.object(factory, "issue_view", return_value=ISSUE), \
                mock.patch.object(factory, "gh_json", return_value={"state": state}), \
                mock.patch.object(factory, "run_engine", return_value=(out, False)), \
                mock.patch.object(factory, "block", return_value=f"VERDICT: {verdict}"), \
                mock.patch.object(factory, "comment"), \
                mock.patch.object(factory, "edit_labels") as labels:
            w._review(REPO, PR, set())
        return w.board, labels, reviews

    def test_merged_or_closed_pr_gets_the_review_and_nothing_else(self):
        for state in ("MERGED", "CLOSED"):
            for verdict in ("approved", "changes"):
                with self.subTest(state=state, verdict=verdict):
                    board, labels, reviews = self.review(state, verdict)
                    board.move.assert_not_called()
                    labels.assert_not_called()
                    self.assertEqual(len(reviews), 1)
                    self.assertIn("--comment", reviews[0])

    def test_open_pr_still_moves_the_card(self):
        for verdict, stage, flag in (("approved", "Merging", "--approve"), ("changes", "Ready", "--request-changes")):
            with self.subTest(verdict=verdict):
                board, _, reviews = self.review("OPEN", verdict)
                board.move.assert_called_once_with("card", stage, False)
                self.assertIn(flag, reviews[0])


if __name__ == "__main__":
    unittest.main()
