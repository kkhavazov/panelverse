import unittest

from panelverse.silver import (
    ItemAuthor,
    WorkHit,
    WorkItemLink,
    normalize_title,
    select_item_authors,
    select_lineage_hits,
    select_snapshot_hits,
    select_work_item_links,
)


class WorkTitleNormalization(unittest.TestCase):
    def test_display_title_contract(self):
        cases = [
            ("\tCafe\u0301\u00a0  東京\n", "Café 東京"),
            ("  My  Hero:\tVol. 2  ", "My Hero: Vol. 2"),
            ("ＡＫＩＲＡ", "ＡＫＩＲＡ"),
            (" \t\n", None),
            ("", None),
            (None, None),
        ]
        for original, expected in cases:
            with self.subTest(original=original):
                self.assertEqual(normalize_title(original), expected)


class WorkSnapshotSelection(unittest.TestCase):
    def test_prefers_titled_hit_without_reordering_keys(self):
        hits = [
            WorkHit("A", "OL1W", "q1", "p1.json", 0, None, None),
            WorkHit("A", "OL2W", "q1", "p1.json", 1, "", None),
            WorkHit("A", "OL1W", "q2", "p2.json", 0, "  東京  ", "東京"),
            WorkHit("A", "OL1W", "q2", "p2.json", 1, "Alternate title", "Alternate title"),
            WorkHit("A", "OL2W", "q2", "p2.json", 2, None, None),
            WorkHit("B", "OL1W", "q1", "p1.json", 0, None, None),
        ]
        self.assertEqual(select_snapshot_hits(iter(hits)), [hits[2], hits[1], hits[5]])

    def test_no_hits(self):
        self.assertEqual(select_snapshot_hits(iter(())), [])

    def test_replaces_title_only_within_the_same_run(self):
        first_run = WorkHit("A", "OL1W", "q1", "p1.json", 0, "Dune", "Dune")
        untitled = WorkHit("B", "OL1W", "q1", "p1.json", 0, None, None)
        titled = WorkHit("B", "OL1W", "q2", "p2.json", 0, "Dune", "Dune")

        self.assertEqual(
            select_snapshot_hits(iter([first_run, untitled, titled])),
            [first_run, titled],
        )


class WorkHitLineageSelection(unittest.TestCase):
    def test_keeps_distinct_evidence_in_first_seen_order(self):
        first = WorkHit("A", "OL1W", "q1", "p1.json", 0, "  東京  ", "東京")
        another_row = WorkHit("A", "OL1W", "q1", "p1.json", 1, None, None)
        another_request = WorkHit("A", "OL1W", "q2", "p1.json", 0, "  東京  ", "東京")
        another_file = WorkHit("A", "OL1W", "q1", "p2.json", 0, "Alternate", "Alternate")
        another_run = WorkHit("B", "OL1W", "q1", "p1.json", 0, "  東京  ", "東京")
        hits = iter([first, another_row, first, another_request, another_file, another_run])

        self.assertEqual(
            select_lineage_hits(hits),
            [first, another_row, another_request, another_file, another_run],
        )

    def test_no_hits(self):
        self.assertEqual(select_lineage_hits(iter(())), [])


class WorkItemLinkSelection(unittest.TestCase):
    def test_distinct_items_for_snapshot_works(self):
        q1 = "http://www.wikidata.org/entity/Q1"
        q2 = "http://www.wikidata.org/entity/Q2"
        bindings = [
            {"ol": {"value": "OL1W"}, "item": {"value": q1}, "author": {"value": "A"}},
            {"ol": {"value": "OL1W"}, "item": {"value": q1}, "author": {"value": "B"}},
            {"ol": {"value": "OL9W"}, "item": {"value": q1}},
            {"ol": {"value": "OL1W"}, "item": {"value": q2}},
            {"ol": {"value": "OL2W"}, "item": {"value": q1}},
        ]

        self.assertEqual(select_work_item_links("A", {"OL1W", "OL2W"}, iter(bindings)), [
            WorkItemLink("A", "OL1W", q1),
            WorkItemLink("A", "OL1W", q2),
            WorkItemLink("A", "OL2W", q1),
        ])

    def test_no_bindings(self):
        self.assertEqual(select_work_item_links("A", {"OL1W"}, iter(())), [])


class ItemAuthorSelection(unittest.TestCase):
    def test_distinct_authors_for_linked_items(self):
        base = "http://www.wikidata.org/entity/"
        q1, q2, q3 = base + "Q1", base + "Q2", base + "Q3"
        a, b = base + "Q10", base + "Q11"
        bindings = [
            {"ol": {"value": "OL1W"}, "item": {"value": q1}, "author": {"value": a}},
            {"ol": {"value": "OL2W"}, "item": {"value": q1}, "author": {"value": a}},
            {"ol": {"value": "OL1W"}, "item": {"value": q1}, "author": {"value": b}},
            {"ol": {"value": "OL3W"}, "item": {"value": q3}, "author": {"value": b}},
            {"ol": {"value": "OL2W"}, "item": {"value": q2}, "author": {"value": a}},
        ]
        self.assertEqual(select_item_authors("A", {q1, q2}, iter(bindings)), [
            ItemAuthor("A", q1, a),
            ItemAuthor("A", q1, b),
            ItemAuthor("A", q2, a),
        ])

    def test_missing_author_is_not_a_relationship(self):
        item = "http://www.wikidata.org/entity/Q1"
        bindings = [{"ol": {"value": "OL1W"}, "item": {"value": item}}]
        self.assertEqual(select_item_authors("A", {item}, iter(bindings)), [])
