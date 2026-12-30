"""Find candidate works by title in one Silver snapshot."""
import argparse
from collections.abc import Callable, Iterable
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
    if key is None:
        return None

    match = re.search(r"\b(?:vol|volume|vol\.)\s+([0-9]+)$", key)
    return int(match.group(1)) if match else None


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


def review_reason(exact_title: bool, volume_conflict: bool | None) -> str:
    """Choose a review reason using title and volume evidence."""
    if volume_conflict:
        return "volume_conflict"
    if exact_title:
        return "exact_title"
    if volume_conflict is None:
        return "partial_title"
    return "same_volume"


def rank_for_review(title: str, candidates: list[dict]) -> list[dict]:
    """Group candidates by rule priority while retaining similarity order within groups."""
    priority = {"volume_conflict": 0, "exact_title": 1, "same_volume": 2, "partial_title": 3}
    key = title_search_key(title)
    rows = []
    for row in volume_evidence(title, candidates):
        exact = key is not None and key == title_search_key(row["normalized_title"])
        reason = review_reason(exact, row["volume_conflict"])
        if reason not in priority:
            raise ValueError(f"Unknown review reason: {reason}")
        rows.append({**row, "review_reason": reason})
    return sorted(rows, key=lambda row: priority[row["review_reason"]])


def work_pair_decision(exact_title: bool, shared_author: bool, volume_conflict: bool | None) -> str:
    """Propose a work-level decision for a labeled evaluation pair."""
    if volume_conflict:
            return "different"
    if exact_title and shared_author:
        return "same_work"

    return "review"

def _pair_features(record: dict) -> tuple[bool, bool, bool | None]:
    def read_side(side: str) -> tuple[str | None, set[str]]:
        work = record.get(side)
        if not isinstance(work, dict):
            raise ValueError(f"Expected a {side} work")
        title = work.get("title")
        authors = work.get("author_ids", [])
        if title is not None and not isinstance(title, str):
            raise ValueError(f"Invalid {side} title")
        if not isinstance(authors, list) or not all(
            isinstance(value, str) and re.fullmatch(r"Q[1-9][0-9]*", value) for value in authors
        ):
            raise ValueError(f"Invalid {side} author IDs")
        return title_search_key(title), set(authors)

    left, left_authors = read_side("left")
    right, right_authors = read_side("right")
    a, b = volume_from_key(left), volume_from_key(right)
    conflict = None if a is None or b is None else a != b
    return left is not None and left == right, bool(left_authors & right_authors), conflict


DEFAULT_CONFIDENCE = 0.8


def parse_confidence_threshold(value: str) -> float:
    """Parse a CLI confidence threshold or raise ValueError for invalid settings."""
    try:
        res = float(value)
    except:
        raise ValueError()
    if res >= 0 and res <=1:
        return res
    else:
        raise ValueError()

def validate_proposal(payload: object, *, threshold: float = DEFAULT_CONFIDENCE) -> str:
    """Return a supported, confident work decision or route it to review."""
    if payload is None or type(payload) != dict:
        return "review"
    if not payload:
        return "review"
    decisions = ["same_work", "different", "review"]

    if payload.get("confidence") is None or payload.get("decision") is None:
        return "review"
    if isinstance(payload.get("confidence"),bool) or not isinstance(payload.get("confidence"),(int,float)) or payload["decision"] not in decisions:
        return "review"
    
    elif payload["confidence"] >= threshold and payload["confidence"] <= 1.0:
        return str(payload.get("decision"))
    else:
        return "review"

def _read_mock_proposals(run_id: str, path: Path) -> dict[str, object]:
    proposals = {}
    with path.open(encoding="utf-8") as source:
        for number, line in enumerate(source, 1):
            record = json.loads(line)
            if not isinstance(record, dict) or record.get("run_id") != run_id:
                raise ValueError(f"Unexpected mock run on line {number}")
            pair_id = record.get("pair_id")
            if not isinstance(pair_id, str) or not pair_id.strip() or pair_id in proposals:
                raise ValueError(f"Invalid or repeated mock pair ID on line {number}")
            proposals[pair_id] = record.get("response")
    return proposals


def _read_pair_records(run_id: str, path: Path):
    seen = set()
    allowed = {"same_work", "different", "review"}
    with path.open(encoding="utf-8") as source:
        for number, line in enumerate(source, 1):
            record = json.loads(line)
            if not isinstance(record, dict) or record.get("run_id") != run_id:
                raise ValueError(f"Expected work pair for run {run_id} on line {number}")
            pair_id = record.get("pair_id")
            if not isinstance(pair_id, str) or not pair_id.strip() or pair_id in seen:
                raise ValueError(f"Invalid or repeated pair ID on line {number}")
            seen.add(pair_id)
            label = record.get("label")
            if not isinstance(label, str) or label not in allowed:
                raise ValueError(f"Invalid work label on line {number}")
            yield number, record, _pair_features(record)


