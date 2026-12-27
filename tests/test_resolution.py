import tempfile
import unittest
from pathlib import Path

import polars as pl

from panelverse.resolution import (
    alias_candidates, build_title_index, candidate_recall, candidate_workload, compare_retrieval,
    evaluate_title_search, find_candidate_batches, find_work_candidates, retrieval_changes,
    find_similar_titles, search_wikidata_items, title_search_key, token_similarity,
    volume_evidence, volume_from_key,
)


class VolumeEvidence(unittest.TestCase):
    def test_explicit_volume_suffix(self):
        for key, expected in [
            ("akira vol. 02", 2), ("akira vol 12", 12), ("akira volume 0", 0),
            ("vol. 3", 3), ("akira 2", None), ("1984", None), ("evol 7", None),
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
