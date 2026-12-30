import json
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import polars as pl

from panelverse.resolution import (
    alias_candidates, build_title_index, candidate_recall, candidate_workload, compare_retrieval,
    evaluate_title_search, find_candidate_batches, find_work_candidates, retrieval_changes,
    find_similar_titles, search_wikidata_items, title_search_key, token_similarity,
    rank_for_review, review_reason, volume_evidence, volume_from_key,
    compare_work_pairs, evaluate_work_pairs, main, match_recall, parse_confidence_threshold,
    affected_pair_count, audit_work_splits, review_changes, shared_groups, threshold_sweep, validate_proposal,
    provider_work, split_audit_exit_code, work_pair_decision, work_pair_metrics,
)


class ReviewQueue(unittest.TestCase):
    def test_priority_preserves_rank_within_reason(self):
        rows = [
            {"work_id": "OL3W", "normalized_title": "Akira Vol. 2", "similarity": 0.5},
            {"work_id": "OL1W", "normalized_title": "Akira Deluxe Vol. 3", "similarity": 0.4},
        ]
        self.assertEqual([r["work_id"] for r in rank_for_review("Akira Vol. 1", rows)],
                         ["OL3W", "OL1W"])

    def test_review_reason_precedence(self):
        self.assertEqual(review_reason(True, True), "volume_conflict")
        self.assertEqual(review_reason(False, True), "volume_conflict")
        self.assertEqual(review_reason(True, None), "exact_title")
        self.assertEqual(review_reason(True, False), "exact_title")
        self.assertEqual(review_reason(False, False), "same_volume")
        self.assertEqual(review_reason(False, None), "partial_title")

    def test_queue_distinguishes_token_overlap_from_exact_title(self):
        candidates = [
            {"work_id": "OL1W", "normalized_title": "Akira Vol. 1", "similarity": 1.0},
            {"work_id": "OL2W", "normalized_title": "Akira Vol 1", "similarity": 1.0},
            {"work_id": "OL3W", "normalized_title": "Akira Vol. 2", "similarity": 0.5},
            {"work_id": "OL4W", "normalized_title": "Akira", "similarity": 1 / 3},
        ]
        queue = rank_for_review("ＡＫＩＲＡ Vol. 1", candidates)
        self.assertEqual([(r["work_id"], r["review_reason"]) for r in queue], [
            ("OL3W", "volume_conflict"), ("OL1W", "exact_title"),
            ("OL2W", "same_volume"), ("OL4W", "partial_title"),
        ])


