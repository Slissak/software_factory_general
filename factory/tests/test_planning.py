"""Planning ahead: split big cards, verify a finished milestone, slice the next one.

Run: python3 -m unittest discover -s factory/tests
Needs PyYAML; no network, no gh, no engine.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bin"))
import planning  # noqa: E402

factory = planning.factory
ROOT = Path(__file__).resolve().parents[2]
PLAN = [("M0", "Skeleton"), ("M1", "First path"), ("M2", "More")]
PLAN_MD = "## Milestones\n| ID | Name | Goal |\n|---|---|---|\n" + "".join(f"| {i} | {n} | g |\n" for i, n in PLAN)


def c(body, who="me"):
    return {"body": body, "author": {"login": who}, "createdAt": factory.iso(factory.now())}


def result(status="ok", summary="", created=(), hit=False):
    return {"status": status, "summary": summary, "created": list(created), "hit_limit": hit}


class PureTests(unittest.TestCase):
    def test_reads_tables_headings_and_the_template(self):
        self.assertEqual(planning.plan_milestones(PLAN_MD), PLAN)
        self.assertEqual(planning.plan_milestones("### M1 — First path\ntext M9\n### **M2**: More\n"), PLAN[1:])
        template = (ROOT / "templates/docs/plan.md").read_text()
        self.assertEqual([m for m, _ in planning.plan_milestones(template)], ["M0", "M1", "M2"])

    def test_next_step(self):
        step = lambda titles, *said: planning.next_step(PLAN, titles, [c(s) for s in said])  # noqa: E731
        self.assertEqual(step([]), ("slice", "M0"))
        self.assertEqual(step(["M0 Skeleton"]), ("verify", "M0"))
        self.assertEqual(step(["M0 Skeleton"], "factory-verified: M0"), ("slice", "M1"))
        self.assertEqual(step([], "factory-verified: M0", "factory-sliced: M1"), ("verify", "M1"))
        self.assertEqual(step(["M0 a", "M2 b"], "factory-verified: M0", "milestone-verified: M2"), ("slice", "M1"),
                         "a milestone sliced out of order must not hide the one before it")
        self.assertEqual(step(["M10 Later"]), ("slice", "M0"), "M10 is not M1")
        self.assertIsNone(step([], *(f"factory-verified: M{i}" for i in range(3))))


class PassTests(unittest.TestCase):
    def setUp(self):
        self.said, self.labels, self.cmds = [], [], []
        self.issues, self.titles, self.comments = [], [], []
        self.bodies = []

        def gh_json(args):
            if args[0] == "api":
                return [{"title": t} for t in self.titles]
            return self.bodies if "body" in args[-1] else self.issues

        def sh(cmd, **k):
            self.cmds.append(cmd)
            return PLAN_MD
        for name, fn in {"gh_json": gh_json, "sh": sh, "log": lambda m: None,
                         "comment": lambda repo, n, body, *a, **k: self.said.append((n, body)),
                         "edit_labels": lambda repo, n, add=(), remove=(), **k:
                         self.labels.append((n, list(add), list(remove))),
                         "low_resources": lambda cfg: None,
                         "issue_view": lambda repo, n: {"number": n, "title": "Big", "body": "b", "url": f"u{n}",
                                                        "comments": self.comments, "labels": []},
                         "try_claim": lambda *a, **k: "n1", "release": mock.Mock()}.items():
            p = mock.patch.object(factory, name, fn)
            p.start()
            self.addCleanup(p.stop)
        w = self.w = mock.MagicMock(spec=factory.Worker)
        w.prod = {"name": "app", "humans": ["me"], "claims": {"timeout_minutes": 120}}
        w.repo, w.allowed, w.engine, w.dry, w.cfg = "acme/app", {"me"}, "claude", False, mock.Mock()
        w.board, w.ledger = mock.Mock(), mock.Mock()
        w.ledger.can_start.return_value = (True, "")
        w.boards = [w.board]
        self.planner = planning.Planner(w)

    def issue(self, n, *labels, milestone=None, who="me"):
        self.issues.append({"number": n, "labels": [{"name": l} for l in labels], "author": {"login": who},
                            "milestone": {"title": milestone} if milestone else None})

    def epic(self, *extra, **k):
        self.issue(2, "type:epic", "plan-approved", *extra, **k)

    def texts(self):
        return "\n".join(b for _, b in self.said)

    def test_slices_the_next_milestone_once_the_last_is_verified(self):
        self.epic()
        self.titles, self.comments = ["M0 Skeleton"], [c("factory-verified: M0")]
        self.w.run_role.return_value = result(created=[10, 11])
        self.assertTrue(self.planner.one_pass())
        self.assertEqual(self.w.run_role.call_args.args[0], "slicer")
        self.assertEqual(self.w.run_role.call_args.args[3].splitlines()[0], "M1 First path")
        self.assertIn((2, "factory-sliced: M1"), self.said)

    def test_verdict_decides_whether_the_milestone_counts_as_done(self):
        self.epic()
        self.titles = ["M0 Skeleton"]
        self.w.run_role.return_value = result(summary="pass")
        self.assertTrue(self.planner.one_pass())
        self.assertEqual(self.w.run_role.call_args.args[0], "verifier")
        self.assertIn((2, "factory-verified: M0"), self.said)
        self.said.clear()
        self.w.run_role.return_value = result(summary="fail", created=[12])
        self.planner.one_pass()
        self.assertNotIn("factory-verified", self.texts())

    def test_never_plans_without_a_clear_human_approval(self):
        for setup in (lambda: self.issue(2, "type:epic"),                          # not approved
                      lambda: self.epic("replan"),                                 # plan is changing
                      lambda: self.epic(who="stranger"),
                      lambda: (self.epic(), self.issue(3, "type:epic", "plan-approved")),
                      lambda: (self.epic(), self.issue(5, milestone="M0 Skeleton")),  # still building
                      lambda: (self.epic(), self.issue(6, "type:bug"))):
            self.issues.clear()
            setup()
            self.assertFalse(self.planner.one_pass())
        self.w.run_role.assert_not_called()

    def test_split_replaces_the_card_and_moves_its_dependents(self):
        self.issue(7, "needs-split", milestone="M1 First path")
        self.bodies = [{"number": 8, "body": "blocked-by #7", "comments": []},
                       {"number": 9, "body": "blocked-by #70", "comments": []}]
        self.w.run_role.return_value = result(created=[20, 21])
        self.assertTrue(self.planner.one_pass())
        waits = [b for n, b in self.said if n == 8]
        self.assertTrue(waits and waits[0].startswith("blocked-by #20 #21\n"))
        self.assertEqual([b for n, b in self.said if n == 9], [])
        self.assertEqual(self.cmds[-1][:4], ["gh", "issue", "close", "7"])

    def test_failed_split_keeps_the_card(self):
        self.issue(7, "needs-split")
        self.w.run_role.return_value = result("failed", "no idea")
        self.planner.one_pass()
        self.assertEqual(self.cmds, [])
        self.assertIn("factory-plan-failed: split", self.texts())

    def test_asks_after_three_failures_then_waits_for_the_answer(self):
        self.epic()
        self.comments = [c("factory-plan-failed: slice M0, attempt 1: x"), c("factory-plan-failed: slice M0, attempt 2: x")]
        self.w.run_role.side_effect = RuntimeError("bad json")
        self.planner.one_pass()
        self.assertIn((2, ["needs-human"], []), self.labels)
        self.comments.append(c("factory-blocked: help"))
        self.w.run_role.reset_mock()
        self.assertFalse(self.planner.one_pass())
        self.w.run_role.assert_not_called()
        self.comments.append(c("answer: use fewer issues"))
        self.planner.one_pass()
        self.assertIn("use fewer issues", self.w.run_role.call_args.args[3])

    def test_usage_limit_is_not_a_failure(self):
        self.epic()
        self.w.run_role.return_value = result("failed", hit=True)
        self.planner.one_pass()
        self.assertEqual(self.said, [])


if __name__ == "__main__":
    unittest.main()