def _read_work_pairs(run_id: str, path: Path):
    for _, record, features in _read_pair_records(run_id, path):
        yield record["pair_id"], record["label"], features


def _mock_decision(payload: object, conflict: bool | None, threshold: float) -> str:
    decision = validate_proposal(payload, threshold=threshold)
    if conflict and decision == "same_work":
        return "review"
    return decision


def evaluate_work_pairs(run_id: str, path: Path, *, mock_proposals: Path | None = None,
                        include_rules: bool = False, threshold: float = DEFAULT_CONFIDENCE) -> list[dict]:
    """Replay labeled work pairs offline, keeping labels out of the decision inputs."""
    results = []
    proposals = _read_mock_proposals(run_id, mock_proposals) if mock_proposals is not None else None
    for pair_id, label, features in _read_work_pairs(run_id, path):
        if proposals is None:
            decision = work_pair_decision(*features)
        else:
            decision = _mock_decision(proposals.pop(pair_id, None), features[2], threshold)
        if decision not in ("same_work", "different", "review"):
            raise ValueError(f"Invalid work decision for pair {pair_id}")
        row = {"run_id": run_id, "pair_id": pair_id, "label": label,
               "proposed": decision, "method": "rules_v1" if proposals is None else "mock_v1"}
        if include_rules:
            row["rules_decision"] = work_pair_decision(*features)
        results.append(row)
    if proposals:
        raise ValueError("Mock proposals contain unknown pair IDs")
    return results


def work_pair_metrics(rows: Iterable[dict]) -> dict[str, int | float | None]:
    """Summarize proposals from one evaluation run and method."""
    false_matches = 0
    pred_correct = 0
    tp = 0
    fp = 0
    total = 0
    for row in rows:
        total += 1
        if row["label"] == "different" and row["proposed"] == "same_work":
            false_matches += 1
        if row["proposed"] == "review":
            pred_correct += 1
        if row["proposed"] == "same_work" and row["label"] == "same_work":
            tp += 1
        elif row["proposed"] == "same_work" and row["label"] == "different":
            fp += 1
    if fp+tp == 0:
        precision = None
    else:
        precision = tp/(fp+tp)
    if total == 0:
        review_rate = None
    else:
        review_rate = pred_correct/total
    return {
        "false_matches":false_matches,
        "precision":precision,
        "review_rate":review_rate
            }


def review_changes(decisions: Iterable[tuple[str, str]]) -> dict[str, int]:
    """Measure movement into and out of review for aligned (rules, mock) decisions."""
    left_review = 0
    entered_review = 0
    for decision in decisions:
        if decision[0] == decision[1]:
            continue
        if decision[0] == "review":
            left_review += 1
        elif decision[1] == "review":
            entered_review += 1

    return {
        "left_review":left_review,
        "entered_review":entered_review
    }


def match_recall(rows: Iterable[dict]) -> float | None:
    """Measure work-level recall over labeled evaluation pairs for one method."""
    tp = 0
    fn = 0
    for row in rows:
        if row["label"] == "same_work" and row["proposed"] == "same_work":
            tp += 1
        elif row["label"] == "same_work" and row["proposed"] != "same_work":
            fn += 1
    if fn+tp == 0:
        return None
    else:
        return tp/(tp+fn)

def compare_work_pairs(run_id: str, path: Path, mock_proposals: Path, *,
                       include_recall: bool = False, threshold: float = DEFAULT_CONFIDENCE) -> dict:
    """Compare both methods on the same offline pairs after conflict checks."""
    rows = evaluate_work_pairs(run_id, path, mock_proposals=mock_proposals, include_rules=True,
                               threshold=threshold)
    def rules_rows():
        for row in rows:
            yield {"label": row["label"], "proposed": row["rules_decision"]}

    decisions = ((row["rules_decision"], row["proposed"]) for row in rows)
    report = {
        "run_id": run_id, "pairs": len(rows),
        "rules_v1": work_pair_metrics(rules_rows()), "mock_v1": work_pair_metrics(rows),
        "review_changes": review_changes(decisions),
    }
    if include_recall:
        report["rules_v1"]["match_recall"] = match_recall(rules_rows())
        report["mock_v1"]["match_recall"] = match_recall(rows)
    return report


