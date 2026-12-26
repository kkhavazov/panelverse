"""List runs or audit a run without contacting either source."""
import argparse
from collections import Counter
from pathlib import Path

from .manifest import (
    completion_status,
    read_completion_count,
    read_events,
    read_payload,
    select_events,
)
from .sources import edition_id_from_key, work_id_from_key


def inspect(root, run_id=None, list_runs=False):
    events = read_events(root)
    if not events:
        raise ValueError("Empty manifest")
    if list_runs:
        for key, count in Counter(e["run_id"] for e in events).items():
            print(key, count, "requests")
        return 0

    run = events[-1]["run_id"] if run_id is None else run_id
    audit = [event for event in events if event["run_id"] == run]
    if not audit:
        raise ValueError(f"Unknown run ID {run}")
    completion = completion_status(read_completion_count(root, run), len(audit))
    states = Counter(event["status"] for event in audit)
    for event in audit:
        if event["status"] == "failed":
            print(event["error"])

    titles, items = {}, {}
    for event in select_events(events, run):
        payload = read_payload(root, event)
        if event["source"] == "open_library":
            for doc in payload["docs"]:
                work = work_id_from_key(doc["key"])
                if work is not None:
                    titles[work] = doc.get("title", "?")
        elif event["source"] == "open_library_editions":
            editions = {edition_id_from_key(entry.get("key")) for entry in payload["entries"]}
            editions.discard(None)
            print(event["url"], len(editions), "distinct editions on page")
        else:
            for row in payload["results"]["bindings"]:
                items.setdefault(row["ol"]["value"], set()).add(row["item"]["value"])
    linked = sorted(titles.keys() & items.keys())
    print(run, dict(states))
    print(f"Run completion: {completion}")
    print(f"{len(linked)} of {len(titles)} works have Wikidata links")
    for work in linked[:5]:
        print(work, titles[work], sorted(items[work]))
    return states["failed"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--list-runs", action="store_true")
    mode.add_argument("--run-id", help="Audit a specific run")
    args = parser.parse_args()
    try:
        failures = inspect(Path("data/bronze"), args.run_id, args.list_runs)
    except (OSError, ValueError, NotImplementedError) as exc:
        parser.error(str(exc))
    raise SystemExit(int(failures > 0))
