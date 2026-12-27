import argparse
import json
import os
from pathlib import Path

import httpx

from .bronze import Bronze
from .sources import fetch_edition_pages, open_library, select_edition_batch, wikidata, work_id_from_key


def ingest(client, titles, pages, root, refresh=False, *, edition_sample=False, edition_pages=1,
           edition_works=None, edition_after=None):
    bronze = Bronze(client, root, refresh)
    works = {w for title in titles for w in open_library(bronze.fetch, title, pages)}
    links = list(wikidata(bronze.fetch, works))
    if edition_works is not None:
        batch = select_edition_batch(works, edition_after, edition_works)
        for work_id in batch:
            fetch_edition_pages(bronze.fetch, work_id, edition_pages)
    elif edition_sample and works:
        fetch_edition_pages(bronze.fetch, min(works), edition_pages)
    summary = dict(run_id=bronze.run, unique_works=len(works), bindings=len(links),
                   linked_works=len({row["ol"]["value"] for row in links} & works),
                   errors=bronze.errors)
    if edition_works is not None:
        summary["edition_work_count"] = len(batch)
        if batch and not bronze.errors:
            summary["last_edition_work"] = batch[-1]
    bronze.finish_run()
    print(json.dumps(summary))
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--title", action="append")
    parser.add_argument("--pages", type=int, default=1)
    parser.add_argument("--refresh", action="store_true")
    editions = parser.add_mutually_exclusive_group()
    editions.add_argument("--edition-sample", action="store_true",
                          help="Sample editions for the lexicographically first work ID")
    editions.add_argument("--edition-works", type=int, help="Maximum works in an edition batch")
    parser.add_argument("--edition-after", help="Exclusive Open Library work ID cursor for a batch")
    parser.add_argument("--edition-pages", type=int, default=1,
                        help="Maximum edition pages per selected work (default: 1)")
    args = parser.parse_args()
    if args.edition_works is not None and args.edition_works < 1:
        parser.error("--edition-works must be positive")
    if args.edition_after is not None and (
        args.edition_works is None or work_id_from_key(args.edition_after) != args.edition_after
    ):
        parser.error("--edition-after requires --edition-works and a bare work ID")
    if args.edition_pages < 1 or (args.edition_pages != 1 and not (args.edition_sample or args.edition_works)):
        parser.error("Use positive --edition-pages with --edition-sample or --edition-works")
    contact = os.getenv("PANELVERSE_CONTACT")
    if not contact or args.pages < 1:
        parser.error("Set PANELVERSE_CONTACT to your contact email and use positive pages")
    titles = args.title or json.loads(Path("config/titles.json").read_text())
    headers = {"User-Agent": f"PanelVerse/0.1 ({contact})", "Accept": "application/json"}
    with httpx.Client(headers=headers, timeout=35, follow_redirects=True) as client:
        stats = ingest(client, titles, args.pages, "data/bronze", args.refresh,
                       edition_sample=args.edition_sample, edition_pages=args.edition_pages,
                       edition_works=args.edition_works, edition_after=args.edition_after)
    raise SystemExit(int(stats["errors"] > 0 or not stats["unique_works"]))
