"""Tests for the reviewer eval (issue #3): case building, parsing, scoring, report.

Run: python3 -m unittest discover -s factory/tests
Needs PyYAML; no network, no gh, no git, no engine.
"""
from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("factory", HERE.parent / "bin" / "factory.py")
factory = importlib.util.module_from_spec(spec)
sys.modules["factory"] = factory  # dataclasses look the module up here; eval_reviewer imports it
spec.loader.exec_module(factory)
spec2 = importlib.util.spec_from_file_location("eval_reviewer", HERE.parent / "bin" / "eval_reviewer.py")
ev = importlib.util.module_from_spec(spec2)
spec2.loader.exec_module(ev)

REVIEW_CHANGES = """VERDICT: changes
SUMMARY: two problems
CRITERIA:
- [ ] handles bad input
FINDINGS:
1. blocker: `app/script.py:42` validate_script crashes on a non-string source → reject it
2. should: app/chat.py:88 json.JSONDecodeError is not caught in chat() → handle it
3. nit: rename x
"""


def pr_fixture(**over):
    pr = {"number": 49, "title": "Validate scripts", "body": "Closes #47",
          "commits": [{"oid": "aaa", "committedDate": "2026-12-01T10:00:00Z"},
                      {"oid": "bbb", "committedDate": "2026-12-01T11:00:00Z"},
                      {"oid": "ccc", "committedDate": "2026-12-02T09:00:00Z"}],
          "reviews": [{"submittedAt": "2026-12-01T12:00:00Z", "body": REVIEW_CHANGES}],
          "comments": []}
    pr.update(over)
    return pr


class ParseTests(unittest.TestCase):
    def test_findings(self):
        f = ev.parse_findings(REVIEW_CHANGES)
        self.assertEqual([x["severity"] for x in f], ["blocker", "should", "nit"])
        self.assertEqual((f[0]["file"], f[0]["line"]), ("app/script.py", 42))
        self.assertEqual((f[1]["file"], f[1]["line"]), ("app/chat.py", 88))
        self.assertEqual(f[2]["file"], "")

    def test_verdict(self):
        self.assertEqual(ev.verdict_of(REVIEW_CHANGES), "changes")
        self.assertEqual(ev.verdict_of("VERDICT: Approved"), "approved")
        self.assertEqual(ev.verdict_of("nothing"), "")


class CaseTests(unittest.TestCase):
    def test_case_uses_last_commit_before_first_changes_review(self):
        c = ev.case_from_pr(pr_fixture())
        self.assertEqual((c["pr"], c["sha"], c["issue"]), (49, "bbb", 47))
        self.assertEqual([b["severity"] for b in c["known_bugs"]], ["blocker", "should"])  # nits dropped

    def test_comment_reviews_count(self):  # own-account reviews are posted as comments
        c = ev.case_from_pr(pr_fixture(reviews=[], comments=[{"createdAt": "2026-12-01T12:00:00Z",
                                                              "body": REVIEW_CHANGES}]))
        self.assertEqual(c["sha"], "bbb")

    def test_no_rework_after_review_means_no_case(self):
        commits = pr_fixture()["commits"][:2]
        self.assertIsNone(ev.case_from_pr(pr_fixture(commits=commits)))

    def test_approved_only_means_no_case(self):
        self.assertIsNone(ev.case_from_pr(pr_fixture(reviews=[{"submittedAt": "2026-12-01T12:00:00Z",
                                                               "body": "VERDICT: approved"}])))

    def test_build_set_writes_jsonl_and_skips_non_factory_branches(self):
        prs = [{"number": 49, "labels": [], "headRefName": "f/47-validate"},
               {"number": 50, "labels": [], "headRefName": "dependabot/x"}]
        calls = []

        def gh(args):
            calls.append(args)
            return prs if args[1] == "list" else pr_fixture()
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ev, "EVAL_DIR", Path(d)), \
                mock.patch.object(ev.F, "gh_json", side_effect=gh), mock.patch.object(ev.F, "log"):
            path = ev.build_set({"name": "app", "repo": "acme/app"}, 50)
            rows = [json.loads(l) for l in path.read_text().splitlines()]
        self.assertEqual([r["pr"] for r in rows], [49])
        self.assertEqual(len(calls), 2)  # list + one view; the dependabot PR is never fetched


class ScoreTests(unittest.TestCase):
    bugs = ev.parse_findings(REVIEW_CHANGES)[:2]

    def test_plain_match_same_file_nearby_line(self):
        f = ev.parse_findings("1. blocker: app/script.py:50 crash on ints\n2. nit: app/chat.py:88 style")
        self.assertEqual(ev.score_plain(self.bugs, f), [True, False])  # nit is below 'should'

    def test_plain_match_far_line_or_other_file_misses(self):
        f = ev.parse_findings("1. blocker: app/script.py:200 x\n2. blocker: app/other.py:88 y")
        self.assertEqual(ev.score_plain(self.bugs, f), [False, False])

    def test_judge_parses_answer_and_records_job(self):
        ledger = mock.Mock(can_start=mock.Mock(return_value=(True, "")))
        out = 'blah\n=== JUDGE JSON ===\n{"caught": [true, false]}\n=== END ===\n'
        with mock.patch.object(ev.F, "run_engine", return_value=(out, False)) as run:
            got = ev.score_judge(mock.Mock(), self.bugs, ev.parse_findings(REVIEW_CHANGES), Path("."), ledger)
        self.assertEqual(got, [True, False])
        self.assertTrue(run.call_args.kwargs["read_only"])
        ledger.record.assert_called_once()

    def test_judge_bad_answer_returns_none(self):
        ledger = mock.Mock(can_start=mock.Mock(return_value=(True, "")))
        with mock.patch.object(ev.F, "run_engine", return_value=('{"caught": [true]}', False)):
            self.assertIsNone(ev.score_judge(mock.Mock(), self.bugs, [self.bugs[0]], Path("."), ledger))

    def test_judge_skipped_when_no_findings(self):
        with mock.patch.object(ev.F, "run_engine", side_effect=AssertionError):
            self.assertEqual(ev.score_judge(mock.Mock(), self.bugs, [], Path("."), mock.Mock()), [False, False])


