import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import duckdb
import polars as pl


class CoverageMart(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        root = Path(tmp.name)
        cls.db = root / "fixture.duckdb"
        cls.target = root / "target"
        for dataset, columns in {
            "work_snapshot": {"work_id": ["OL1W", "OL2W"]},
            "work_item_link": {"work_id": ["OL1W", "OL1W"], "item_uri": ["Q1", "Q2"]},
        }.items():
            folder = root / dataset / "run_id=A"
            folder.mkdir(parents=True)
            pl.DataFrame({"run_id": ["A", "A"], **columns}).write_parquet(folder / "part.parquet")

        def dbt(command, fixture=root):
            return subprocess.run(
                [str(Path(sys.executable).with_name("dbt")), command, "--profiles-dir", ".",
                 "--vars", '{"run_id":"A"}', "--no-use-colors"],
                cwd=Path(__file__).resolve().parents[1],
                env={**os.environ, "PANELVERSE_DB": str(fixture / "fixture.duckdb"),
                     "PANELVERSE_SILVER": str(fixture),
                     "DBT_TARGET_PATH": str(fixture / "target"), "DBT_LOG_PATH": str(fixture / "logs"),
                     "DBT_SEND_ANONYMOUS_USAGE_STATS": "false"},
                capture_output=True, text=True, timeout=90,
            )

        cls.dbt = staticmethod(dbt)
        cls.checks = dbt("build")

    def test_orphan_blocks_coverage_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for dataset, columns in {
                "work_snapshot": {"work_id": ["OL1W"]},
                "work_item_link": {"work_id": ["OL9W"], "item_uri": ["Q9"]},
            }.items():
                folder = root / dataset / "run_id=A"
                folder.mkdir(parents=True)
                pl.DataFrame({"run_id": ["A"], **columns}).write_parquet(folder / "part.parquet")
            build = self.dbt("build", root)
            self.assertEqual(build.returncode, 1, build.stdout + build.stderr)
            results = json.loads((root / "target/run_results.json").read_text())["results"]
            status = {row["unique_id"]: row["status"] for row in results}
            self.assertEqual(status["test.panelverse.orphan_work_links"], "fail")
            self.assertEqual(status["model.panelverse.run_coverage"], "skipped")

    def test_coverage_model(self):
        with duckdb.connect(str(self.db), read_only=True) as db:
            self.assertEqual(db.execute("select * from run_coverage").fetchall(),
                             [("A", 2, 1, 0.5)])

    def test_valid_links_pass_dbt_checks(self):
        self.assertEqual(self.checks.returncode, 0, self.checks.stdout + self.checks.stderr)

    def test_coverage_metric_documentation(self):
        nodes = json.loads((self.target / "manifest.json").read_text())["nodes"]
        report = nodes["model.panelverse.run_coverage"]
        self.assertIn("model.panelverse.coverage", report["depends_on"]["nodes"])
        self.assertTrue(report["columns"]["coverage"]["description"].strip(),
                        "Document run_coverage.coverage in analytics/models/schema.yml")

    def test_orphan_links_include_wrong_run_and_missing_work(self):
        sql = next(self.target.rglob("compiled/**/orphan_work_links.sql")).read_text()
        with duckdb.connect(str(self.db)) as db:
            db.execute("begin")
            try:
                db.execute("""create or replace view work_item_link as
                    select * from (values ('A','OL1W','Q1'), ('A','OL9W','Q2'),
                                          ('B','OL1W','Q3'), ('A','OL9W','Q4'))
                    as links(run_id, work_id, item_uri)""")
                result = db.execute(sql)
                self.assertCountEqual(result.fetchall(), [
                    ("A", "OL9W", "Q2"), ("B", "OL1W", "Q3"), ("A", "OL9W", "Q4"),
                ])
                self.assertEqual([column[0] for column in result.description],
                                 ["run_id", "work_id", "item_uri"])
            finally:
                db.execute("rollback")
