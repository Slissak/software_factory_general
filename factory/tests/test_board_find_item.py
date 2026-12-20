"""Board.find_item looks up one issue's project items instead of listing the whole board.

Run: python3 -m unittest discover -s factory/tests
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
sys.modules["factory"] = factory
spec.loader.exec_module(factory)

URL = "https://github.com/acme/app/issues/7"


def board(number="3", org="acme"):
    b = factory.Board.__new__(factory.Board)  # skip __init__: no config needed
    b.number, b.org = number, org
    return b


def nodes(*items):
    return {"data": {"resource": {"projectItems": {"nodes": [
        {"id": i, "project": {"number": n, "owner": {"login": o}}} for i, n, o in items]}}}}


class FindItemTests(unittest.TestCase):
    def test_returns_the_item_on_this_board_only(self):
        b = board()
        data = nodes(("PVTI_other", 9, "acme"), ("PVTI_wrong_org", 3, "elsewhere"), ("PVTI_ok", 3, "ACME"))
        with mock.patch.object(factory, "gh_json", return_value=data) as gh, \
                mock.patch.object(b, "items", side_effect=AssertionError("listed the board")):
            self.assertEqual(b.find_item(URL), {"id": "PVTI_ok"})
        self.assertIn("url=" + URL, gh.call_args.args[0])

    def test_not_on_board_is_none_without_listing(self):
        b = board()
        with mock.patch.object(factory, "gh_json", return_value=nodes(("PVTI_other", 9, "acme"))), \
                mock.patch.object(b, "items", side_effect=AssertionError("listed the board")):
            self.assertIsNone(b.find_item(URL))

    def test_falls_back_to_listing_when_the_query_fails(self):
        b = board()
        listed = [{"id": "PVTI_x", "content": {"url": URL}}]
        with mock.patch.object(factory, "gh_json", side_effect=RuntimeError("gh failed")), \
                mock.patch.object(b, "items", return_value=listed):
            self.assertEqual(b.find_item(URL), listed[0])


if __name__ == "__main__":
    unittest.main()