class RunTests(unittest.TestCase):
    def test_run_eval_writes_report_with_recall_and_false_approvals(self):
        case = ev.case_from_pr(pr_fixture())
        reviews = {49: "VERDICT: changes\nFINDINGS:\n1. blocker: app/script.py:40 crash\n",
                   50: "VERDICT: approved\nFINDINGS:\n"}
        cases = [case, dict(case, pr=50)]
        cfg = mock.Mock()
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ev, "EVAL_DIR", Path(d)), \
                mock.patch.object(ev, "load_cases", return_value=cases), \
                mock.patch.object(ev, "review_case", side_effect=lambda c, p, e, k, l, f: reviews[k["pr"]]), \
                mock.patch.object(ev.F, "Ledger"), mock.patch.object(ev.F, "log"):
            text = ev.run_eval(cfg, {"name": "app", "repo": "acme/app"}, "local", None, False, False).read_text()
        self.assertIn("1/4 known bugs caught (25 %)", text)
        self.assertIn("1/2 PRs approved despite known bugs (50 %)", text)
        self.assertIn("| #49 | changes | 1/2 |", text)

    def test_cached_review_skips_engine_and_git(self):
        case = ev.case_from_pr(pr_fixture())
        with tempfile.TemporaryDirectory() as d:
            cfg = mock.Mock(work_dir=Path(d))
            cache = Path(d) / "eval-cache" / "app" / "local" / "49-bbb.txt"
            cache.parent.mkdir(parents=True)
            cache.write_text("VERDICT: approved")
            with mock.patch.object(ev.F, "gh_json", side_effect=AssertionError), \
                    mock.patch.object(ev.F, "run_engine", side_effect=AssertionError):
                got = ev.review_case(cfg, {"name": "app", "repo": "acme/app"}, "local", case, mock.Mock(), False)
        self.assertEqual(got, "VERDICT: approved")


class GitTests(unittest.TestCase):
    """The uncached path against a real local repo: worktree at the case commit, diff from the fork point."""

    def test_review_case_reviews_the_old_commit_and_cleans_up(self):
        import os
        import subprocess
        git = lambda cwd, *a: subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True,
                                             text=True).stdout.strip()
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                   "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": str(root / "gc")}
            (root / "gc").write_text("[init]\n\tdefaultBranch = main\n")
            with mock.patch.dict(os.environ, env):
                git(root, "init", "-q", "--bare", "origin.git")
                git(root, "clone", "-q", "origin.git", "seed")
                seed = root / "seed"
                (seed / "README").write_text("hi\n"); git(seed, "add", "-A"); git(seed, "commit", "-qm", "init")
                git(seed, "push", "-q", "origin", "main")
                git(seed, "checkout", "-qb", "f/47-x")
                (seed / "a.py").write_text("v1\n"); git(seed, "add", "-A"); git(seed, "commit", "-qm", "v1")
                old = git(seed, "rev-parse", "HEAD")
                (seed / "a.py").write_text("v2\n"); git(seed, "commit", "-qam", "rework")
                git(seed, "push", "-q", "origin", "f/47-x")
                git(seed, "checkout", "-q", "main"); (seed / "b").write_text("later\n")
                git(seed, "add", "-A"); git(seed, "commit", "-qm", "main moves on"); git(seed, "push", "-q", "origin", "main")
                work = root / "fw"
                for sub in ("repos", "work", "logs"):
                    (work / sub).mkdir(parents=True)
                git(root, "clone", "-q", "origin.git", str(work / "repos" / "acme__app"))
                cfg = mock.Mock(work_dir=work, shared={"base_branch": "main"})
                case = {"pr": 49, "sha": old, "issue": None, "known_bugs": []}
                seen = {}

                def engine(cfg_, eng, prompt, cwd, **kw):
                    seen["head"] = git(cwd, "rev-parse", "HEAD")
                    seen["diff"] = (cwd / ".factory-pr.diff").read_text()
                    seen["read_only"] = kw["read_only"]
                    return "=== REVIEW ===\nVERDICT: approved\n=== END ===\n", False
                ledger = mock.Mock(can_start=mock.Mock(return_value=(True, "")))
                with mock.patch.object(ev.F, "gh_json", return_value={"body": "Closes #47"}), \
                        mock.patch.object(ev.F, "load_prompt", return_value="{{PR_DIFF_PATH}}"), \
                        mock.patch.object(ev.F, "run_engine", side_effect=engine), mock.patch.object(ev.F, "log"):
                    got = ev.review_case(cfg, {"name": "app", "repo": "acme/app"}, "local", case, ledger, False)
                self.assertEqual(got, "VERDICT: approved")
                self.assertEqual(seen["head"], old)
                self.assertIn("+v1", seen["diff"])
                self.assertNotIn("later", seen["diff"])  # main's later commits are not in the PR diff
                self.assertTrue(seen["read_only"])
                self.assertEqual(list((work / "work").iterdir()), [])  # worktree removed
                self.assertEqual(list((work / "locks").glob("*detached-eval-*")), [])  # its lock too
                ledger.record.assert_called_once()


if __name__ == "__main__":
    unittest.main()
