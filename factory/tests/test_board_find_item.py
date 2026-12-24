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



class BoardCacheTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.b = board()
        self.b._cache_dir = Path(self.tmp.name)
        self.listing = {"items": [{"id": "PVTI_1", "Stage": "Ready", "content": {"url": URL}}]}

    def tearDown(self):
        self.tmp.cleanup()

    def test_second_read_within_ttl_uses_the_cache(self):
        with mock.patch.object(factory, "gh_json", return_value=self.listing) as gh:
            first = self.b.items()
            second = board_with(self.b._cache_dir).items()  # another process, same machine
        self.assertEqual(gh.call_count, 1)
        self.assertEqual(first, second)
        self.assertEqual(first[0]["stage"], "Ready")

    def test_expired_cache_reads_again(self):
        with mock.patch.object(factory, "gh_json", return_value=self.listing) as gh:
            self.b.items()
            with mock.patch.object(factory.Board, "ITEMS_TTL_S", 0):
                self.b.items()
        self.assertEqual(gh.call_count, 2)

    def test_a_board_write_drops_the_cache(self):
        self.b._meta = {"project_id": "P", "fields": {"Stage": {"id": "F", "options": [{"id": "O", "name": "Done"}]}}}
        with mock.patch.object(factory, "gh_json", return_value=self.listing) as gh, \
                mock.patch.object(factory, "sh"):
            self.b.items()
            self.b._set_select("PVTI_1", "Stage", "Done")
            self.b.items()
        self.assertEqual(gh.call_count, 2)


def board_with(cache_dir):
    b = board()
    b._cache_dir = cache_dir
    return b


if __name__ == "__main__":
    unittest.main()
