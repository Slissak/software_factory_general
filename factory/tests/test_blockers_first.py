"""New cards are created after the cards they are blocked by, so no blocked-by link is lost."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
import factory  # noqa: E402


def card(key, *blocked_by):
    return {"key": key, "title": key, "blocked_by": list(blocked_by)}


def keys(specs):
    return [s["key"] for s in specs]


class BlockersFirst(unittest.TestCase):
    def test_keeps_an_order_that_already_works(self):
        self.assertEqual(keys(factory.blockers_first([card("A"), card("B", "A"), card("C")])), ["A", "B", "C"])

    def test_moves_a_card_after_a_blocker_listed_later(self):
        self.assertEqual(keys(factory.blockers_first([card("M4-3", "M2-1"), card("M4-4"), card("M2-1")])),
                         ["M4-4", "M2-1", "M4-3"])

    def test_unknown_blocker_does_not_hold_a_card_back(self):
        self.assertEqual(keys(factory.blockers_first([card("A", "gone")])), ["A"])

    def test_loop_keeps_every_card_and_warns(self):
        with mock.patch.object(factory, "log") as log:
            self.assertEqual(keys(factory.blockers_first([card("A", "B"), card("B", "A"), card("C")])), ["C", "A", "B"])
        log.assert_called_once()

    def test_created_card_links_to_a_blocker_listed_later(self):
        bodies, numbers = {}, iter(range(1, 9))

        def sh(cmd, input_text=None, **_):
            if cmd[:3] != ["gh", "issue", "create"]:
                return ""
            n = next(numbers)
            bodies[cmd[cmd.index("--title") + 1]] = (n, input_text)
            return f"https://github.com/o/r/issues/{n}\n"

        w = mock.Mock(dry=False)
        with mock.patch.object(factory, "sh", sh), mock.patch.object(factory, "gh_json", return_value=[]):
            factory.create_issues(w, "o/r", [card("late", "first"), card("first")], epic=None)
        self.assertIn(f"blocked-by #{bodies['first'][0]}", bodies["late"][1])
        w.board._set_select.assert_called_with(mock.ANY, mock.ANY, "Blocked")


if __name__ == "__main__":
    unittest.main()
