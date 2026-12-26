import unittest
from copy import deepcopy

from panelverse.manifest import completion_status, select_events


class RunSelection(unittest.TestCase):
    def setUp(self):
        self.events = [
            {"run_id": "A", "status": "saved"},
            {"run_id": "B", "status": "cached"},
            {"run_id": "A", "status": "failed"},
            {"run_id": "A", "status": "unchanged"},
            {"run_id": "A", "status": "cached"},
            {"run_id": "A", "status": "unknown"},
        ]

    def test_run_a(self):
        self.assertEqual(select_events(self.events, "A"),
                         [self.events[0], self.events[3], self.events[4]])

    def test_run_b(self):
        self.assertEqual(select_events(self.events, "B"), [self.events[1]])

    def test_missing_run(self):
        self.assertEqual(select_events(self.events, "C"), [])

    def test_preserves_input(self):
        before = deepcopy(self.events)
        select_events(self.events, "A")
        self.assertEqual(self.events, before)


class RunCompletion(unittest.TestCase):
    def test_completion_status(self):
        cases = [
            (None, 2, "unconfirmed"),
            (2, 2, "complete"),
            (0, 0, "complete"),
            (2, 1, "count mismatch"),
            (2, 3, "count mismatch"),
        ]
        for expected, observed, status in cases:
            with self.subTest(expected=expected, observed=observed):
                self.assertEqual(completion_status(expected, observed), status)


class InspectorIntegration(unittest.TestCase):
    def test_historical_audit(self):
        import json
        import tempfile
        from contextlib import redirect_stdout
        from io import StringIO
        from pathlib import Path
        from panelverse.bronze import digest
        from panelverse.inspect_run import inspect

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = b'{"docs":[{"key":"/works/OL1W"}]}'
            (root / "page.json").write_bytes(raw)
            rows = [
                dict(run_id="old", status="cached", source="open_library",
                     file_path="page.json", response_hash=digest(raw)),
                dict(run_id="old", status="failed", error="timeout"),
                dict(run_id="latest", status="saved", file_path="unrelated.json"),
            ]
            (root / "manifest.jsonl").write_text("\n".join(map(json.dumps, rows)))
            with redirect_stdout(StringIO()) as output:
                self.assertEqual(inspect(root, "old"), 1)
            self.assertIn("0 of 1 works", output.getvalue())
            self.assertIn("timeout", output.getvalue())
            self.assertIn("Run completion: unconfirmed", output.getvalue())
            (root / "page.json").write_bytes(b"changed")
            with redirect_stdout(StringIO()), self.assertRaisesRegex(ValueError, "Checksum"):
                inspect(root, "old")
