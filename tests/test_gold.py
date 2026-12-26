import tempfile
import unittest
from pathlib import Path

import polars as pl

from panelverse.gold import report_coverage


class Coverage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def write_run(self, run_id, works, links):
        snapshot = pl.DataFrame(
            [(run_id, work) for work in works],
            schema={"run_id": pl.String, "work_id": pl.String}, orient="row",
        )
        items = pl.DataFrame(
            [(run_id, work, item) for work, item in links],
            schema={"run_id": pl.String, "work_id": pl.String, "item_uri": pl.String},
            orient="row",
        )
        for name, frame in (("work_snapshot", snapshot), ("work_item_link", items)):
            folder = self.root / name / f"run_id={run_id}"
            folder.mkdir(parents=True)
            frame.write_parquet(folder / "part.parquet")

    def test_multiple_items_count_as_one_linked_work(self):
        self.write_run("A", ["OL1W", "OL2W"], [("OL1W", "Q1"), ("OL1W", "Q2")])
        self.write_run("B", ["OL2W"], [("OL2W", "Q3")])
        self.assertEqual(report_coverage(self.root, "A"), {
            "run_id": "A", "total_works": 2, "linked_works": 1, "coverage": 0.5,
        })

    def test_fully_linked_work_with_two_items(self):
        self.write_run("A", ["OL1W"], [("OL1W", "Q1"), ("OL1W", "Q2")])
        self.assertEqual(report_coverage(self.root, "A"), {
            "run_id": "A", "total_works": 1, "linked_works": 1, "coverage": 1.0,
        })

    def test_works_without_links(self):
        self.write_run("A", ["OL1W"], [])
        self.assertEqual(report_coverage(self.root, "A"), {
            "run_id": "A", "total_works": 1, "linked_works": 0, "coverage": 0.0,
        })

    def test_empty_snapshot(self):
        self.write_run("A", [], [])
        self.assertEqual(report_coverage(self.root, "A"), {
            "run_id": "A", "total_works": 0, "linked_works": 0, "coverage": None,
        })

    def test_missing_partition_is_not_empty_coverage(self):
        with self.assertRaisesRegex(FileNotFoundError, "work_snapshot"):
            report_coverage(self.root, "missing")
