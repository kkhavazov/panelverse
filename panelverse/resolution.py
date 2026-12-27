"""Find candidate works by title in one Silver snapshot."""
import argparse
from collections.abc import Iterable
import json
from pathlib import Path
import re

import polars as pl

from .silver import _dataset_path


def title_search_key(title: str | None) -> str | None:
    """Return a comparison key without changing the display title."""
    import unicodedata
    if title is None:
        return None
    
    new_title = unicodedata.normalize("NFKC",title).casefold()
    new_title = " ".join(new_title.split())
    if new_title.isspace() or new_title == "":
        return None
    return new_title


def _read_snapshot(silver_root: Path, run_id: str) -> pl.DataFrame:
    path = _dataset_path(silver_root, run_id, "work_snapshot")
    snapshot = pl.read_parquet(path, columns=["run_id", "work_id", "normalized_title"],
                               hive_partitioning=False)
    if any(value != run_id for value in snapshot["run_id"]):
        raise ValueError("Unexpected run ID in work_snapshot")
    return snapshot


def find_work_candidates(silver_root: Path, run_id: str, title: str) -> list[dict]:
    """Return all same-key works for review, without using provider ID links."""
    snapshot = _read_snapshot(silver_root, run_id)
    key = title_search_key(title)
    if key is None:
        return []
    return [
        row for row in snapshot.iter_rows(named=True)
        if title_search_key(row["normalized_title"]) == key
    ]


def build_title_index(rows: Iterable[dict]) -> dict[str, list[dict]]:
    """Group a single snapshot's work rows by searchable title."""
    result = {}
    for row in rows:
        search_key = title_search_key(row["normalized_title"])
        if search_key is None:
            continue
        if search_key not in result.keys():
            result[search_key] = [row]
        else:
            result[search_key].append(row)
    return result


def find_candidate_batches(silver_root: Path, run_id: str, titles: list[str]) -> list[dict]:
    """Search one index for multiple titles, preserving query order and misses."""
    snapshot = _read_snapshot(silver_root, run_id)
    index = build_title_index(snapshot.iter_rows(named=True))
    results = []
    for title in titles:
        key = title_search_key(title)
        candidates = index.get(key, []) if key is not None else []
        results.append({"title": title, "candidates": candidates})
    return results


def candidate_recall(
    expected: set[tuple[str, str]], retrieved: set[tuple[str, str]],
) -> float | None:
    """Measure retrieval of labeled (query_id, work_id) pairs."""
    if len(expected) == 0:
        return None
    if len(retrieved) == 0:
        return 0.0
    return len(retrieved&expected)/len(expected)

def _read_labels(labels: Path, run_id: str) -> tuple[dict[str, str], set[tuple[str, str]]]:
    queries = {}
    expected = set()
    with labels.open(encoding="utf-8") as source:
        for number, line in enumerate(source, 1):
            row = json.loads(line)
            if not isinstance(row, dict) or row.get("run_id") != run_id:
                raise ValueError(f"Expected labels for run {run_id} on line {number}")
            if not all(isinstance(row.get(k), str) and row[k].strip()
                       for k in ("query_id", "title", "work_id")):
                raise ValueError(f"Invalid label on line {number}")
            query = row["query_id"]
            if queries.setdefault(query, row["title"]) != row["title"]:
                raise ValueError(f"Conflicting titles for query on line {number}")
            expected.add((query, row["work_id"]))

    return queries, expected


def _candidate_pairs(queries: Iterable[str], batches: list[dict]) -> set[tuple[str, str]]:
    return {
        (query, work["work_id"])
        for query, batch in zip(queries, batches, strict=True)
        for work in batch["candidates"]
    }


def evaluate_title_search(silver_root: Path, run_id: str, labels: Path) -> dict:
    """Evaluate independent query titles against a selected snapshot."""
    queries, expected = _read_labels(labels, run_id)
    batches = find_candidate_batches(silver_root, run_id, list(queries.values()))
    retrieved = _candidate_pairs(queries, batches)
    return {
        "run_id": run_id, "queries": len(queries), "expected_pairs": len(expected),
        "retrieved_pairs": len(retrieved), "recall": candidate_recall(expected, retrieved),
    }


