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
from panelverse.bronze import Bronze
from panelverse.gold import report_coverage
from panelverse.inspect_run import inspect
from panelverse.silver import (
    build_item_authors,
    build_work_hit_lineage,
    build_work_item_links,
    build_work_snapshot,
    read_work_hits,
)
from panelverse.sources import SEARCH, wikidata


class Pipeline(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.calls = []
        self.client = httpx.Client(transport=httpx.MockTransport(self.respond), trust_env=False)
        self.addCleanup(self.client.close)
        self.sleep = self.enterContext(patch("panelverse.bronze.time.sleep"))

    def respond(self, request):
        self.calls.append(request)
        if request.url.host == "openlibrary.org":
            page = request.url.params["page"]
            return httpx.Response(200, json={"numFound": 51, "docs": [
                {"key": f"/works/OL{page}W"}, {"key": "/works/OL1W"}, {"key": "/works/OL9M"}]})
        return httpx.Response(200, json={"results": {"bindings": [
            {"ol": {"value": "OL1W"}, "item": {"value": "http://www.wikidata.org/entity/Q1"}}]}})

    def test_paging_and_join(self):
        result = ingest(self.client, ["Example"], 3, self.root)
        self.assertEqual((result["unique_works"], result["linked_works"]), (2, 1))
        self.assertEqual(len(self.calls), 3)
        self.assertIn('VALUES ?ol { "OL1W" "OL2W" }', self.calls[-1].url.params["query"])

    def test_cache_and_refresh(self):
        for refresh in (False, False, True):
            ingest(self.client, ["Example"], 1, self.root, refresh)
        self.assertEqual(len(self.calls), 4)
        self.assertEqual(len(list(self.root.glob("source=*/ingestion_date=*/*.json"))), 2)
        events = (self.root / "manifest.jsonl").read_text().splitlines()
        self.assertEqual([json.loads(e)["status"] for e in events],
                         ["saved"]*2 + ["cached"]*2 + ["unchanged"]*2)

    def test_inspector_lists_runs_and_audits_latest_cached_run(self):
        first = ingest(self.client, ["Example"], 1, self.root)
        latest = ingest(self.client, ["Example"], 1, self.root)

        with redirect_stdout(StringIO()) as listed:
            self.assertEqual(inspect(self.root, list_runs=True), 0)
        self.assertEqual(listed.getvalue().splitlines(), [
            f"{first['run_id']} 2 requests",
            f"{latest['run_id']} 2 requests",
        ])

        with redirect_stdout(StringIO()) as audited:
            self.assertEqual(inspect(self.root), 0)
        self.assertIn(f"{latest['run_id']} {{'cached': 2}}",
                      audited.getvalue().splitlines())
        self.assertIn("1 of 1 works have Wikidata links",
                      audited.getvalue().splitlines())
        with redirect_stdout(StringIO()) as explicit:
            self.assertEqual(inspect(self.root, run_id=latest["run_id"]), 0)
        self.assertEqual(audited.getvalue(), explicit.getvalue())
        self.assertEqual(len(self.calls), 2)

    def test_completion_record_for_cached_run(self):
        first = ingest(self.client, ["Example"], 1, self.root)
        cached = ingest(self.client, ["Example"], 1, self.root)

        for result in (first, cached):
            run_id = result["run_id"]
            record = self.root / "runs" / f"{run_id}.json"
            self.assertEqual(json.loads(record.read_text(encoding="utf-8")), {
                "run_id": run_id,
                "request_count": 2,
            })
        self.assertEqual(len(self.calls), 2)

    def test_completion_record_counts_failed_requests(self):
        with patch.object(Bronze, "request", return_value=b'{"error":"missing docs"}'):
            result = ingest(self.client, ["Example"], 1, self.root)

        self.assertEqual(result["errors"], 1)
        run_id = result["run_id"]
        record = self.root / "runs" / f"{run_id}.json"
        self.assertEqual(json.loads(record.read_text(encoding="utf-8")), {
            "run_id": run_id,
            "request_count": 1,
        })
        with redirect_stdout(StringIO()) as audited:
            self.assertEqual(inspect(self.root, run_id=run_id), 1)
        self.assertIn("Run completion: complete", audited.getvalue())

    def test_completion_record_absent_after_interruption(self):
        with patch("panelverse.__main__.wikidata", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                ingest(self.client, ["Example"], 1, self.root)

        events = (self.root / "manifest.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(events), 1)
        run_id = json.loads(events[0])["run_id"]
        self.assertFalse((self.root / "runs" / f"{run_id}.json").exists())
        with self.assertRaisesRegex(ValueError, "completion: unconfirmed"):
            list(read_work_hits(self.root, run_id))

    def test_silver_stages_cached_hits_with_lineage(self):
        ingest(self.client, ["Example"], 2, self.root)
        cached = ingest(self.client, ["Example"], 2, self.root)

        hits = list(read_work_hits(self.root, cached["run_id"]))

        self.assertEqual([hit.work_id for hit in hits], ["OL1W", "OL1W", "OL2W", "OL1W"])
        self.assertEqual([hit.row_index for hit in hits], [0, 1, 0, 1])
        self.assertEqual({hit.run_id for hit in hits}, {cached["run_id"]})
        self.assertEqual(len({hit.request_key for hit in hits}), 2)
        self.assertEqual(len({hit.file_path for hit in hits}), 2)
        self.assertTrue(all(hit.original_title is None and hit.normalized_title is None
                            for hit in hits))

    def test_silver_snapshot_rebuilds_the_same_parquet_partition(self):
        bronze_root = self.root / "bronze"
        silver_root = self.root / "silver"
        ingest(self.client, ["Example"], 2, bronze_root)
        cached = ingest(self.client, ["Example"], 2, bronze_root)
        run_id = cached["run_id"]

        path = build_work_snapshot(bronze_root, silver_root, run_id)
        first = pl.read_parquet(path)
        self.assertEqual(first["work_id"].to_list(), ["OL1W", "OL2W"])
        self.assertEqual(first["run_id"].to_list(), [run_id, run_id])
        self.assertEqual(first["normalized_title"].to_list(), [None, None])
        self.assertEqual(first.schema["normalized_title"], pl.String)

        self.assertEqual(build_work_snapshot(bronze_root, silver_root, run_id), path)
        self.assertEqual(list(silver_root.rglob("*.parquet")), [path])
        self.assertTrue(pl.read_parquet(path).equals(first))

    def test_silver_lineage_rebuild_keeps_distinct_cached_evidence(self):
        bronze_root = self.root / "bronze"
        silver_root = self.root / "silver"
        ingest(self.client, ["Example"], 2, bronze_root)
        cached = ingest(self.client, ["Example", "Example"], 2, bronze_root)
        run_id = cached["run_id"]
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(len(list(read_work_hits(bronze_root, run_id))), 8)

        path = build_work_hit_lineage(bronze_root, silver_root, run_id)
        self.assertEqual(path, silver_root / "work_hit_lineage" / f"run_id={run_id}" / "part.parquet")
        evidence = pl.read_parquet(path)
        self.assertEqual(evidence["work_id"].to_list(), ["OL1W", "OL1W", "OL2W", "OL1W"])
        self.assertEqual(evidence["row_index"].to_list(), [0, 1, 0, 1])
        self.assertEqual(evidence["run_id"].unique().to_list(), [run_id])
        self.assertEqual(evidence["file_path"].n_unique(), 2)
        self.assertEqual(evidence["request_key"].n_unique(), 2)

        self.assertEqual(build_work_hit_lineage(bronze_root, silver_root, run_id), path)
        self.assertEqual(list(silver_root.rglob("*.parquet")), [path])
        self.assertTrue(pl.read_parquet(path).equals(evidence))

    def _cached_relationship_run(self):
        bronze_root = self.root / "bronze"
        silver_root = self.root / "silver"
        q1 = "http://www.wikidata.org/entity/Q1"
        q2 = "http://www.wikidata.org/entity/Q2"

        def respond(request):
            if request.url.host == "openlibrary.org":
                return self.respond(request)
            self.calls.append(request)
            return httpx.Response(200, json={"results": {"bindings": [
                {"ol": {"value": "OL1W"}, "item": {"value": q1},
                 "author": {"value": "http://www.wikidata.org/entity/Q10"}},
                {"ol": {"value": "OL1W"}, "item": {"value": q1},
                 "author": {"value": "http://www.wikidata.org/entity/Q11"}},
                {"ol": {"value": "OL1W"}, "item": {"value": q2}},
                {"ol": {"value": "OL9W"}, "item": {"value": q1}},
            ]}})

        with httpx.Client(transport=httpx.MockTransport(respond), trust_env=False) as client:
            ingest(client, ["Example"], 2, bronze_root)
            run_id = ingest(client, ["Example"], 2, bronze_root)["run_id"]
        self.assertEqual(len(self.calls), 3)

        build_work_snapshot(bronze_root, silver_root, run_id)
        return bronze_root, silver_root, run_id, q1, q2

    def test_silver_work_item_links_use_cached_bindings_and_snapshot(self):
        bronze_root, silver_root, run_id, q1, q2 = self._cached_relationship_run()
        path = build_work_item_links(bronze_root, silver_root, run_id)
        expected = [(run_id, "OL1W", q1), (run_id, "OL1W", q2)]
        self.assertEqual(pl.read_parquet(path).rows(), expected)
        self.assertEqual(build_work_item_links(bronze_root, silver_root, run_id), path)
        self.assertEqual(pl.read_parquet(path).rows(), expected)

    def test_silver_item_authors_rebuild_from_cached_bindings(self):
        bronze_root, silver_root, run_id, q1, _ = self._cached_relationship_run()
        build_work_item_links(bronze_root, silver_root, run_id)
        path = build_item_authors(bronze_root, silver_root, run_id)
        expected = [
            (run_id, q1, "http://www.wikidata.org/entity/Q10"),
            (run_id, q1, "http://www.wikidata.org/entity/Q11"),
        ]
        self.assertEqual(pl.read_parquet(path).rows(), expected)
        self.assertEqual(build_item_authors(bronze_root, silver_root, run_id), path)
        self.assertEqual(pl.read_parquet(path).rows(), expected)

    def test_gold_coverage_after_cached_silver_build(self):
        bronze_root, silver_root, run_id, _, _ = self._cached_relationship_run()
        build_work_item_links(bronze_root, silver_root, run_id)
        build_item_authors(bronze_root, silver_root, run_id)
        self.assertEqual(report_coverage(silver_root, run_id), {
            "run_id": run_id, "total_works": 2, "linked_works": 1, "coverage": 0.5,
        })

    def test_versions(self):
        for count in (1, 2):
            bronze = Bronze(self.client, self.root, True)
            with patch.object(bronze, "request", return_value=json.dumps(
                    {"docs": [], "numFound": count}).encode()):
                bronze.fetch("open_library", SEARCH, {})
        self.assertEqual(len(list(self.root.rglob("*.json"))), 2)

    def test_invalid_payload(self):
        bronze = Bronze(self.client, self.root)
        with patch.object(bronze, "request", return_value=b'{"error":"missing docs"}'):
            self.assertIsNone(bronze.fetch("open_library", SEARCH, {}))
        self.assertEqual(bronze.errors, 1)
        self.assertIn("failed", bronze.manifest.read_text())

    def test_throttle(self):
        replies = iter([httpx.Response(429, headers={"Retry-After": "9"}),
                        httpx.Response(200, json={"docs": []})])
        with httpx.Client(transport=httpx.MockTransport(lambda req: next(replies)),
                          trust_env=False) as client:
            bronze = Bronze(client, self.root)
            self.assertEqual(bronze.fetch("open_library", SEARCH, {}), {"docs": []})
            self.sleep.assert_any_call(9)

    def test_batch_size(self):
        list(wikidata(Bronze(self.client, self.root).fetch, [f"OL{i}W" for i in range(1, 27)]))
        self.assertEqual(len(self.calls), 2)
