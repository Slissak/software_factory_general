"""Tests for templates/.github/scripts/test-integrity.sh, the CI gate that keeps builder-written
tests honest. Each test builds a small product repo (origin + a PR branch) and runs the script.

Run: python3 -m unittest discover -s factory/tests   (needs bash, git, make)
"""
from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "templates" / ".github" / "scripts" / "test-integrity.sh"
MAKEFILE = "test:\n\tfor f in tests/test_*.sh; do sh $$f || exit 1; done\n"


def git(cwd, *args) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


class GateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
                    "GIT_CONFIG_GLOBAL": str(root / "gitconfig"), "LABELS": ""}
        (root / "gitconfig").write_text("[init]\n\tdefaultBranch = main\n")
        os.environ.update({k: self.env[k] for k in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL",
                           "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL", "GIT_CONFIG_GLOBAL")})
        origin = root / "origin.git"
        git(root, "init", "-q", "--bare", str(origin))
        self.repo = root / "repo"
        git(root, "clone", "-q", str(origin), str(self.repo))
        self.write({"Makefile": MAKEFILE,
                    "src/add.sh": "add() { echo $(($1 + $2)); }\n",
                    "tests/test_add.sh": '. src/add.sh\n[ "$(add 1 2)" = 3 ] || exit 1\n',
                    "README.md": "app\n"})
        self.commit("init")
        git(self.repo, "push", "-q", "origin", "main")
        git(self.repo, "checkout", "-qb", "f/1-pr")

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, files: dict[str, str | None]):
        for path, text in files.items():
            p = self.repo / path
            if text is None:
                p.unlink()
                continue
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)

    def commit(self, msg="change"):
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", msg)

    def gate(self, mode: str, labels: str = "") -> subprocess.CompletedProcess:
        return subprocess.run(["bash", str(SCRIPT), mode], cwd=self.repo, capture_output=True, text=True,
                              env={**self.env, "LABELS": labels})

    def assertPasses(self, mode, labels=""):
        r = self.gate(mode, labels)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def assertFails(self, mode, needle, labels=""):
        r = self.gate(mode, labels)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(needle, r.stdout)

    # a good builder PR: new code plus a new test that needs it
    def good_pr(self):
        self.write({"src/mul.sh": "mul() { echo $(($1 * $2)); }\n",
                    "tests/test_mul.sh": '. src/mul.sh\n[ "$(mul 2 3)" = 6 ] || exit 1\n'})
        self.commit()

    def test_good_pr_passes_both_gates(self):
        self.good_pr()
        self.assertPasses("static")
        self.assertIn("tests fail without the change", self.assertPasses("vacuity"))

    def test_appending_to_an_existing_test_is_allowed(self):
        self.write({"src/add.sh": "add() { echo $(($1 + $2)); }\nadd3() { echo $(($1 + $2 + $3)); }\n",
                    "tests/test_add.sh": '. src/add.sh\n[ "$(add 1 2)" = 3 ] || exit 1\n'
                                         '[ "$(add3 1 2 3)" = 6 ] || exit 1\n'})
        self.commit()
        self.assertPasses("static")
        self.assertPasses("vacuity")

    def test_code_without_tests_fails(self):
        self.write({"src/mul.sh": "mul() { echo $(($1 * $2)); }\n"})
        self.commit()
        self.assertFails("static", "adds or extends no tests")

    def test_no_new_tests_label_allows_behaviour_neutral_change(self):
        self.write({"src/add.sh": "add() {\n  echo $(($1 + $2))\n}\n"})
        self.commit()
        self.assertPasses("static", "no-new-tests")
        self.assertIn("skipped", self.assertPasses("vacuity", "no-new-tests"))

    def test_changing_an_existing_test_fails(self):
        self.write({"tests/test_add.sh": '. src/add.sh\n[ "$(add 1 2)" = 4 ] || exit 0\n'})
        self.commit()
        self.assertFails("static", "append-only")

    def test_tests_change_ok_label_allows_it(self):
        self.write({"tests/test_add.sh": '. src/add.sh\n[ "$(add 2 2)" = 4 ] || exit 1\n'})
        self.commit()
        self.assertIn("allowed by tests-change-ok", self.assertPasses("static", "tests-change-ok"))

    def test_deleting_an_existing_test_fails(self):
        self.write({"tests/test_add.sh": None})
        self.commit()
        self.assertFails("static", "(deleted)")

    def test_renaming_an_existing_test_fails(self):
        git(self.repo, "mv", "tests/test_add.sh", "tests/test_sum.sh")
        self.commit()
        self.assertFails("static", "renamed to")

    def test_adding_a_skip_marker_fails(self):
        self.good_pr()
        self.write({"tests/test_skip.py": "import pytest\n\n@pytest.mark.skip\ndef test_x():\n    assert False\n"})
        self.commit()
        self.assertFails("static", "skip/only markers")

    def test_code_without_a_test_target_fails(self):
        self.write({"Makefile": "lint:\n\ttrue\n"})
        self.good_pr()
        self.assertFails("static", "no 'test' target")

    def test_docs_only_pr_needs_nothing(self):
        self.write({"README.md": "app, documented\n", "docs/plan.md": "plan\n"})
        self.commit()
        self.assertPasses("static")
        self.assertPasses("vacuity")

    def test_tests_that_pass_without_the_change_fail_vacuity(self):
        self.write({"src/mul.sh": "mul() { echo $(($1 * $2)); }\n",
                    "tests/test_mul.sh": '[ "$((2 * 3))" = 6 ] || exit 1\n'})  # never calls mul
        self.commit()
        self.assertPasses("static")
        self.assertFails("vacuity", "pass with its code change reverted")

    def test_vacuity_reverts_modified_code_too(self):
        self.write({"src/add.sh": "add() { echo $(($1 + $2)); }\nneg() { echo $((0 - $1)); }\n",
                    "tests/test_neg.sh": '. src/add.sh\n[ "$(neg 2)" = -2 ] || exit 1\n'})
        self.commit()
        self.assertPasses("vacuity")
        self.assertIn("neg()", (self.repo / "src/add.sh").read_text())  # checkout restored


if __name__ == "__main__":
    unittest.main()
