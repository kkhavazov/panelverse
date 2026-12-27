"""Keep source-specific URLs, paging and SPARQL separate from storage."""
import re
from collections.abc import Iterable

SEARCH = "https://openlibrary.org/search.json"
SPARQL = "https://query.wikidata.org/sparql"


def work_id_from_key(key: str) -> str | None:
    work = key.split("/")[-1]
    return work if re.fullmatch(r"OL[0-9]+W", work) else None


def open_library(fetch, title, pages):
    for page in range(1, pages + 1):
        params = dict(title=title, page=page, limit=50,
                      fields="key,title,author_name,first_publish_year,edition_count")
        result = fetch("open_library", SEARCH, params)
        if result is None:
            break
        for row in result["docs"]:
            work = work_id_from_key(row.get("key", ""))
            if work is not None:
                yield work
        if not result["docs"] or page * 50 >= result.get("numFound", float("inf")):
            break


EDITION_PAGE_SIZE = 50


def select_edition_batch(work_ids: Iterable[str], after: str | None, limit: int) -> list[str]:
    """Select up to limit distinct work IDs in lexical order after an exclusive cursor."""
    result = []
    work_ids = sorted(set(work_ids))
    found = False
    if after is None:
        found = True
    for work_id in work_ids:
        if limit <= len(result):
            break
        if found:
            result.append(work_id)
            continue
        elif work_id == after:
            found = True
        elif work_id > after:
            found = True
            result.append(work_id)
        else:
            continue
    return result
            


def next_edition_offset(offset: int, received: int, total: int | None) -> int | None:
    """Return the next raw entry offset, or None when the page ends the sample."""
    if total is None:
        if received < EDITION_PAGE_SIZE:
            return None
        else:
            return offset + received
    elif offset + received >= total:
        return None
    elif received == 0:
        return None
    else:
        return offset + received


def fetch_edition_page(fetch, work_id: str, offset: int = 0):
    """Fetch one edition page for one Open Library work."""
    if not re.fullmatch(r"OL[0-9]+W", work_id):
        raise ValueError("Invalid work identifier")
    return fetch("open_library_editions", f"https://openlibrary.org/works/{work_id}/editions.json",
                 {"limit": EDITION_PAGE_SIZE, "offset": offset})


def fetch_edition_pages(fetch, work_id: str, max_pages: int) -> None:
    """Bound edition requests independently of the provider's reported size."""
    offset = 0
    for page in range(max_pages):
        payload = fetch_edition_page(fetch, work_id, offset)
        if payload is None or page + 1 == max_pages:
            return
        total = payload.get("size")
        if type(total) is not int or total < 0:
            total = None
        following = next_edition_offset(offset, len(payload["entries"]), total)
        if following is None:
            return
        offset = following


def edition_id_from_key(key: object) -> str | None:
    """Extract an edition ID from a canonical Open Library book key."""
    if not isinstance(key, str):
        return None
    key = str(key)
    result = None
    if key[:7] == "/books/" and key[-1] == "M" and key[7:9] == "OL" and re.fullmatch(r"[0-9]+", key[9:-1]):
        result = key[7:]
    return result


def wikidata(fetch, ids):
    works = sorted(set(ids))
    for start in range(0, len(works), 25):
        batch = works[start:start + 25]
        if not all(re.fullmatch(r"OL[0-9]+W", w) for w in batch):
            raise ValueError("Invalid work identifier")
        values = " ".join(f'"{w}"' for w in batch)
        query = f"""SELECT DISTINCT ?ol ?item ?itemLabel ?author ?authorLabel WHERE {{
  VALUES ?ol {{ {values} }}
  ?item wdt:P648 ?ol .
  OPTIONAL {{ ?item wdt:P50 ?author . }}
  SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". }}
}}"""
        result = fetch("wikidata", SPARQL, {"query": query, "format": "json"})
        if result is not None:
            yield from result["results"]["bindings"]
