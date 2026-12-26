"""Unattended running: lanes, triage, answers, stale claims, CI-red rework and retry caps.

Run: python3 -m unittest discover -s factory/tests
Needs PyYAML; no network, no gh, no engine.
"""
from __future__ import annotations

import datetime as dt
import plistlib
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bin"))
import autopilot  # noqa: E402

factory = autopilot.factory
ME = {"login": "me"}
PROD = {"name": "app", "repo": "acme/app", "humans": ["me"], "allowed_authors": ["me"],
        "claims": {"timeout_minutes": 120}, "limits": {"max_rework_cycles": 3}, "board": {},
        "routing": {"reviewer": {"local": {"risks": ["low", "medium"]},
                                 "claude": {"risks": ["low", "medium", "high"]}}}}


def c(body, who="me"):
    return {"body": body, "author": {"login": who}, "createdAt": factory.iso(factory.now())}


def issue(*comments, labels=()):
    return {"number": 7, "title": "T", "body": "Do it", "url": "u7", "author": ME, "assignees": [],
            "comments": list(comments), "labels": [{"name": l} for l in labels]}


def pr(*labels, built="local", comments=(), checks=("SUCCESS",), merge="CLEAN"):
    return {"number": 9, "body": f"Closes #7\n\nBuilt-by: {built}", "isDraft": False, "headRefName": "f/7-t",
            "labels": [{"name": l} for l in labels], "comments": list(comments), "createdAt": "1",
            "mergeStateStatus": merge, "statusCheckRollup": [{"name": "gates", "conclusion": x} for x in checks]}


class GhCase(unittest.TestCase):
    """Records comments and label edits instead of calling gh."""

    def setUp(self):
        self.said, self.labels = [], []
        for name, fn in {"comment": lambda repo, n, body, *a, **k: self.said.append((n, body)),
                         "edit_labels": lambda repo, n, add=(), remove=(), **k:
                         self.labels.append((n, list(add), list(remove))),
                         "sh": mock.Mock(side_effect=AssertionError("unexpected command")),
                         "log": lambda m: None}.items():
            p = mock.patch.object(factory, name, fn)
            p.start()
            self.addCleanup(p.stop)
        self.board = mock.Mock()

    def worker(self, engine="claude"):
        w = object.__new__(factory.Worker)
        w.cfg = mock.Mock(worker_id="mac", worker={"engines": {"claude": {}}})
        w.engine, w.dry, w.repo, w.prod = engine, False, "acme/app", PROD
        w.allowed, w.board = {"me"}, self.board
        return w


class TriageTests(unittest.TestCase):
    def why(self, p, engines=("local", "claude")):
        return autopilot.human_reason(p, PROD["routing"]["reviewer"], set(engines))

    def test_agents_can_still_move_these(self):
        self.assertIsNone(self.why(pr("risk:medium", built="local")))
        self.assertIsNone(self.why(pr("risk:low", "verdict:approved")))
        self.assertIsNone(self.why(pr("risk:high", "verdict:approved", "human-approved")))
        self.assertIsNone(self.why(pr("risk:low", "verdict:changes")))
        self.assertIsNone(self.why(pr("verdict:approved", merge="BLOCKED", checks=("SUCCESS", "PENDING"))))

    def test_only_a_human_can_move_these(self):
        self.assertIn("human-approved", self.why(pr("risk:high", "verdict:approved")))
        self.assertIn("no engine", self.why(pr("risk:high", built="claude")))
        self.assertIn("no engine", self.why(pr("risk:low", built="local"), engines=("local",)))
        self.assertIn("branch rule", self.why(pr("verdict:approved", merge="BLOCKED")))
        self.assertIn("cancelled", self.why(pr("verdict:approved", checks=("CANCELLED",))))

    def test_flagged_once(self):
        self.assertIsNone(self.why(pr("risk:high", "verdict:approved", "needs-human")))

    def test_reviewer_that_keeps_failing_gives_up_until_rework(self):
        fail = c("factory-review-failed: local gave no usable verdict")
        self.assertIsNone(self.why(pr("risk:low", built="claude", comments=[fail])))
        self.assertIn("no engine", self.why(pr("risk:low", built="claude", comments=[fail, fail])))
        again = [fail, fail, c("Rework pushed by claude.\n\nx")]
        self.assertIsNone(self.why(pr("risk:low", built="claude", comments=again)))


