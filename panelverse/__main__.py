import argparse
import json
import os
from pathlib import Path

import httpx

from .bronze import Bronze
from .sources import fetch_edition_pages, open_library, wikidata


def ingest(client, titles, pages, root, refresh=False, *, edition_sample=False, edition_pages=1):
    bronze = Bronze(client, root, refresh)
    works = {w for title in titles for w in open_library(bronze.fetch, title, pages)}
    links = list(wikidata(bronze.fetch, works))
    if edition_sample and works:
        fetch_edition_pages(bronze.fetch, min(works), edition_pages)
    summary = dict(run_id=bronze.run, unique_works=len(works), bindings=len(links),
                   linked_works=len({row["ol"]["value"] for row in links} & works),
                   errors=bronze.errors)
    bronze.finish_run()
    print(json.dumps(summary))
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--title", action="append")
    parser.add_argument("--pages", type=int, default=1)
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--edition-sample", action="store_true",
                        help="Sample editions for the lexicographically first work ID")
    parser.add_argument("--edition-pages", type=int, default=1,
                        help="Maximum pages with --edition-sample (default: 1)")
    args = parser.parse_args()
    if args.edition_pages < 1 or (args.edition_pages != 1 and not args.edition_sample):
        parser.error("Use a positive --edition-pages value with --edition-sample")
    contact = os.getenv("PANELVERSE_CONTACT")
    if not contact or args.pages < 1:
        parser.error("Set PANELVERSE_CONTACT to your contact email and use positive pages")
    titles = args.title or json.loads(Path("config/titles.json").read_text())
    headers = {"User-Agent": f"PanelVerse/0.1 ({contact})", "Accept": "application/json"}
    with httpx.Client(headers=headers, timeout=35, follow_redirects=True) as client:
        stats = ingest(client, titles, args.pages, "data/bronze", args.refresh,
                       edition_sample=args.edition_sample, edition_pages=args.edition_pages)
    raise SystemExit(int(stats["errors"] > 0 or not stats["unique_works"]))