def alias_candidates(
    titles: Iterable[str], index: dict[str, list[dict]],
) -> list[dict]:
    """Return distinct candidate works for one item's labels and aliases."""
    res = [set(),[],set()]
    for title in titles:
        search_key = title_search_key(title)
        if search_key in index and search_key not in res[2]:
            for work in index[search_key]:
               if work["work_id"] not in res[0]:
                res[0].add(work["work_id"])
                res[2].add(search_key)
                res[1].append(work)
    return res[1]

def _item_titles(item: dict) -> Iterable[str]:
    labels = item.get("labels")
    if isinstance(labels, dict):
        for label in labels.values():
            if isinstance(label, dict) and isinstance(label.get("value"), str):
                yield label["value"]
    aliases = item.get("aliases")
    if isinstance(aliases, dict):
        for group in aliases.values():
            if isinstance(group, list):
                for alias in group:
                    if isinstance(alias, dict) and isinstance(alias.get("value"), str):
                        yield alias["value"]


def search_wikidata_items(silver_root: Path, run_id: str, items: Path) -> list[dict]:
    """Retrieve candidate works for a curated JSONL sample without reading claims."""
    snapshot = _read_snapshot(silver_root, run_id)
    index = build_title_index(snapshot.iter_rows(named=True))
    results = []
    with items.open(encoding="utf-8") as source:
        for number, line in enumerate(source, 1):
            item = json.loads(line)
            qid = item.get("id") if isinstance(item, dict) else None
            if not isinstance(qid, str) or not re.fullmatch(r"Q[1-9][0-9]*", qid):
                raise ValueError(f"Invalid Wikidata item on line {number}")
            candidates = alias_candidates(_item_titles(item), index)
            results.append({"query_id": qid, "candidates": candidates})
    return results


def retrieval_changes(
    expected: set[tuple[str, str]],
    baseline: set[tuple[str, str]],
    aliases: set[tuple[str, str]],
) -> dict[str, int]:
    """Count labeled pairs recovered and lost when switching retrieval methods."""
    result = {
                "recovered_pairs": len((expected-baseline)&aliases),
                "lost_pairs": len((expected-aliases)&baseline),
            }
    return result


def candidate_workload(query_ids: set[str], pairs: set[tuple[str, str]]) -> dict[str, int]:
    """Count queries with zero, one or multiple distinct candidate works."""
    from collections import Counter
    counts = Counter(query for query, id in pairs)
    result = {"zero": 0, "one": 0, "multiple":0}
    for id in query_ids:
        if counts[id] == 0:
            result["zero"] += 1
        elif counts[id] == 1:
            result["one"] += 1
        else:
            result["multiple"] += 1
    return result


def compare_retrieval(
    silver_root: Path, run_id: str, labels: Path, items: Path, *, workload: bool = False,
) -> dict:
    """Evaluate both methods on the same labeled query IDs and snapshot."""
    queries, expected = _read_labels(labels, run_id)
    batches = find_candidate_batches(silver_root, run_id, list(queries.values()))
    baseline = _candidate_pairs(queries, batches)
    item_batches = search_wikidata_items(silver_root, run_id, items)
    ids = [batch["query_id"] for batch in item_batches]
    if len(ids) != len(queries) or set(ids) != set(queries):
        raise ValueError("Expected exactly one Wikidata item per labeled query ID")
    aliases = _candidate_pairs(ids, item_batches)
    report = {
        "run_id": run_id, "queries": len(queries), "expected_pairs": len(expected),
        "baseline_recall": candidate_recall(expected, baseline),
        "alias_recall": candidate_recall(expected, aliases),
        **retrieval_changes(expected, baseline, aliases),
    }
    if workload:
        query_ids = set(queries)
        report["workload"] = {
            "baseline": candidate_workload(query_ids, baseline),
            "aliases": candidate_workload(query_ids, aliases),
        }
    return report