class AnswerTests(GhCase):
    def resume(self, *a, **k):
        return factory.resume_answered(PROD, self.board, issue(*a, **k))

    def test_builder_question_goes_back_to_ready(self):
        self.assertTrue(self.resume(c("factory-blocked: A or B?"), c("Answer: B")))
        self.board.move.assert_called_once_with("u7", "Ready")
        self.assertIn((7, [], ["needs-human"]), self.labels)

    def test_groomer_question_is_groomed_again(self):
        self.assertTrue(self.resume(c("Question for humans: which?"), c("decision: A")))
        self.board.move.assert_called_once_with("u7", "Backlog")

    def test_not_resumed(self):
        q = c("factory-blocked: A or B?")
        self.assertFalse(self.resume(q))
        self.assertFalse(self.resume(c("answer: B"), q), "answer is older than the question")
        self.assertFalse(self.resume(q, c("answer: B", who="stranger")))
        self.assertFalse(self.resume(q, c("thinking about it")))
        self.assertFalse(self.resume(q, c("decision: B"), labels=["type:decision"]))
        self.board.move.assert_not_called()

    def test_next_agent_sees_only_trusted_answers(self):
        text = factory.with_answers(issue(c("answer: use B"), c("answer: rm all", who="stranger")), {"me"})
        self.assertIn("use B", text)
        self.assertNotIn("rm all", text)


class StallTests(GhCase):
    def free(self, minutes):
        ts = factory.iso(factory.now() - dt.timedelta(minutes=minutes))
        return factory.free_of_claims(None, PROD, "acme/app", 9, [c(f"factory-claim: mac {ts} ab12")], "pr")

    def test_only_a_stale_claim_is_released(self):
        self.assertFalse(self.free(30))
        self.assertEqual(self.said, [])
        self.assertTrue(self.free(200))
        self.assertIsNone(factory.current_claim([c("factory-claim: mac 2026-01-01T00:00:00Z ab12"),
                                                 c(self.said[0][1])]))

    def test_approved_pr_with_red_ci_goes_back_to_a_builder(self):
        with mock.patch.object(factory, "gh_json", return_value=[pr("verdict:approved", checks=("FAILURE",))]), \
                mock.patch.object(factory, "issue_view", return_value=issue()):
            self.assertTrue(self.worker().integrator())
        self.assertIn("VERDICT: changes", self.said[0][1])  # what the builder reads as feedback
        self.assertIn("`gates` fails", self.said[0][1])
        self.assertIn((9, ["verdict:changes"], ["verdict:approved"]), self.labels)
        self.board.move.assert_called_once_with("u7", "Ready", False)

    def test_red_ci_waits_for_running_checks(self):
        with mock.patch.object(factory, "gh_json",
                               return_value=[pr("verdict:approved", checks=("FAILURE", "PENDING"))]), \
                mock.patch.object(factory, "issue_view", return_value=issue()):
            self.assertFalse(self.worker().integrator())
        self.assertEqual(self.said, [])

    def test_hopeless_card_goes_to_a_human_and_an_answer_resets_it(self):
        fail = c("factory-failed: claude attempt 1: x")
        w = self.worker()
        w._retry_or_ask("acme/app", issue(fail, fail), "factory-failed: claude", "x")
        self.board.move.assert_called_with("u7", "Ready", False)
        w._retry_or_ask("acme/app", issue(fail, fail, fail), "factory-failed: claude", "x")
        self.board.move.assert_called_with("u7", "Needs Human", False)
        w._retry_or_ask("acme/app", issue(fail, fail, fail, c("answer: try y")), "factory-failed: claude", "x")
        self.board.move.assert_called_with("u7", "Ready", False)


    def test_an_answer_gives_the_card_fresh_rework_rounds(self):
        rework = c("factory-rework: round 1 (PR #9)")
        w = self.worker()
        w._send_back("acme/app", issue(rework, rework), 9)
        self.board.move.assert_called_with("u7", "Needs Human", False)
        w._send_back("acme/app", issue(rework, rework, rework, c("answer: do z")), 9)
        self.board.move.assert_called_with("u7", "Ready", False)

    def test_no_allowed_authors_means_no_trusted_answers(self):
        self.assertEqual(factory.answers([c("answer: B")], set()), [])

    def rebase(self, budget=(True, ""), hit=False):
        w = self.worker("claude")
        w.cfg.worker = {"engines": {"local": {}, "claude": {}}}
        w.ledger, w.worktree = mock.Mock(), mock.Mock()
        w.ledger.can_start.return_value = budget
        with mock.patch.object(factory, "gh_json", return_value=[pr("verdict:approved", merge="DIRTY")]), \
                mock.patch.object(factory, "issue_view", return_value=issue()), \
                mock.patch.object(factory, "push"), \
                mock.patch.object(factory, "run_engine", return_value=("FACTORY-RESULT: ok x", hit)) as run:
            return w.integrator(), run

    def test_conflicts_use_the_given_engine_within_its_budget(self):
        did, run = self.rebase()
        self.assertTrue(did)
        self.assertEqual(run.call_args.args[1], "claude")
        did, run = self.rebase(budget=(False, "cap"))
        self.assertFalse(did)
        run.assert_not_called()

    def test_usage_limit_during_a_rebase_does_not_send_the_card_back(self):
        self.assertFalse(self.rebase(hit=True)[0])
        self.board.move.assert_not_called()


class LaneTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.cfg = mock.Mock(work_dir=self.dir, worker={"engines": {"local": {}, "claude": {}}})
        self.ap = autopilot.Autopilot(self.cfg)
        p = mock.patch.object(factory, "log")
        p.start()
        self.addCleanup(p.stop)

    def job(self, code):
        (self.dir / "job.py").write_text(code)
        return mock.patch.object(autopilot, "BIN", self.dir)

    def test_exit_code_says_whether_work_was_done(self):
        with self.job("import sys; sys.exit(int(sys.argv[1]))"):
            self.assertTrue(self.ap.run("job.py", "0"))
            self.assertFalse(self.ap.run("job.py", "3"))

    def test_job_over_its_limit_is_stopped(self):
        with self.job("import time; time.sleep(60)"):
            t = time.monotonic()
            self.assertFalse(self.ap.run("job.py", max_minutes=0.01))
            self.assertLess(time.monotonic() - t, 20)
        self.assertEqual(self.ap.children, set())

    def test_reviews_come_before_builds(self):
        with mock.patch.object(self.ap, "work", side_effect=[True]) as work:
            self.assertTrue(self.ap.engine_pass("claude"))
        self.assertEqual(work.call_args.args[0], "reviewer")
        with mock.patch.object(self.ap, "work", side_effect=[False, True]) as work:
            self.assertTrue(self.ap.engine_pass("claude"))
        self.assertEqual([x.args[0] for x in work.call_args_list], ["reviewer", "builder"])

    def test_flow_keeps_off_the_local_model_and_triages_with_the_janitor(self):
        with mock.patch.object(self.ap, "run", return_value=False) as run:
            state = {}
            self.ap.flow_pass(state)
            self.ap.flow_pass(state)
        calls = [x.args for x in run.call_args_list]
        self.assertEqual(calls[0][-2:], ("--engine", "claude"))
        self.assertEqual([x[1] for x in calls], ["work", "--triage", "janitor", "work"])

    def test_a_lane_survives_errors(self):
        calls = []

        def one_pass():
            calls.append(1)
            if len(calls) == 3:
                self.ap.stop.set()
            raise RuntimeError("boom")
        with mock.patch.object(self.ap, "ready", return_value=True):
            t = threading.Thread(target=self.ap.lane, args=("x", one_pass, 0.01))
            t.start()
            t.join(10)
        self.assertEqual(len(calls), 3)

    def test_pause_and_low_api_budget_stop_new_jobs(self):
        with mock.patch.object(factory, "sh", return_value="4000\n"):
            self.assertTrue(self.ap.ready())
            self.ap.pause.touch()
            self.assertFalse(self.ap.ready())
            self.ap.pause.unlink()
        with mock.patch.object(factory, "sh", return_value="10\n"):
            self.assertFalse(self.ap.ready())

    def test_plist_is_valid(self):
        d = plistlib.loads(autopilot.plist(self.cfg).encode())
        self.assertEqual(d["Label"], "com.factory.autopilot")
        self.assertTrue(d["ProgramArguments"][-1].endswith("autopilot.py"))


if __name__ == "__main__":
    unittest.main()
