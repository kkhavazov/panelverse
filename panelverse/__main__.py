import argparse
import json
import os
from pathlib import Path

import httpx

from .bronze import Bronze
from .sources import fetch_edition_page, open_library, wikidata


def ingest(client, titles, pages, root, refresh=False, *, edition_sample=False):
    bronze = Bronze(client, root, refresh)
    works = {w for title in titles for w in open_library(bronze.fetch, title, pages)}
    links = list(wikidata(bronze.fetch, works))
    if edition_sample and works:
        fetch_edition_page(bronze.fetch, min(works))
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
                        help="Fetch one edition page for the lexicographically first work ID")
    args = parser.parse_args()
    contact = os.getenv("PANELVERSE_CONTACT")
    if not contact or args.pages < 1:
        parser.error("Set PANELVERSE_CONTACT to your contact email and use positive pages")
    titles = args.title or json.loads(Path("config/titles.json").read_text())
    headers = {"User-Agent": f"PanelVerse/0.1 ({contact})", "Accept": "application/json"}
    with httpx.Client(headers=headers, timeout=35, follow_redirects=True) as client:
        stats = ingest(client, titles, args.pages, "data/bronze", args.refresh,
                       edition_sample=args.edition_sample)
    raise SystemExit(int(stats["errors"] > 0 or not stats["unique_works"]))
