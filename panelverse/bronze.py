import hashlib
import json
import time
import uuid
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path

import httpx


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def retry_delay(value, attempt):
    delay = 2 ** attempt
    if value:
        try:
            delay = max(delay, int(value))
        except ValueError:
            try:
                delay = max(delay, parsedate_to_datetime(value).timestamp() - time.time())
            except (TypeError, ValueError, OverflowError):
                pass
    return delay


class Bronze:
    def __init__(self, client, root, refresh=False):
        self.client = client
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.manifest = self.root / "manifest.jsonl"
        self.run = uuid.uuid4().hex
        self.refresh = refresh
        self.cache = {}
        self.errors = 0
        self.request_count = 0
        self.last = {}
        if self.manifest.exists():
            for line in self.manifest.read_text().splitlines():
                event = json.loads(line)
                if event["status"] == "saved":
                    self.cache[event["request_key"]] = event

    def request(self, source, url, params):
        if source == "open_library_editions":
            source = "open_library"  # Both endpoints share the same provider rate limit.
        for attempt in range(4):
            wait = self.last.get(source, -10) + 1.1 - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self.last[source] = time.monotonic()
            try:
                response = self.client.get(url, params=params)
                response.raise_for_status()
                return response.content
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code not in (408, 429, 500, 502, 503, 504) or attempt == 3:
                    raise
                time.sleep(retry_delay(exc.response.headers.get("Retry-After"), attempt))
            except httpx.TransportError:
                if attempt == 3:
                    raise
                time.sleep(2 ** attempt)

    def fetch(self, source, url, params):
        key = digest(json.dumps([url, params], sort_keys=True).encode())
        now = datetime.now(UTC)
        event = dict(run_id=self.run, source=source, ingested_at=now.isoformat(),
                     request_key=key, url=url, params=params)
        previous = self.cache.get(key)
        path = self.root / previous["file_path"] if previous else None
        cached = path.read_bytes() if path and path.is_file() else None
        valid = cached is not None and digest(cached) == previous["response_hash"]
        try:
            hit = valid and not self.refresh
            raw = cached if hit else self.request(source, url, params)
            data = json.loads(raw)
            if source == "open_library_editions":
                rows = data["entries"]
            else:
                rows = data["docs"] if source == "open_library" else data["results"]["bindings"]
            if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
                raise ValueError("Expected a list of objects")
            for row in rows:
                if source == "open_library":
                    if not isinstance(row.get("key"), str):
                        raise ValueError("Missing Open Library key")
                elif source == "wikidata" and (
                    not isinstance(row["ol"]["value"], str) or not isinstance(row["item"]["value"], str)
                ):
                    raise ValueError("Invalid Wikidata binding")
            status = "cached" if hit else "unchanged"
            if not valid or raw != cached:
                status = "saved"
                folder = self.root / f"source={source}" / f"ingestion_date={now.date()}"
                folder.mkdir(parents=True, exist_ok=True)
                path = folder / f"{self.run}_{key}.json"
                temp = path.with_suffix(".tmp")
                temp.write_bytes(raw)
                temp.replace(path)
            event.update(status=status, record_count=len(rows), response_hash=digest(raw),
                         file_path=str(path.relative_to(self.root)))
            self.cache[key] = event
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
            self.errors += 1
            event.update(status="failed", error=str(error), record_count=0)
            data = None
        with self.manifest.open("a", encoding="utf-8") as log:
            log.write(json.dumps(event) + "\n")
        self.request_count += 1
        print(json.dumps({k: event[k] for k in ("source", "status", "record_count", "error") if k in event}))
        return data

    def finish_run(self) -> None:
        """Publish the completion record after the final manifest append."""
        data = {"run_id": self.run, "request_count": self.request_count}
        Path(f"{self.root}/runs").mkdir(parents=True, exist_ok=True)
        path = Path(f"{self.root}/runs/{self.run}.json")
        
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(data), encoding="utf-8")
        temp.replace(path)
