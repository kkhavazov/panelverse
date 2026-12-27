import json
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import httpx
import polars as pl

from panelverse.__main__ import ingest
from panelverse.inspect_run import inspect
from panelverse.silver import (
    WorkEdition, build_edition_isbn10, build_edition_isbn13, build_work_editions, build_work_snapshot,
    isbn10_checksum_valid, isbn13_checksum_valid, select_work_editions,
)
from panelverse.sources import edition_id_from_key, next_edition_offset, select_edition_batch


class Editions(unittest.TestCase):
    def test_edition_batch_boundaries(self):
        works = ["OL3W", "OL2W", "OL10W", "OL2W", "OL4W"]
        self.assertEqual(select_edition_batch(iter(works), None, 3), ["OL10W", "OL2W", "OL3W"])
        self.assertEqual(select_edition_batch(works, "OL2W", 1), ["OL3W"])
        self.assertEqual(select_edition_batch(works, "OL1W", 5), ["OL2W", "OL3W", "OL4W"])
        self.assertEqual(select_edition_batch(works, "OL4W", 2), [])
        self.assertEqual(select_edition_batch([], None, 2), [])

    def test_batch_is_stable_across_input_orders_and_repeated_hits(self):
        works = ["OL4W", "OL4W", "OL3W", "OL1W", "OL2W"]
        for ids in (works, reversed(works)):
            self.assertEqual(select_edition_batch(ids, None, 2), ["OL1W", "OL2W"])

    @patch("panelverse.bronze.time.sleep")
    def test_edition_batch_reaches_silver(self, _sleep):
        requested = []

        def respond(request):
            if request.url.path == "/search.json":
                return httpx.Response(200, json={"docs": [
                    {"key": f"/works/OL{n}W"} for n in (4, 3, 1, 2, 2)
                ]})
            if request.url.path == "/sparql":
                return httpx.Response(200, json={"results": {"bindings": []}})
            requested.append(request.url.path)
            return httpx.Response(200, json={"entries": [{"key": "/books/OL7M"}]})

        with httpx.Client(transport=httpx.MockTransport(respond)) as client:
            result = ingest(client, ["Example"], 1, self.root, edition_works=2, edition_after="OL1W")
        self.assertEqual(requested, ["/works/OL2W/editions.json", "/works/OL3W/editions.json"])
        self.assertEqual(result["last_edition_work"], "OL3W")
        run = result["run_id"]
        silver = self.root / "silver"
        build_work_snapshot(self.root, silver, run)
        path = build_work_editions(self.root, silver, run)
        self.assertEqual(pl.read_parquet(path).rows(), [
            (run, "OL2W", "OL7M"), (run, "OL3W", "OL7M"),
        ])

    def test_next_edition_offset(self):
        self.assertEqual(next_edition_offset(0, 50, 51), 50)
        self.assertEqual(next_edition_offset(50, 7, 80), 57)
        self.assertIsNone(next_edition_offset(50, 30, 80))
        self.assertIsNone(next_edition_offset(50, 5, 52))
        self.assertIsNone(next_edition_offset(50, 0, 80))
        self.assertEqual(next_edition_offset(50, 50, None), 100)
        self.assertIsNone(next_edition_offset(0, 7, None))

    @patch("panelverse.sources.EDITION_PAGE_SIZE", 25)
    def test_unknown_total_uses_requested_page_size(self):
        self.assertEqual(next_edition_offset(25, 25, None), 50)
        self.assertIsNone(next_edition_offset(25, 24, None))

    def test_unknown_total_when_provider_exceeds_requested_limit(self):
        self.assertEqual(next_edition_offset(50, 52, None), 102)

    def test_edition_page_cap_and_cached_replay(self):
        offsets = []

        def respond(request):
            if request.url.path == "/search.json":
                return httpx.Response(200, json={"docs": [{"key": "/works/OL1W"}]})
            if request.url.path == "/sparql":
                return httpx.Response(200, json={"results": {"bindings": []}})
            offset = int(request.url.params["offset"])
            offsets.append(offset)
            entries = [{"key": "/books/OL5M"}, {}] if offset == 0 else [{"key": "/books/OL6M"}]
            return httpx.Response(200, json={"size": 100, "entries": entries})

        with httpx.Client(transport=httpx.MockTransport(respond)) as client:
            for _ in range(2):
                run = ingest(client, ["Example"], 1, self.root,
                             edition_sample=True, edition_pages=2)["run_id"]
        self.assertEqual(offsets, [0, 2])
        silver = self.root / "silver"
        build_work_snapshot(self.root, silver, run)
        path = build_work_editions(self.root, silver, run)
        self.assertEqual(pl.read_parquet(path)["edition_id"].to_list(), ["OL5M", "OL6M"])

    def test_edition_keys(self):
        self.assertEqual(edition_id_from_key("/books/OL123M"), "OL123M")
        for key in (None, 42, "", "OL123M", "/works/OL123M", "/books/OL123W",
                    "/books/OLM", "/books/OL１２M", "/books/OL123M/extra"):
            with self.subTest(key=key):
                self.assertIsNone(edition_id_from_key(key))

    def test_rejects_malformed_edition_ids_containing_digits(self):
        for key in ("/books/123M", "/books/OL12X3M", "/books/OL1/OL2M"):
            with self.subTest(key=key):
                self.assertIsNone(edition_id_from_key(key))

    def test_rejects_non_string_that_looks_like_a_key(self):
        self.assertIsNone(edition_id_from_key(Path("/books/OL123M")))

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def sample(self, entries=None):
        def respond(request):
            if request.url.path == "/search.json":
                return httpx.Response(200, json={"docs": [{"key": "/works/OL2W"},
                                                          {"key": "/works/OL1W"}]})
            if request.url.path == "/sparql":
                return httpx.Response(200, json={"results": {"bindings": []}})
            self.assertEqual(request.url.path, "/works/OL1W/editions.json")
            return httpx.Response(200, json={"entries": entries if entries is not None else [
                {"key": "/books/OL5M"}, {"key": "/books/OL5M"}, {"key": "/books/OL6M"},
                {"key": "/works/OL1W"}, {},
            ]})

        with httpx.Client(transport=httpx.MockTransport(respond)) as client:
            return ingest(client, ["Example"], 1, self.root, edition_sample=True)["run_id"]

    def test_cached_sample_preserves_raw_count(self):
        self.sample()
        run = self.sample()
        event = json.loads((self.root / "manifest.jsonl").read_text().splitlines()[-1])
        self.assertEqual((event["run_id"], event["source"], event["status"], event["record_count"]),
                         (run, "open_library_editions", "cached", 5))

    def test_isbn13_checksum(self):
        self.assertTrue(isbn13_checksum_valid("9780306406157"))
        self.assertFalse(isbn13_checksum_valid("9780306406158"))
        self.assertTrue(isbn13_checksum_valid("9780306406140"))
        self.assertFalse(isbn13_checksum_valid("9780306406147"))

    def test_isbn10_checksum(self):
        self.assertTrue(isbn10_checksum_valid("0306406152"))
        self.assertFalse(isbn10_checksum_valid("0306406153"))
        self.assertTrue(isbn10_checksum_valid("080442957X"))
        self.assertFalse(isbn10_checksum_valid("030640615X"))
        self.assertTrue(isbn10_checksum_valid("0140328726"))
        self.assertTrue(isbn10_checksum_valid("0306406160"))

    def test_edition_isbn10_rebuild(self):
        run = self.sample([
            {"key": "/books/OL5M", "isbn_10": ["0-8044-2957-x", "080442957X", "0306406153"]},
            {"key": "/books/OL6M", "isbn_10": ["0 306 40615 2", "X306406152", None]},
        ])
        silver = self.root / "silver"
        build_work_snapshot(self.root, silver, run)
        build_work_editions(self.root, silver, run)
        for _ in range(2):
            path = build_edition_isbn10(self.root, silver, run)
            self.assertEqual(path, silver / "edition_isbn10" / f"run_id={run}" / "part.parquet")
            frame = pl.read_parquet(path)
            self.assertEqual(frame.columns, ["run_id", "edition_id", "isbn_10"])
            self.assertEqual(frame.rows(), [
                (run, "OL5M", "080442957X"), (run, "OL6M", "0306406152"),
            ])

    def test_isbn13_detects_swapped_six_and_four(self):
        # Swap 6 and 4 in 9780306406157 without changing the check digit.
        self.assertFalse(isbn13_checksum_valid("9780304606157"))

    def test_edition_isbn13_rebuild(self):
        run = self.sample([
            {"key": "/books/OL5M", "isbn_13": ["978-0-306-40615-7", "9780306406158", None]},
            {"key": "/books/OL5M", "isbn_13": ["978 0306406157", "9780306406140"]},
            {"key": "/books/OL6M", "isbn_13": "9780306406157"},
            {"key": "/works/OL1W", "isbn_13": ["9780306406157"]},
        ])
        silver = self.root / "silver"
        build_work_snapshot(self.root, silver, run)
        build_work_editions(self.root, silver, run)
        for _ in range(2):
            path = build_edition_isbn13(self.root, silver, run)
            self.assertEqual(pl.read_parquet(path).rows(), [
                (run, "OL5M", "9780306406157"), (run, "OL5M", "9780306406140"),
            ])

    def test_inspect_distinct_editions(self):
        run = self.sample()
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(inspect(self.root, run), 0)
        self.assertIn("2 distinct editions on page", output.getvalue())
        self.assertIn("Run completion: complete", output.getvalue())
        self.assertIn("0 of 2 works", output.getvalue())

    def test_distinct_relationships_across_pages(self):
        pages = [
            ("OL1W", [{"key": "/books/OL9M"}, {}, {"key": "/works/OL3W"}]),
            ("OL2W", [{"key": "/books/OL9M"}]),
            ("OL1W", [{"key": "/books/OL9M"}, {"key": "/books/OL3M"}]),
        ]
        self.assertEqual(select_work_editions("A", iter(pages)), [
            WorkEdition("A", "OL1W", "OL9M"),
            WorkEdition("A", "OL2W", "OL9M"),
            WorkEdition("A", "OL1W", "OL3M"),
        ])
        self.assertEqual(select_work_editions("B", [("OL1W", [])]), [])

    def test_missing_key_does_not_hide_later_editions(self):
        pages = [("OL1W", [{"title": "Missing identifier"}, {"key": "/books/OL7M"}])]
        self.assertEqual(select_work_editions("A", pages), [WorkEdition("A", "OL1W", "OL7M")])

    def test_cached_editions_rebuild(self):
        self.sample()
        run = self.sample()
        silver = self.root / "silver"
        build_work_snapshot(self.root, silver, run)
        for _ in range(2):
            path = build_work_editions(self.root, silver, run)
            self.assertEqual(path, silver / "work_edition" / f"run_id={run}" / "part.parquet")
            self.assertEqual(pl.read_parquet(path).rows(), [
                (run, "OL1W", "OL5M"), (run, "OL1W", "OL6M"),
            ])