def threshold_sweep(thresholds: Iterable[float], evaluate: Callable[[float], dict]) -> list[dict]:
    """Build one metrics row per distinct threshold in ascending order."""
    result = []
    for threshold in sorted(set(thresholds)):
        evaluation = evaluate(threshold).copy()
        evaluation["min_confidence"] = threshold
        result.append(evaluation)
    return result


def sweep_mock_pairs(run_id: str, path: Path, mock_proposals: Path, thresholds: Iterable[float]) -> dict:
    """Load both files once so all thresholds see identical evidence."""
    proposals = _read_mock_proposals(run_id, mock_proposals)
    pairs = [
        (label, features[2], proposals.pop(pair_id, None))
        for pair_id, label, features in _read_work_pairs(run_id, path)
    ]
    if proposals:
        raise ValueError("Mock proposals contain unknown pair IDs")

    def evaluate(threshold: float) -> dict:
        rows = [
            {"label": label, "proposed": _mock_decision(payload, conflict, threshold)}
            for label, conflict, payload in pairs
        ]
        return {**work_pair_metrics(rows), "match_recall": match_recall(rows)}

    return {"run_id": run_id, "method": "mock_v1", "pairs": len(pairs),
            "sweep": threshold_sweep(thresholds, evaluate)}


def shared_groups(calibration: set[str], held_out: set[str]) -> list[str]:
    """Report group IDs present in both splits in deterministic order."""
    result = calibration&held_out
    return list(sorted(result))

def affected_pair_count(pairs: Iterable[tuple[str, str]], shared: set[str]) -> int:
    """Count held-out pairs exposed to shared groups."""
    counter = 0
    for pair in pairs:
        if pair[0] in shared or pair[1] in shared:
            counter+=1
    return counter

def audit_work_splits(run_id: str, calibration: Path, held_out: Path, *, impact: bool = False) -> dict:
    """Audit curated group identities separately from classification inputs."""
    def read_split(path):
        groups = {}
        for number, record, _ in _read_pair_records(run_id, path):
            for side in ("left", "right"):
                group = record[side].get("group_id")
                if not isinstance(group, str) or not group.strip() or group != group.strip():
                    raise ValueError(f"Invalid {side} group_id on line {number}")
            groups[record["pair_id"]] = (record["left"]["group_id"], record["right"]["group_id"])
        if not groups:
            raise ValueError("Expected a nonempty split")
        return groups

    calibration_pairs = read_split(calibration)
    held_out_pairs = read_split(held_out)
    if not calibration_pairs.keys().isdisjoint(held_out_pairs):
        raise ValueError("Repeated pair ID across splits")
    overlap = shared_groups(
        {group for pair in calibration_pairs.values() for group in pair},
        {group for pair in held_out_pairs.values() for group in pair},
    )
    report = {"run_id": run_id, "calibration_pairs": len(calibration_pairs),
              "held_out_pairs": len(held_out_pairs), "shared_groups": overlap}
    if impact:
        report["affected_held_out_pairs"] = affected_pair_count(held_out_pairs.values(), set(overlap))
    return report


def split_audit_exit_code(report: dict) -> int:
    """Return the process status for a strict split audit."""
    if report["shared_groups"] != []:
        return 1
    return 0


def provider_work(work: dict) -> dict:
    """Project one validated work onto the fields allowed in provider requests."""
    # TODO(learner) PV-302: Follow the provider preview contract.
    raise NotImplementedError("PV-302: implement provider_work")