class WorkPairBaseline(unittest.TestCase):
    def test_volume_conflict_takes_precedence_over_other_evidence(self):
        for exact_title in (False, True):
            for shared_author in (False, True):
                with self.subTest(exact_title=exact_title, shared_author=shared_author):
                    self.assertEqual(work_pair_decision(exact_title, shared_author, True), "different")

    def test_decisions_use_corroborating_evidence(self):
        self.assertEqual(work_pair_decision(True, True, None), "same_work")
        self.assertEqual(work_pair_decision(True, True, False), "same_work")
        self.assertEqual(work_pair_decision(False, True, True), "different")
        self.assertEqual(work_pair_decision(False, True, False), "review")
        self.assertEqual(work_pair_decision(True, False, None), "review")
        self.assertEqual(work_pair_decision(False, False, None), "review")

    def test_offline_pairs_do_not_use_labels_as_features(self):
        pairs = [
            ("Ｄｕｎｅ", "Dune", ["Q1"], "same_work"),
            ("Dune", "Dune", ["Q2"], "different"),
            ("Akira Vol. 1", "Akira Vol. 2", ["Q1"], "different"),
            ("Akira Vol. 1", "Akira Vol. 2", [], "different"),
            (None, None, ["Q1"], "review"),
            ("星の王子さま", "The Little Prince", ["Q1"], "same_work"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pairs.jsonl"
            with path.open("w", encoding="utf-8") as output:
                for i, (left, right, authors, label) in enumerate(pairs):
                    print(json.dumps({
                        "run_id": "A", "pair_id": str(i), "label": label,
                        "left": {"title": left, "author_ids": ["Q1"]},
                        "right": {"title": right, "author_ids": authors},
                    }), file=output)
            rows = evaluate_work_pairs("A", path)
            self.assertEqual([row["proposed"] for row in rows],
                             ["same_work", "review", "different", "different", "review", "review"])


class MockProposals(unittest.TestCase):
    def test_confidence_and_decision_boundaries(self):
        for decision in ("same_work", "different", "review"):
            self.assertEqual(validate_proposal({"decision": decision, "confidence": 0.8}), decision)
        self.assertEqual(validate_proposal({"decision": "different", "confidence": 1}), "different")
        for confidence in (None, True, "0.9", -1, 0.79, 1.01, float("nan")):
            with self.subTest(confidence=confidence):
                self.assertEqual(validate_proposal({"decision": "same_work", "confidence": confidence}),
                                 "review")
        for payload in (None, [], {}, {"decision": "same_work"},
                        {"decision": "same_series", "confidence": 1},
                        {"decision": [], "confidence": 1}):
            with self.subTest(payload=payload):
                self.assertEqual(validate_proposal(payload), "review")

    def test_replay_aligns_pairs_and_routes_missing_or_conflicting_matches_to_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pairs.jsonl"
            mocks = Path(tmp) / "responses.jsonl"
            with path.open("w", encoding="utf-8") as output:
                for pair_id, title in [("a", "Akira Vol. 1"), ("b", "Akira Vol. 2"),
                                       ("c", "Akira"), ("d", "Dune")]:
                    print(json.dumps({"run_id": "A", "pair_id": pair_id, "left": {"title": "Akira Vol. 1"},
                                      "right": {"title": title}, "label": "different"}), file=output)
            with mocks.open("w", encoding="utf-8") as output:
                for pair_id, decision in [("d", "different"), ("b", "same_work"), ("a", "same_work")]:
                    print(json.dumps({"run_id": "A", "pair_id": pair_id,
                                      "response": {"decision": decision, "confidence": 0.99}}), file=output)
            rows = evaluate_work_pairs("A", path, mock_proposals=mocks)
            self.assertEqual([r["proposed"] for r in rows], ["same_work", "review", "review", "different"])
            self.assertEqual({r["method"] for r in rows}, {"mock_v1"})
            self.assertEqual(work_pair_metrics(rows)["false_matches"], 1)


    def test_unknown_mock_pair_is_not_silently_discarded(self):
        with tempfile.TemporaryDirectory() as tmp:
            pairs = Path(tmp) / "pairs.jsonl"
            mocks = Path(tmp) / "responses.jsonl"
            pairs.write_text("", encoding="utf-8")
            mocks.write_text('{"run_id":"A","pair_id":"extra"}\n', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "unknown pair"):
                evaluate_work_pairs("A", pairs, mock_proposals=mocks)


class ReviewChanges(unittest.TestCase):
    def test_counts_each_direction_once_per_pair(self):
        decisions = iter([
            ("review", "different"), ("review", "same_work"), ("review", "same_work"),
            ("same_work", "review"), ("different", "review"),
            ("review", "review"), ("different", "same_work"), ("same_work", "same_work"),
        ])
        self.assertEqual(review_changes(decisions), {"left_review": 3, "entered_review": 2})
        self.assertEqual(review_changes(iter(())), {"left_review": 0, "entered_review": 0})

    def test_equal_rates_can_hide_changed_review_pairs(self):
        with tempfile.TemporaryDirectory() as tmp:
            pairs = Path(tmp) / "pairs.jsonl"
            mocks = Path(tmp) / "responses.jsonl"
            pairs.write_text(
                '{"run_id":"A","pair_id":"a","left":{},"right":{},"label":"different"}\n'
                '{"run_id":"A","pair_id":"b","left":{"title":"Akira Vol. 1"},'
                '"right":{"title":"Akira Vol. 2"},"label":"different"}\n',
                encoding="utf-8",
            )
            mocks.write_text(
                '{"run_id":"A","pair_id":"b","response":{"decision":"same_work","confidence":1}}\n'
                '{"run_id":"A","pair_id":"a","response":{"decision":"different","confidence":1}}\n',
                encoding="utf-8",
            )
            metrics = {"precision": None, "review_rate": 0.5, "false_matches": 0}
            self.assertEqual(compare_work_pairs("A", pairs, mocks), {
                "run_id": "A", "pairs": 2, "rules_v1": metrics, "mock_v1": metrics,
                "review_changes": {"left_review": 1, "entered_review": 1},
            })


class ConfidenceThreshold(unittest.TestCase):
    def test_numeric_cli_values_include_both_endpoints(self):
        for text, expected in [("0", 0.0), ("0.875", 0.875), ("1", 1.0)]:
            value = parse_confidence_threshold(text)
            self.assertIsInstance(value, float)
            self.assertEqual(value, expected)

    def test_invalid_settings_raise_instead_of_silently_using_default(self):
        for text in ("", "high", "-0.01", "1.01", "nan", "inf", "-inf"):
            with self.assertRaises(ValueError, msg=text):
                parse_confidence_threshold(text)

    def test_cli_threshold_only_changes_mock_recall(self):
        with tempfile.TemporaryDirectory() as tmp:
            pairs = Path(tmp) / "pairs.jsonl"
            mocks = Path(tmp) / "responses.jsonl"
            pairs.write_text(
                '{"run_id":"A","pair_id":"a","left":{"title":"Dune","author_ids":["Q1"]},'
                '"right":{"title":"Dune","author_ids":["Q1"]},"label":"same_work"}\n',
                encoding="utf-8",
            )
            mocks.write_text(
                '{"run_id":"A","pair_id":"a","response":{"decision":"same_work","confidence":0.7}}\n',
                encoding="utf-8",
            )
            command = ["resolution", "--run-id", "A", "--work-pairs", str(pairs),
                       "--mock-proposals", str(mocks), "--metrics", "--compare-rules", "--match-recall"]
            for threshold, expected in [("0", 1.0), ("0.7", 1.0), ("0.9", 0.0)]:
                with patch("sys.argv", command + ["--min-confidence", threshold]), redirect_stdout(StringIO()) as output:
                    main()
                report = json.loads(output.getvalue())
                self.assertEqual(report["min_confidence"], float(threshold))
                self.assertEqual(report["rules_v1"]["match_recall"], 1.0)
                self.assertEqual(report["mock_v1"]["match_recall"], expected)


class ProviderPreview(unittest.TestCase):
    def test_missing_evidence_and_independent_author_list(self):
        self.assertEqual(provider_work({}), {"title": None, "author_ids": []})
        work = {"title": None, "author_ids": ["Q2", "Q1"], "group_id": "series:x"}
        output = provider_work(work)
        self.assertEqual(output, {"title": None, "author_ids": ["Q2", "Q1"]})
        output["author_ids"].clear()
        self.assertEqual(work, {"title": None, "author_ids": ["Q2", "Q1"], "group_id": "series:x"})

    def test_cli_keeps_labels_and_identifiers_out_of_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pairs.jsonl"
            pair = {
                "run_id": "A", "pair_id": "p1", "label": "same_work",
                "left": {"title": "砂の惑星", "group_id": "work:dune", "work_id": "OL1W"},
                "right": {"title": "Dune", "author_ids": ["Q1"], "notes": "known match"},
            }
            path.write_text(json.dumps(pair), encoding="utf-8")
            command = ["resolution", "--run-id", "A", "--preview-requests", str(path)]
            with patch("sys.argv", command), redirect_stdout(StringIO()) as output:
                main()
            self.assertEqual(json.loads(output.getvalue()), [{"pair_id": "p1", "payload": {
                "left": {"title": "砂の惑星", "author_ids": []},
                "right": {"title": "Dune", "author_ids": ["Q1"]},
            }}])


class StrictSplitAudit(unittest.TestCase):
    def test_exit_status_without_optional_impact(self):
        report = {"run_id": "A", "calibration_pairs": 2, "held_out_pairs": 1, "shared_groups": []}
        self.assertEqual(split_audit_exit_code(report), 0)
        self.assertEqual(split_audit_exit_code({**report, "shared_groups": ["A", "B"]}), 1)

    def test_strict_cli_preserves_json_on_failure_and_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            calibration = Path(tmp) / "calibration.jsonl"
            held_out = Path(tmp) / "held-out.jsonl"
            calibration.write_text(
                '{"run_id":"A","pair_id":"1","left":{"group_id":"A"},'
                '"right":{"group_id":"B"},"label":"different"}\n', encoding="utf-8")
            command = ["resolution", "--run-id", "A", "--audit-splits", str(calibration), str(held_out),
                       "--impact", "--fail-on-overlap"]
            for group, expected in [("B", 1), ("C", 0)]:
                held_out.write_text(json.dumps({
                    "run_id": "A", "pair_id": "2", "label": "different",
                    "left": {"group_id": group}, "right": {"group_id": "D"},
                }), encoding="utf-8")
                with patch("sys.argv", command), redirect_stdout(StringIO()) as output:
                    with self.assertRaises(SystemExit) as exit_status:
                        main()
                self.assertEqual(exit_status.exception.code, expected)
                self.assertEqual(json.loads(output.getvalue())["affected_held_out_pairs"], expected)


class SplitImpact(unittest.TestCase):
    def test_counts_pairs_not_sides_or_unique_combinations(self):
        pairs = iter([("A", "B"), ("A", "A"), ("X", "B"), ("A", "X"), ("A", "X"), ("X", "Y")])
        self.assertEqual(affected_pair_count(pairs, {"A", "B"}), 5)
        self.assertEqual(affected_pair_count([], {"A"}), 0)
        self.assertEqual(affected_pair_count([("A", "B")], set()), 0)

    def test_cli_reports_held_out_impact_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            calibration = Path(tmp) / "calibration.jsonl"
            held_out = Path(tmp) / "held-out.jsonl"
            for path, pairs in [(calibration, [("1", "A", "B")]),
                                (held_out, [("2", "A", "B"), ("3", "C", "A"), ("4", "X", "Y")])]:
                with path.open("w", encoding="utf-8") as output:
                    for pair_id, left, right in pairs:
                        print(json.dumps({"run_id": "A", "pair_id": pair_id, "label": "review",
                                          "left": {"group_id": left}, "right": {"group_id": right}}),
                              file=output)
            command = ["resolution", "--run-id", "A", "--audit-splits", str(calibration), str(held_out), "--impact"]
            with patch("sys.argv", command), redirect_stdout(StringIO()) as output:
                main()
            self.assertEqual(json.loads(output.getvalue()), {
                "run_id": "A", "calibration_pairs": 1, "held_out_pairs": 3,
                "shared_groups": ["A", "B"], "affected_held_out_pairs": 2,
            })


class SplitAudit(unittest.TestCase):
    def test_shared_groups_are_sorted_and_exclusive_groups_omitted(self):
        self.assertEqual(shared_groups({"Z", "A", "C"}, {"B", "Z", "A"}), ["A", "Z"])
        self.assertEqual(shared_groups({"A"}, {"B"}), [])

    def test_series_crosses_sides_despite_different_volumes_and_pair_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            calibration = Path(tmp) / "calibration.jsonl"
            held_out = Path(tmp) / "held-out.jsonl"
            calibration.write_text(
                '{"run_id":"A","pair_id":"1","left":{"group_id":"series:akira","title":"Akira Vol. 1"},'
                '"right":{"group_id":"work:x"},"label":"different"}\n', encoding="utf-8")
            held_out.write_text(
                '{"run_id":"A","pair_id":"2","left":{"group_id":"work:y"},'
                '"right":{"group_id":"series:akira","title":"Akira Vol. 2"},"label":"different"}\n',
                encoding="utf-8")
            self.assertEqual(audit_work_splits("A", calibration, held_out), {
                "run_id": "A", "calibration_pairs": 1, "held_out_pairs": 1,
                "shared_groups": ["series:akira"],
            })
            with self.assertRaisesRegex(ValueError, "Repeated pair ID"):
                audit_work_splits("A", calibration, calibration)

    def test_missing_group_is_not_evidence_of_separation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pairs.jsonl"
            path.write_text('{"run_id":"A","pair_id":"1","left":{},"right":{},"label":"review"}\n',
                            encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "group_id"):
                audit_work_splits("A", path, path)


class ThresholdSweep(unittest.TestCase):
    def test_distinct_thresholds_keep_their_values_when_metrics_are_reused(self):
        all_review = {"precision": None, "review_rate": 1.0}

        def evaluate(threshold):
            return all_review

        rows = threshold_sweep([0.7, 0.9], evaluate)
        self.assertEqual([row["min_confidence"] for row in rows], [0.7, 0.9])

    def test_each_threshold_evaluated_once_in_order(self):
        calls = []

        def evaluate(value):
            calls.append(value)
            return {"precision": None, "review_rate": 1.0}

        self.assertEqual(threshold_sweep(iter(()), evaluate), [])
        rows = threshold_sweep(iter([1.0, 0.0, 0.75, 0.0]), evaluate)
        self.assertEqual(calls, [0.0, 0.75, 1.0])
        self.assertEqual(rows, [
            {"min_confidence": 0.0, "precision": None, "review_rate": 1.0},
            {"min_confidence": 0.75, "precision": None, "review_rate": 1.0},
            {"min_confidence": 1.0, "precision": None, "review_rate": 1.0},
        ])

    def test_cli_replays_same_pairs_at_each_threshold(self):
        with tempfile.TemporaryDirectory() as tmp:
            pairs = Path(tmp) / "pairs.jsonl"
            mocks = Path(tmp) / "responses.jsonl"
            pairs.write_text(
                '{"run_id":"A","pair_id":"a","left":{},"right":{},"label":"same_work"}\n'
                '{"run_id":"A","pair_id":"b","left":{},"right":{},"label":"different"}\n',
                encoding="utf-8",
            )
            mocks.write_text(
                '{"run_id":"A","pair_id":"b","response":{"decision":"same_work","confidence":0.7}}\n'
                '{"run_id":"A","pair_id":"a","response":{"decision":"same_work","confidence":0.9}}\n',
                encoding="utf-8",
            )
            command = ["resolution", "--run-id", "A", "--work-pairs", str(pairs),
                       "--mock-proposals", str(mocks), "--metrics", "--sweep-confidence", "0.9", "0.7"]
            with patch("sys.argv", command), redirect_stdout(StringIO()) as output:
                main()
            self.assertEqual(json.loads(output.getvalue()), {
                "run_id": "A", "method": "mock_v1", "pairs": 2, "sweep": [
                    {"min_confidence": 0.7, "false_matches": 1, "precision": 0.5,
                     "review_rate": 0.0, "match_recall": 1.0},
                    {"min_confidence": 0.9, "false_matches": 0, "precision": 1.0,
                     "review_rate": 0.5, "match_recall": 1.0},
                ],
            })


class MatchRecall(unittest.TestCase):
    def test_missed_and_deferred_matches_count_even_with_perfect_precision(self):
        rows = [
            {"label": "same_work", "proposed": "same_work"},
            {"label": "same_work", "proposed": "different"},
            {"label": "same_work", "proposed": "review"},
            {"label": "review", "proposed": "same_work"},
            {"label": "different", "proposed": "different"},
        ]
        self.assertEqual(work_pair_metrics(rows)["precision"], 1.0)
        self.assertAlmostEqual(match_recall(iter(rows)), 1 / 3)

    def test_no_known_matches_is_distinct_from_missing_all_matches(self):
        self.assertIsNone(match_recall([]))
        self.assertIsNone(match_recall([{"label": "different", "proposed": "same_work"}]))
        self.assertEqual(match_recall([{"label": "same_work", "proposed": "review"}]), 0.0)

    def test_comparison_keeps_missing_responses_in_recall(self):
        with tempfile.TemporaryDirectory() as tmp:
            pairs = Path(tmp) / "pairs.jsonl"
            mocks = Path(tmp) / "responses.jsonl"
            pairs.write_text(
                '{"run_id":"A","pair_id":"a","left":{"title":"Dune","author_ids":["Q1"]},'
                '"right":{"title":"Dune","author_ids":["Q1"]},"label":"same_work"}\n',
                encoding="utf-8",
            )
            mocks.write_text("", encoding="utf-8")
            report = compare_work_pairs("A", pairs, mocks, include_recall=True)
            self.assertEqual(report["rules_v1"]["match_recall"], 1.0)
            self.assertEqual(report["mock_v1"]["match_recall"], 0.0)


class WorkPairMetrics(unittest.TestCase):
    def test_only_unresolved_labels_have_no_precision(self):
        self.assertEqual(work_pair_metrics([{"label": "review", "proposed": "same_work"}]), {
            "false_matches": 0, "precision": None, "review_rate": 0.0,
        })

    def test_different_proposals_do_not_establish_match_precision(self):
        for label in ("different", "same_work"):
            with self.subTest(label=label):
                metrics = work_pair_metrics([{"label": label, "proposed": "different"}])
                self.assertIsNone(metrics["precision"])

    def test_unresolved_match_is_not_a_false_positive(self):
        rows = [
            {"label": "same_work", "proposed": "same_work"},
            {"label": "review", "proposed": "same_work"},
        ]
        self.assertEqual(work_pair_metrics(rows), {
            "false_matches": 0, "precision": 1.0, "review_rate": 0.0,
        })

    def test_precision_excludes_unresolved_labels_but_review_rate_uses_all_pairs(self):
        rows = [
            {"label": "same_work", "proposed": "same_work"},
            {"label": "different", "proposed": "same_work"},
            {"label": "review", "proposed": "same_work"},
            {"label": "same_work", "proposed": "review"},
            {"label": "different", "proposed": "different"},
        ]
        self.assertEqual(work_pair_metrics(iter(rows)), {
            "false_matches": 1, "precision": 0.5, "review_rate": 0.2,
        })

    def test_empty_and_no_scorable_matches(self):
        self.assertEqual(work_pair_metrics([]), {
            "false_matches": 0, "precision": None, "review_rate": None,
        })
        self.assertEqual(work_pair_metrics([{"label": "different", "proposed": "review"}]), {
            "false_matches": 0, "precision": None, "review_rate": 1.0,
        })
        self.assertEqual(work_pair_metrics([{"label": "different", "proposed": "same_work"}]), {
            "false_matches": 1, "precision": 0.0, "review_rate": 0.0,
        })

    def test_metrics_from_offline_baseline(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pairs.jsonl"
            path.write_text(
                '{"run_id":"A","pair_id":"1","left":{"title":"Dune","author_ids":["Q1"]},'
                '"right":{"title":"DUNE","author_ids":["Q1"]},"label":"same_work"}\n'
                '{"run_id":"A","pair_id":"2","left":{"title":"Dune"},'
                '"right":{"title":"Dune"},"label":"different"}\n',
                encoding="utf-8",
            )
            self.assertEqual(work_pair_metrics(evaluate_work_pairs("A", path)), {
                "false_matches": 0, "precision": 1.0, "review_rate": 0.5,
            })


class VolumeEvidence(unittest.TestCase):
    def test_explicit_volume_suffix(self):
        for key, expected in [
            ("akira vol. 02", 2), ("akira vol 12", 12), ("akira volume 0", 0),
            ("vol. 3", 3), ("akira 2", None), ("1984", None), ("evol 7", None),
            ("akira volx 2", None), ("akira vol: 2", None),
            ("akira vol. 1-3", None), ("akira vol. 2 deluxe", None),
            ("akira volume ii", None), ("akira vol. 2.5", None), (None, None),
        ]:
            with self.subTest(key=key):
                self.assertEqual(volume_from_key(key), expected)

    def test_conflict_is_unknown_when_either_volume_is_missing(self):
        candidates = [
            {"work_id": "OL1W", "normalized_title": "Akira Vol. 1", "similarity": 1.0},
            {"work_id": "OL2W", "normalized_title": "Akira Volume 2", "similarity": 0.2},
            {"work_id": "OL3W", "normalized_title": "Akira", "similarity": 1 / 3},
        ]
        rows = volume_evidence("ＡＫＩＲＡ VOL. １", candidates)
        self.assertEqual([row["volume_conflict"] for row in rows], [False, True, None])
        self.assertIsNone(volume_evidence("Akira", candidates)[0]["volume_conflict"])


class TitleSimilarity(unittest.TestCase):
    def test_jaccard_boundaries_and_partial_overlap(self):
        left = {"dune", "messiah"}
        right = {"dune", "chronicles"}
        self.assertAlmostEqual(token_similarity(left, right), 1 / 3)
        self.assertAlmostEqual(token_similarity(right, left), 1 / 3)
        self.assertEqual(token_similarity(left, left), 1.0)
        self.assertEqual(token_similarity(left, {"akira"}), 0.0)
        self.assertEqual(token_similarity(set(), left), 0.0)
        self.assertIsNone(token_similarity(set(), set()))
        self.assertEqual(left, {"dune", "messiah"})
        self.assertEqual(right, {"dune", "chronicles"})

    def test_rank_partial_titles_with_stable_ties(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "work_snapshot/run_id=A"
            folder.mkdir(parents=True)
            pl.DataFrame({
                "run_id": ["A"] * 5,
                "work_id": ["OL3W", "OL2W", "OL1W", "OL4W", "OL5W"],
                "normalized_title": ["Dune: Messiah", "ＤＵＮＥ", "Dune Chronicles", "Akira", None],
            }).write_parquet(folder / "part.parquet")
            rows = find_similar_titles(root, "A", "Dune Dune")
            self.assertEqual([(r["work_id"], r["similarity"]) for r in rows],
                             [("OL2W", 1.0), ("OL1W", 0.5), ("OL3W", 0.5)])
            self.assertEqual(find_similar_titles(root, "A", "?!"), [])


class CandidateRecall(unittest.TestCase):
    def test_pair_identity_and_denominator(self):
        expected = {("a", "OL1W"), ("a", "OL2W"), ("b", "OL3W")}
        retrieved = {("a", "OL1W"), ("b", "OL2W")}
        self.assertAlmostEqual(candidate_recall(expected, retrieved), 1 / 3)
        self.assertEqual(candidate_recall(expected, set()), 0.0)
        self.assertEqual(candidate_recall(expected, expected), 1.0)
        self.assertEqual(candidate_recall(expected, expected | {("a", "OL9W")}), 1.0)
        self.assertIsNone(candidate_recall(set(), retrieved))
        self.assertIsNone(candidate_recall(set(), set()))

    def test_labeled_search_counts_misses_and_deduplicates_labels(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "work_snapshot/run_id=A"
            folder.mkdir(parents=True)
            pl.DataFrame({
                "run_id": ["A"] * 3, "work_id": ["OL1W", "OL2W", "OL3W"],
                "normalized_title": ["Dune", "DUNE", "星の王子さま"],
            }).write_parquet(folder / "part.parquet")
            labels = root / "labels.jsonl"
            labels.write_text(
                '{"run_id":"A","query_id":"q1","title":"Ｄｕｎｅ","work_id":"OL1W"}\n'
                '{"run_id":"A","query_id":"q1","title":"Ｄｕｎｅ","work_id":"OL1W"}\n'
                '{"run_id":"A","query_id":"q2","title":"The Little Prince","work_id":"OL3W"}\n',
                encoding="utf-8",
            )
            self.assertEqual(evaluate_title_search(root, "A", labels), {
                "run_id": "A", "queries": 2, "expected_pairs": 2,
                "retrieved_pairs": 2, "recall": 0.5,
            })


class RetrievalComparison(unittest.TestCase):
    def test_workload_when_every_query_misses(self):
        self.assertEqual(candidate_workload({"Q1", "Q2"}, set()),
                         {"zero": 2, "one": 0, "multiple": 0})

    def test_lost_only_ignores_unlabeled_alias_hits(self):
        expected = {("Q1", "OL1W"), ("Q2", "OL2W")}
        self.assertEqual(retrieval_changes(expected, expected, {("Q1", "OL2W")}),
                         {"recovered_pairs": 0, "lost_pairs": 2})

    def test_workload_includes_queries_without_candidates(self):
        pairs = {("Q1", "OL1W"), ("Q1", "OL2W"), ("Q1", "OL3W"), ("Q2", "OL1W")}
        self.assertEqual(candidate_workload({"Q1", "Q2", "Q3", "Q4"}, pairs),
                         {"zero": 2, "one": 1, "multiple": 1})
        self.assertEqual(candidate_workload(set(), set()), {"zero": 0, "one": 0, "multiple": 0})

    def test_workload_reports_unlabeled_candidates_too(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "work_snapshot/run_id=A"
            folder.mkdir(parents=True)
            pl.DataFrame({
                "run_id": ["A", "A"], "work_id": ["OL1W", "OL2W"],
                "normalized_title": ["Dune", "DUNE"],
            }).write_parquet(folder / "part.parquet")
            labels = root / "labels.jsonl"
            labels.write_text('{"run_id":"A","query_id":"Q1","title":"砂の惑星","work_id":"OL1W"}\n',
                              encoding="utf-8")
            items = root / "items.jsonl"
            items.write_text('{"id":"Q1","aliases":{"en":[{"value":"Dune"}]}}\n', encoding="utf-8")
            report = compare_retrieval(root, "A", labels, items, workload=True)
            self.assertEqual(report["workload"], {
                "baseline": {"zero": 1, "one": 0, "multiple": 0},
                "aliases": {"zero": 0, "one": 0, "multiple": 1},
            })

    def test_equal_recall_can_hide_changed_pairs(self):
        expected = {("Q1", "OL1W"), ("Q2", "OL1W"), ("Q3", "OL3W")}
        baseline = {("Q1", "OL1W"), ("Q3", "OL3W"), ("Q2", "OL9W")}
        aliases = {("Q2", "OL1W"), ("Q3", "OL3W"), ("Q1", "OL9W")}
        self.assertEqual(retrieval_changes(expected, baseline, aliases),
                         {"recovered_pairs": 1, "lost_pairs": 1})
        self.assertEqual(retrieval_changes(set(), baseline, aliases),
                         {"recovered_pairs": 0, "lost_pairs": 0})

    def test_comparison_aligns_by_query_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "work_snapshot/run_id=A"
            folder.mkdir(parents=True)
            pl.DataFrame({
                "run_id": ["A", "A"], "work_id": ["OL1W", "OL2W"],
                "normalized_title": ["Dune", "星の王子さま"],
            }).write_parquet(folder / "part.parquet")
            labels = root / "labels.jsonl"
            labels.write_text(
                '{"run_id":"A","query_id":"Q1","title":"Dune","work_id":"OL1W"}\n'
                '{"run_id":"A","query_id":"Q2","title":"The Little Prince","work_id":"OL2W"}\n',
                encoding="utf-8",
            )
            items = root / "items.jsonl"
            items.write_text(
                '{"id":"Q2","aliases":{"ja":[{"value":"星の王子さま"}]}}\n'
                '{"id":"Q1","labels":{"en":{"value":"Dune"}}}\n', encoding="utf-8",
            )
            self.assertEqual(compare_retrieval(root, "A", labels, items), {
                "run_id": "A", "queries": 2, "expected_pairs": 2,
                "baseline_recall": 0.5, "alias_recall": 1.0,
                "recovered_pairs": 1, "lost_pairs": 0,
            })


class AliasSearch(unittest.TestCase):
    def test_overlapping_title_buckets_keep_first_row_per_work_id(self):
        first = {"run_id": "A", "work_id": "OL1W", "normalized_title": "Dune"}
        translated = {"run_id": "A", "work_id": "OL1W", "normalized_title": "砂の惑星"}
        other = {"run_id": "A", "work_id": "OL2W", "normalized_title": "砂の惑星"}
        index = {"dune": [first], "砂の惑星": [translated, other]}
        self.assertEqual(alias_candidates(["Dune", "砂の惑星"], index), [first, other])

    def test_styled_alias_without_plain_fallback(self):
        work = {"run_id": "A", "work_id": "OL1W", "normalized_title": "Dune"}
        index = build_title_index([work])
        self.assertEqual(alias_candidates([" Ｄｕｎｅ "], index), [work])

    def test_distinct_works_in_first_hit_order(self):
        rows = [
            {"run_id": "A", "work_id": "OL1W", "normalized_title": "Dune"},
            {"run_id": "A", "work_id": "OL2W", "normalized_title": "DUNE"},
            {"run_id": "A", "work_id": "OL3W", "normalized_title": "砂の惑星"},
        ]
        index = build_title_index(iter(rows))
        titles = iter(["砂の惑星", " ", "Missing", "Ｄｕｎｅ", "dune", "砂の惑星"])
        self.assertEqual(alias_candidates(titles, index), [rows[2], rows[0], rows[1]])
        self.assertEqual(alias_candidates(iter(()), index), [])

    def test_translated_alias_without_identifier_lookup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "work_snapshot/run_id=A"
            folder.mkdir(parents=True)
            work = {"run_id": "A", "work_id": "OL3W", "normalized_title": "星の王子さま"}
            pl.DataFrame([work]).write_parquet(folder / "part.parquet")
            items = root / "items.jsonl"
            items.write_text(
                '{"id":"Q1","labels":{"en":{"value":"The Little Prince"}},'
                '"aliases":{"ja":[{"value":"星の王子さま"}]}}\n'
                '{"id":"Q2","claims":{"P648":[{"value":"OL3W"}]}}\n',
                encoding="utf-8",
            )
            self.assertEqual(search_wikidata_items(root, "A", items), [
                {"query_id": "Q1", "candidates": [work]},
                {"query_id": "Q2", "candidates": []},
            ])


class TitleSearch(unittest.TestCase):
    def test_title_index_keeps_collisions_and_skips_missing_keys(self):
        rows = [
            {"run_id": "A", "work_id": "OL3W", "normalized_title": "ＤＵＮＥ"},
            {"run_id": "A", "work_id": "OL2W", "normalized_title": None},
            {"run_id": "A", "work_id": "OL4W", "normalized_title": "Dune: Part 2"},
            {"run_id": "A", "work_id": "OL1W", "normalized_title": "Dune"},
            {"run_id": "A", "work_id": "OL5W", "normalized_title": "  "},
        ]
        self.assertEqual(build_title_index(iter(rows)), {
            "dune": [rows[0], rows[3]], "dune: part 2": [rows[2]],
        })
        self.assertEqual(build_title_index(iter(())), {})

    def test_batch_preserves_query_order_repeats_and_misses(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "work_snapshot/run_id=A"
            folder.mkdir(parents=True)
            work = {"run_id": "A", "work_id": "OL1W", "normalized_title": "Straße"}
            pl.DataFrame([work]).write_parquet(folder / "part.parquet")
            titles = ["STRASSE", "Missing", "STRASSE", " "]
            self.assertEqual(find_candidate_batches(root, "A", titles), [
                {"title": "STRASSE", "candidates": [work]},
                {"title": "Missing", "candidates": []},
                {"title": "STRASSE", "candidates": [work]},
                {"title": " ", "candidates": []},
            ])

    def test_unicode_search_keys(self):
        for title, expected in [
            (None, None), (" \t\n", None), ("", None),
            ("  ＡＫＩＲＡ\u00a0 Vol. ２ ", "akira vol. 2"),
            ("Straße", "strasse"), ("Cafe\u0301  東京", "café 東京"),
            ("Dune: Part 1", "dune: part 1"),
        ]:
            with self.subTest(title=title):
                self.assertEqual(title_search_key(title), expected)

    def test_styled_capitals_match_plain_title(self):
        self.assertEqual(title_search_key("𝐃𝐔𝐍𝐄"), title_search_key("Dune"))

    def test_candidates_keep_distinct_works_and_display_titles(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "work_snapshot/run_id=A"
            folder.mkdir(parents=True)
            pl.DataFrame({
                "run_id": ["A"] * 4,
                "work_id": ["OL1W", "OL2W", "OL3W", "OL4W"],
                "normalized_title": ["ＡＫＩＲＡ Vol. 1", "Akira Vol. 1", "Akira Vol. 2", None],
            }).write_parquet(folder / "part.parquet")
            self.assertEqual(find_work_candidates(root, "A", "AKIRA  vol. １"), [
                {"run_id": "A", "work_id": "OL1W", "normalized_title": "ＡＫＩＲＡ Vol. 1"},
                {"run_id": "A", "work_id": "OL2W", "normalized_title": "Akira Vol. 1"},
            ])
            self.assertEqual(find_work_candidates(root, "A", "  "), [])
