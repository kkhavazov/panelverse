"""Build Silver work datasets from a verified Bronze run."""
import argparse
from collections.abc import Callable, Iterable, Iterator
from dataclasses import asdict, dataclass
from pathlib import Path
import re

import polars as pl

from .manifest import (
    completion_status,
    read_completion_count,
    read_events,
    read_payload,
    select_events,
)
from .sources import edition_id_from_key, work_id_from_key


@dataclass(frozen=True)
class WorkHit:
    run_id: str
    work_id: str
    request_key: str
    file_path: str
    row_index: int
    original_title: str | None
    normalized_title: str | None


@dataclass(frozen=True)
class WorkEdition:
    run_id: str
    work_id: str
    edition_id: str


@dataclass(frozen=True)
class WorkItemLink:
    run_id: str
    work_id: str
    item_uri: str


@dataclass(frozen=True)
class ItemAuthor:
    run_id: str
    item_uri: str
    author_uri: str


def normalize_title(value: str | None) -> str | None:
    """Normalize a display title without losing its language or spelling."""
    import unicodedata
    if value == None or value.isspace() or value == "":
        return None
    text = " ".join(value.split())
    return unicodedata.normalize("NFC", text)


def _read_source_events(root: Path, run_id: str, source: str) -> list[dict]:
    run = [event for event in read_events(root) if event["run_id"] == run_id]
    if not run:
        raise ValueError(f"Unknown run ID {run_id}")
    status = completion_status(read_completion_count(root, run_id), len(run))
    if status != "complete":
        raise ValueError(f"Run {run_id} completion: {status}")
    source_events = [event for event in run if event["source"] == source]
    if any(event["status"] == "failed" for event in source_events):
        name = {"open_library": "Open Library", "wikidata": "Wikidata",
                "open_library_editions": "Open Library edition"}[source]
        raise ValueError(f"Run {run_id} has failed {name} requests")
    return select_events(source_events, run_id)


def read_work_hits(root: Path, run_id: str) -> Iterator[WorkHit]:
    """Yield each valid work hit from a verified Open Library run."""
    for event in _read_source_events(root, run_id, "open_library"):
        for row_index, row in enumerate(read_payload(root, event)["docs"]):
            work_id = work_id_from_key(row["key"])
            if work_id is None:
                continue
            title = row.get("title")
            original_title = title if isinstance(title, str) else None
            yield WorkHit(
                run_id=run_id,
                work_id=work_id,
                request_key=event["request_key"],
                file_path=event["file_path"],
                row_index=row_index,
                original_title=original_title,
                normalized_title=normalize_title(original_title),
            )


def select_snapshot_hits(hits: Iterable[WorkHit]) -> list[WorkHit]:
    """Select one representative hit per run and work."""
    result = {}
    for hit in hits:
        new_tuple = (hit.run_id, hit.work_id)
        if not any((a,b) == new_tuple for a,b in result):
            result[(hit.run_id,hit.work_id)] = hit
        else:

            if result[new_tuple].normalized_title is None and hit.normalized_title is not None:
                result[new_tuple] = hit

    return list(result.values())
            


def build_work_snapshot(bronze_root: Path, silver_root: Path, run_id: str) -> Path:
    """Build and atomically replace one run's work_snapshot Parquet file."""
    return _build_work_dataset(
        bronze_root, silver_root, run_id, "work_snapshot", select_snapshot_hits,
    )


def select_lineage_hits(hits: Iterable[WorkHit]) -> list[WorkHit]:
    """Keep one hit per distinct Bronze evidence location within a run."""
    hits_dict = {}
    for hit in hits:
        new_tuple = (hit.run_id, hit.request_key, hit.file_path, hit.row_index)
        if not any((a,b,c,d) == new_tuple for a,b,c,d in hits_dict):
            hits_dict[(hit.run_id, hit.request_key, hit.file_path, hit.row_index)] = hit
    return list(hits_dict.values())


def build_work_hit_lineage(bronze_root: Path, silver_root: Path, run_id: str) -> Path:
    """Build and atomically replace one run's work_hit_lineage Parquet file."""
    return _build_work_dataset(
        bronze_root, silver_root, run_id, "work_hit_lineage", select_lineage_hits,
    )


def select_work_editions(
    run_id: str, pages: Iterable[tuple[str, list[dict]]],
) -> list[WorkEdition]:
    """Return distinct work-edition relationships in first-seen order."""
    results = {}
    for page in pages:
        for edit in page[1]:

            
            if edit == {} or "key" not in edit.keys():
                continue
            editions_id = edition_id_from_key(edit["key"])
            if editions_id == None:
                continue
            if (page[0],editions_id) in results.keys():
                continue
            temp = WorkEdition(
                run_id=run_id,
                work_id=page[0],
                edition_id=editions_id
            )
            
            results[(page[0],editions_id)] = temp
    return list(results.values())