def preview_requests(run_id: str, path: Path) -> list[dict]:
    """Keep local routing IDs outside the offline provider payload."""
    return [
        {"pair_id": record["pair_id"], "payload": {
            "left": provider_work(record["left"]),
            "right": provider_work(record["right"]),
        }}
        for _, record, _ in _read_pair_records(run_id, path)
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--title", action="append", help="Repeat to search using one index")
    mode.add_argument("--similar-title", help="Rank candidate works by title token overlap")
    mode.add_argument("--work-pairs", type=Path, help="Evaluate rules on labeled work pairs in JSONL")
    mode.add_argument("--preview-requests", type=Path, help="Preview provider inputs from labeled pairs offline")
    mode.add_argument("--audit-splits", nargs=2, type=Path, metavar=("CALIBRATION", "HELD_OUT"),
                      help="Check two labeled pair files for shared work or series groups")
    parser.add_argument("--impact", action="store_true", help="Count affected held-out pairs in --audit-splits")
    parser.add_argument("--fail-on-overlap", action="store_true",
                        help="Exit with status 1 if --audit-splits finds shared groups")
    parser.add_argument("--metrics", action="store_true", help="Summarize --work-pairs decisions")
    parser.add_argument("--mock-proposals", type=Path, help="Replay offline JSONL responses with --work-pairs")
    confidence = parser.add_mutually_exclusive_group()
    confidence.add_argument("--min-confidence", type=parse_confidence_threshold,
                            help="Minimum mock confidence, inclusive (default: 0.8)")
    confidence.add_argument("--sweep-confidence", nargs="+", type=parse_confidence_threshold,
                            help="Compare mock metrics at multiple confidence thresholds")
    parser.add_argument("--compare-rules", action="store_true", help="Compare mock metrics with rules_v1")
    parser.add_argument("--match-recall", action="store_true", help="Include work match recall with --metrics")
    mode.add_argument("--labels", type=Path, help="Evaluate candidate recall from JSONL labels")
    mode.add_argument("--wikidata-items", type=Path, help="Search a curated JSONL sample of work items")
    parser.add_argument("--compare-items", type=Path, help="Compare Wikidata aliases with --labels")
    parser.add_argument("--workload", action="store_true", help="Include candidate counts by query group")
    parser.add_argument("--check-volumes", action="store_true",
                        help="Show explicit volume conflicts with --similar-title")
    parser.add_argument("--review-queue", action="store_true",
                        help="Prioritize --similar-title results for manual review")
    args = parser.parse_args()
    if args.impact and not args.audit_splits:
        parser.error("--impact requires --audit-splits")
    if args.fail_on_overlap and not args.audit_splits:
        parser.error("--fail-on-overlap requires --audit-splits")
    if args.metrics and args.work_pairs is None:
        parser.error("--metrics requires --work-pairs")
    if args.match_recall and not args.metrics:
        parser.error("--match-recall requires --metrics")
    if args.mock_proposals is not None and args.work_pairs is None:
        parser.error("--mock-proposals requires --work-pairs")
    if args.min_confidence is not None and args.mock_proposals is None:
        parser.error("--min-confidence requires --mock-proposals")
    if args.sweep_confidence is not None:
        if args.mock_proposals is None or not args.metrics:
            parser.error("--sweep-confidence requires --mock-proposals and --metrics")
        if args.compare_rules:
            parser.error("--sweep-confidence cannot be combined with --compare-rules")
    threshold = DEFAULT_CONFIDENCE if args.min_confidence is None else args.min_confidence
    if args.compare_rules and (args.mock_proposals is None or not args.metrics):
        parser.error("--compare-rules requires --mock-proposals and --metrics")
    if args.review_queue and args.similar_title is None:
        parser.error("--review-queue requires --similar-title")
    if args.check_volumes and args.similar_title is None:
        parser.error("--check-volumes requires --similar-title")
    if args.compare_items is not None and args.labels is None:
        parser.error("--compare-items requires --labels")
    if args.workload and args.compare_items is None:
        parser.error("--workload requires --compare-items")
    try:
        if args.preview_requests is not None:
            rows = preview_requests(args.run_id, args.preview_requests)
        elif args.audit_splits:
            rows = audit_work_splits(args.run_id, *args.audit_splits, impact=args.impact)
            if args.fail_on_overlap:
                status = split_audit_exit_code(rows)
                print(json.dumps(rows, ensure_ascii=False))
                parser.exit(status)
        elif args.sweep_confidence is not None:
            rows = sweep_mock_pairs(args.run_id, args.work_pairs, args.mock_proposals, args.sweep_confidence)
        elif args.compare_rules:
            rows = compare_work_pairs(args.run_id, args.work_pairs, args.mock_proposals,
                                      include_recall=args.match_recall, threshold=threshold)
        elif args.work_pairs is not None:
            rows = evaluate_work_pairs(args.run_id, args.work_pairs, mock_proposals=args.mock_proposals,
                                       threshold=threshold)
            if args.metrics:
                method = "mock_v1" if args.mock_proposals is not None else "rules_v1"
                metrics = work_pair_metrics(rows)
                if args.match_recall:
                    metrics["match_recall"] = match_recall(rows)
                rows = {"run_id": args.run_id, "method": method, "pairs": len(rows), **metrics}
        elif args.similar_title is not None:
            rows = find_similar_titles(Path("data/silver"), args.run_id, args.similar_title)
            if args.review_queue:
                rows = rank_for_review(args.similar_title, rows)
            elif args.check_volumes:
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
    if args.metrics and args.min_confidence is not None:
        rows["min_confidence"] = threshold
    print(json.dumps(rows, ensure_ascii=False))


if __name__ == "__main__":
    main()
