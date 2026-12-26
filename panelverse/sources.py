"""Keep source-specific URLs, paging and SPARQL separate from storage."""
import re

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


def fetch_edition_page(fetch, work_id: str):
    """Fetch the first edition page for one Open Library work."""
    if not re.fullmatch(r"OL[0-9]+W", work_id):
        raise ValueError("Invalid work identifier")
    return fetch("open_library_editions", f"https://openlibrary.org/works/{work_id}/editions.json",
                 {"limit": 50, "offset": 0})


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