def token_similarity(left: set[str], right: set[str]) -> float | None:
    """Score two title token sets using Jaccard similarity."""
    union = left|right
    diff = left&right
    if len(union) == 0:
        return None
    return len(diff)/len(union)

def _title_tokens(title: str | None) -> set[str]:
    return set(re.findall(r"\w+", title_search_key(title) or ""))


def find_similar_titles(silver_root: Path, run_id: str, title: str) -> list[dict]:
    """Rank overlapping snapshot titles for review without deciding identity."""
    snapshot = _read_snapshot(silver_root, run_id)
    query = _title_tokens(title)
    if not query:
        return []
    candidates = []
    for row in snapshot.iter_rows(named=True):
        tokens = _title_tokens(row["normalized_title"])
        if query.isdisjoint(tokens):
            continue
        score = token_similarity(query, tokens)
        candidates.append({**row, "similarity": score})
    return sorted(candidates, key=lambda row: (-row["similarity"], row["work_id"]))


def volume_from_key(key: str | None) -> int | None:
    """Read an explicit trailing volume number from a normalized title key."""
    # TODO(learner) PV-302: Extract a supported volume suffix; leave unknowns as None.
    raise NotImplementedError("PV-302: implement volume_from_key")


def volume_evidence(title: str, candidates: list[dict]) -> list[dict]:
    """Annotate ranked works for review without changing their order or scores."""
    query_volume = volume_from_key(title_search_key(title))
    rows = []
    for candidate in candidates:
        volume = volume_from_key(title_search_key(candidate["normalized_title"]))
        conflict = None if query_volume is None or volume is None else query_volume != volume
        rows.append({**candidate, "query_volume": query_volume, "candidate_volume": volume,
                     "volume_conflict": conflict})
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--title", action="append", help="Repeat to search using one index")
    mode.add_argument("--similar-title", help="Rank candidate works by title token overlap")
    mode.add_argument("--labels", type=Path, help="Evaluate candidate recall from JSONL labels")
    mode.add_argument("--wikidata-items", type=Path, help="Search a curated JSONL sample of work items")
    parser.add_argument("--compare-items", type=Path, help="Compare Wikidata aliases with --labels")
    parser.add_argument("--workload", action="store_true", help="Include candidate counts by query group")
    parser.add_argument("--check-volumes", action="store_true",
                        help="Show explicit volume conflicts with --similar-title")
    args = parser.parse_args()
    if args.check_volumes and args.similar_title is None:
        parser.error("--check-volumes requires --similar-title")
    if args.compare_items is not None and args.labels is None:
        parser.error("--compare-items requires --labels")
    if args.workload and args.compare_items is None:
        parser.error("--workload requires --compare-items")
    try:
        if args.similar_title is not None:
            rows = find_similar_titles(Path("data/silver"), args.run_id, args.similar_title)
            if args.check_volumes:
                rows = volume_evidence(args.similar_title, rows)
        elif args.compare_items is not None:
            rows = compare_retrieval(Path("data/silver"), args.run_id, args.labels, args.compare_items,
                                     workload=args.workload)
        elif args.wikidata_items is not None:
            rows = search_wikidata_items(Path("data/silver"), args.run_id, args.wikidata_items)
        elif args.labels is not None:
            rows = evaluate_title_search(Path("data/silver"), args.run_id, args.labels)
        elif len(args.title) == 1:
            rows = find_work_candidates(Path("data/silver"), args.run_id, args.title[0])
        else:
            rows = find_candidate_batches(Path("data/silver"), args.run_id, args.title)
    except (OSError, ValueError, NotImplementedError, pl.exceptions.PolarsError) as exc:
        parser.error(str(exc))
    print(json.dumps(rows, ensure_ascii=False))


if __name__ == "__main__":
    main()