def _edition_pages(bronze_root: Path, run_id: str, work_ids: set[str]):
    events = _read_source_events(bronze_root, run_id, "open_library_editions")
    if not events:
        raise ValueError(f"No edition pages requested for run {run_id}")
    for event in events:
        match = re.fullmatch(r"https://openlibrary\.org/works/(OL[0-9]+W)/editions\.json",
                             event["url"])
        if not match or match[1] not in work_ids:
            raise ValueError("Expected an edition page for a snapshot work")
        yield match[1], read_payload(bronze_root, event)["entries"]


def _snapshot_work_ids(silver_root: Path, run_id: str) -> set[str]:
    snapshot = pl.read_parquet(_dataset_path(silver_root, run_id, "work_snapshot"),
                               columns=["work_id", "run_id"], hive_partitioning=False)
    if any(value != run_id for value in snapshot["run_id"]):
        raise ValueError("Unexpected run ID in work_snapshot")
    return set(snapshot["work_id"])


def build_work_editions(bronze_root: Path, silver_root: Path, run_id: str) -> Path:
    pages = _edition_pages(bronze_root, run_id, _snapshot_work_ids(silver_root, run_id))
    rows = select_work_editions(run_id, pages)
    frame = pl.DataFrame([asdict(row) for row in rows], schema={
        "run_id": pl.String, "work_id": pl.String, "edition_id": pl.String,
    })
    return _write_partition(frame, _dataset_path(silver_root, run_id, "work_edition"))


def isbn13_checksum_valid(digits: str) -> bool:
    """Check the final digit of an already normalized 13-digit ISBN candidate."""
    if len(digits) != 13:
        return False
    last_digit = int(digits[-1])
    summ = 0
    for i, digit in enumerate(digits[:-1], 1):
        
        if i%2 == 1:
            summ += int(digit)
        else:
            summ += int(digit) * 3
    if (summ + last_digit) % 10 == 0:
        return True
    return False
    


def isbn10_checksum_valid(digits: str) -> bool:
    """Check a normalized ISBN-10 candidate, including a possible final X."""
    if len(digits) != 10:
        return False
    if digits[-1] == "X":
        last_digit = 10
    else:
        last_digit = int(digits[-1])
    summ = 0
    for i, digit in enumerate(digits[:-1]):
        if digit == "X":
            digit = 10
        else:
            digit = int(digit)
        summ += digit * (10-i)
    if (summ + last_digit) % 11 == 0:
        return True
    return False


def _isbn_values(entry: dict, field: str) -> Iterator[str]:
    values = entry.get(field)
    if not isinstance(values, list):
        return
    for value in values:
        if not isinstance(value, str):
            continue
        digits = value.replace("-", "").replace(" ", "")
        if field == "isbn_10":
            digits = digits.replace("x", "X")
            if re.fullmatch(r"[0-9]{9}[0-9X]", digits) and isbn10_checksum_valid(digits):
                yield digits
        elif re.fullmatch(r"97[89][0-9]{10}", digits) and isbn13_checksum_valid(digits):
            yield digits


def build_edition_isbn13(bronze_root: Path, silver_root: Path, run_id: str) -> Path:
    """Publish distinct validated ISBN-13s for observed work-edition pairs."""
    return _build_edition_isbns(bronze_root, silver_root, run_id, "isbn_13")


def build_edition_isbn10(bronze_root: Path, silver_root: Path, run_id: str) -> Path:
    """Publish distinct validated ISBN-10s for observed work-edition pairs."""
    return _build_edition_isbns(bronze_root, silver_root, run_id, "isbn_10")


def _build_edition_isbns(bronze_root: Path, silver_root: Path, run_id: str, field: str) -> Path:
    links = pl.read_parquet(_dataset_path(silver_root, run_id, "work_edition"),
                            hive_partitioning=False)
    if any(value != run_id for value in links["run_id"]):
        raise ValueError("Unexpected run ID in work_edition")
    pairs = set(links.select("work_id", "edition_id").iter_rows())
    pages = _edition_pages(bronze_root, run_id, _snapshot_work_ids(silver_root, run_id))
    rows = {}
    for work_id, entries in pages:
        for entry in entries:
            edition_id = edition_id_from_key(entry.get("key"))
            if edition_id is None or (work_id, edition_id) not in pairs:
                continue
            for isbn in _isbn_values(entry, field):
                rows[(run_id, edition_id, isbn)] = None
    frame = pl.DataFrame(list(rows), orient="row", schema={
        "run_id": pl.String, "edition_id": pl.String, field: pl.String,
    })
    dataset = "edition_isbn10" if field == "isbn_10" else "edition_isbn13"
    return _write_partition(frame, _dataset_path(silver_root, run_id, dataset))


