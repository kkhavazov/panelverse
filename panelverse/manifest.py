"""Shared Bronze manifest access for inspection and future Silver builds."""
import json
from pathlib import Path

from .bronze import digest


def read_events(root: Path) -> list[dict]:
    path = root / "manifest.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def read_payload(root: Path, event: dict) -> dict:
    """Read a usable manifest event's payload after verifying its bytes."""
    raw = (root / event["file_path"]).read_bytes()
    if digest(raw) != event["response_hash"]:
        raise ValueError(f"Checksum mismatch for {event['file_path']}")
    return json.loads(raw)


def select_events(events: list[dict], run_id: str) -> list[dict]:
    """Return usable events for the requested run, preserving order and inputs."""
    return [event for event in events if event["run_id"] == run_id and (event["status"] == "saved" or event["status"] == "unchanged" or event["status"] == "cached")]


def read_completion_count(root: Path, run_id: str) -> int | None:
    """Read the expected manifest row count, if the run published one."""
    path = root / "runs" / f"{run_id}.json"
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None

    record = json.loads(text)
    if not isinstance(record, dict) or record.get("run_id") != run_id:
        raise ValueError(f"Invalid completion record for run {run_id}")
    count = record.get("request_count")
    if type(count) is not int or count < 0:
        raise ValueError(f"Invalid request count in completion record for run {run_id}")
    return count


def completion_status(expected_count: int | None, observed_count: int) -> str:
    """Classify completion after comparing the record with the manifest."""
    if expected_count != None:
        if expected_count == observed_count:
            return "complete"
        else:
            return "count mismatch"
    return "unconfirmed"
