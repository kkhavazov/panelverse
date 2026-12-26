"""Report Wikidata coverage for one run of the Silver catalog."""
import argparse
import json
from pathlib import Path

import duckdb


def report_coverage(silver_root: Path, run_id: str) -> dict:
    """Execute the coverage model against exactly two same-run Silver partitions."""
    if not run_id or Path(run_id).name != run_id or run_id == "..":
        raise ValueError("Run ID must be a single path component")
    query = Path(__file__).with_name("coverage.sql").read_text(encoding="utf-8")
    with duckdb.connect(":memory:") as db:
        for dataset in ("work_snapshot", "work_item_link"):
            path = silver_root / dataset / f"run_id={run_id}" / "part.parquet"
            if not path.is_file():
                raise FileNotFoundError(f"Build Silver {dataset} for run {run_id} first")
            db.read_parquet(str(path), hive_partitioning=False).create_view(dataset)
            if db.execute(
                f"SELECT 1 FROM {dataset} WHERE run_id IS DISTINCT FROM ? LIMIT 1",
                [run_id],
            ).fetchone():
                raise ValueError(f"Unexpected run ID in {dataset}")

        result = db.execute(query)
        columns = [column[0] for column in result.description]
        rows = result.fetchmany(2)
        if columns != ["total_works", "linked_works", "coverage"] or len(rows) != 1:
            raise ValueError("Expected one row: total_works, linked_works, coverage")
        total, linked, coverage = rows[0]
        return {
            "run_id": run_id,
            "total_works": total,
            "linked_works": linked,
            "coverage": None if coverage is None else float(coverage),
        }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(report_coverage(Path("data/silver"), args.run_id), allow_nan=False))
    except (OSError, ValueError, duckdb.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