def select_work_item_links(
    run_id: str, work_ids: set[str], bindings: Iterable[dict],
) -> list[WorkItemLink]:
    """Select distinct Wikidata item links for works in the run's snapshot."""
    links = []
    seen: set[WorkItemLink] = set()
    for binding in bindings:
        work_id = binding["ol"]["value"]
        if work_id not in work_ids:
            continue

        link = WorkItemLink(run_id, work_id, binding["item"]["value"])
        if link not in seen:
            seen.add(link)
            links.append(link)
    return links


def _read_bindings(bronze_root: Path, run_id: str) -> Iterator[dict]:
    for event in _read_source_events(bronze_root, run_id, "wikidata"):
        yield from read_payload(bronze_root, event)["results"]["bindings"]


def build_work_item_links(bronze_root: Path, silver_root: Path, run_id: str) -> Path:
    """Build one run's work_item_link dataset from its snapshot and Bronze bindings."""
    snapshot_path = _dataset_path(silver_root, run_id, "work_snapshot")
    snapshot = pl.read_parquet(snapshot_path, columns=["work_id"])
    bindings = _read_bindings(bronze_root, run_id)
    links = select_work_item_links(run_id, set(snapshot["work_id"]), bindings)
    frame = pl.DataFrame([asdict(link) for link in links], schema={
        "run_id": pl.String,
        "work_id": pl.String,
        "item_uri": pl.String,
    })
    path = _dataset_path(silver_root, run_id, "work_item_link")
    return _write_partition(frame, path)


def select_item_authors(
    run_id: str, item_uris: set[str], bindings: Iterable[dict],
) -> list[ItemAuthor]:
    """Select distinct author relationships for items linked in this run."""
    result = []
    for binding in bindings:
        if "author" not in binding.keys():
            continue
        elif binding["item"]["value"] in item_uris:
            temp = ItemAuthor(run_id=run_id,item_uri=binding["item"]["value"],author_uri=binding["author"]["value"])
            if temp in result:
                continue
            else:
                result.append(temp)
    return result



def build_item_authors(bronze_root: Path, silver_root: Path, run_id: str) -> Path:
    """Publish the author relationships for the run's linked items."""
    links_path = _dataset_path(silver_root, run_id, "work_item_link")
    links = pl.read_parquet(links_path, columns=["item_uri"])
    authors = select_item_authors(
        run_id, set(links["item_uri"]), _read_bindings(bronze_root, run_id),
    )
    frame = pl.DataFrame([asdict(author) for author in authors], schema={
        "run_id": pl.String,
        "item_uri": pl.String,
        "author_uri": pl.String,
    })
    return _write_partition(frame, _dataset_path(silver_root, run_id, "item_author"))


def _dataset_path(silver_root: Path, run_id: str, dataset: str) -> Path:
    if not run_id or Path(run_id).name != run_id or run_id == "..":
        raise ValueError("Run ID must be a single path component")
    return silver_root / dataset / f"run_id={run_id}" / "part.parquet"


def _build_work_dataset(
    bronze_root: Path,
    silver_root: Path,
    run_id: str,
    dataset: str,
    select_hits: Callable[[Iterable[WorkHit]], list[WorkHit]],
) -> Path:
    path = _dataset_path(silver_root, run_id, dataset)
    hits = select_hits(read_work_hits(bronze_root, run_id))
    frame = pl.DataFrame([asdict(hit) for hit in hits], schema={
        "run_id": pl.String,
        "work_id": pl.String,
        "request_key": pl.String,
        "file_path": pl.String,
        "row_index": pl.Int64,
        "original_title": pl.String,
        "normalized_title": pl.String,
    })
    return _write_partition(frame, path)


def _write_partition(frame: pl.DataFrame, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    try:
        frame.write_parquet(temp)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True, help="Bronze run to build")
    builders = {
        "work_snapshot": build_work_snapshot,
        "work_edition": build_work_editions,
        "edition_isbn13": build_edition_isbn13,
        "edition_isbn10": build_edition_isbn10,
        "work_hit_lineage": build_work_hit_lineage,
        "work_item_link": build_work_item_links,
        "item_author": build_item_authors,
    }
    parser.add_argument("--dataset", choices=builders, default="work_snapshot")
    args = parser.parse_args()
    try:
        build = builders[args.dataset]
        print(build(Path("data/bronze"), Path("data/silver"), args.run_id))
    except (OSError, ValueError, NotImplementedError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
