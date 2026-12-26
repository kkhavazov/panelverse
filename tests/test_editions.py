import json
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

import httpx
import polars as pl

from panelverse.__main__ import ingest
from panelverse.inspect_run import inspect
from panelverse.silver import WorkEdition, build_work_editions, build_work_snapshot, select_work_editions
from panelverse.sources import edition_id_from_key


class Editions(unittest.TestCase):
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

    def sample(self):
        def respond(request):
            if request.url.path == "/search.json":
                return httpx.Response(200, json={"docs": [{"key": "/works/OL2W"},
                                                          {"key": "/works/OL1W"}]})
            if request.url.path == "/sparql":
                return httpx.Response(200, json={"results": {"bindings": []}})
            self.assertEqual(request.url.path, "/works/OL1W/editions.json")
            return httpx.Response(200, json={"entries": [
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
