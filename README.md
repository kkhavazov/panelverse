# PanelVerse

**In progress — [PV-205](docs/roadmap.md): paginate edition samples.** The DuckDB report and dbt mart share the documented coverage query.

Optional `--edition-sample` adds one Bronze page for the lexicographically first work ID found. Multiple pages (`--edition-pages` above 1) await the offset selector. After building the same-run snapshot, build `--dataset work_edition`, then `--dataset edition_isbn13` and `--dataset edition_isbn10` separately with `uv run --frozen python -m panelverse.silver --run-id RUN_ID`. Run `uv run --frozen python -m unittest -v tests.test_editions` for the offline fixture.

Build a replayable catalog of work metadata with two public sources. Start from the repository root in each terminal. Use Python 3.12 and [uv](https://docs.astral.sh/uv/). No API key, database server or AI account is required.

## 1. Set up

After extracting the archive, enter the panelverse directory. The archive excludes Git history and all fetched data.

```bash
git init -b main
uv sync --frozen --python 3.12
uv run --frozen python -m unittest -v
```

The lock file pins the environment. The ingestion tests run offline with HTTPX MockTransport. Open tests/test_pipeline.py to see how synthetic responses simulate pagination, caching, updates, invalid data, throttling and batching.

## 2. Run one title

Use a real project contact for the User-Agent. Set it in the current terminal only.

```bash
export PANELVERSE_CONTACT="you@example.org"
uv run --frozen python -m panelverse --title Dune
uv run --frozen python -m panelverse.inspect_run
```

In PowerShell use `$env:PANELVERSE_CONTACT="you@example.org"`. All other uv commands are the same.

Read panelverse/__main__.py first. The ingest function collects distinct work IDs, asks Wikidata for links and prints a summary. One command runs both steps. Failure of an individual request is logged and the process continues with the remaining inputs. The CLI exits nonzero for failed requests or no work IDs. Zero Wikidata links can be a valid result.

## 3. Trace an Open Library page

Read open_library in panelverse/sources.py. It requests up to 50 works per page with explicit fields. The title is a search term, so a Dune query can return many different works. The generator strips /works/ from each key and yields only work identifiers ending in W. A missing author or title stays missing in the raw data. ISBNs belong to editions, which are outside this first milestone.

[Search documentation](https://openlibrary.org/dev/docs/api/search) · [API etiquette](https://openlibrary.org/developers/api)

## 4. Trace a Wikidata batch

In the same module, wikidata sorts the IDs and groups them into batches of 25. Stable order keeps the request keys reproducible. The SPARQL VALUES clause restricts each query to those work IDs. P648 is the Open Library identifier and P50 is the author. OPTIONAL keeps items without authors. A binding is one query result row. Several authors or Wikidata items can produce several rows per work. An absent P648 link means the relationship is unknown.

[Wikidata query editor](https://query.wikidata.org/) · [P648](https://www.wikidata.org/wiki/Property:P648)

## 5. Inspect and replay Bronze

Open panelverse/bronze.py. The request key identifies a URL and its parameters. The response hash identifies the exact JSON bytes returned by HTTPX after transport decoding. Each accepted new version is written via a temporary file and atomic rename under data/bronze/source=.../ingestion_date=.../. The JSONL manifest appends one event per logical request, including failures. It does not record every retry.

```bash
uv run --frozen python -m panelverse --title Dune
uv run --frozen python -m panelverse.inspect_run
uv run --frozen python -m panelverse --title Dune --refresh
```

The second identical run should show cached events. Refresh contacts both providers and saves a new version only for changed bytes. Even a change in JSON ordering counts. The inspector verifies checksums and prints up to five example links from the most recent run. Do not concatenate every historical JSON file to count works. Use the manifest for a single run and deduplicate by work ID.

## 6. Run the seed list and commit

```bash
uv run --frozen python -m panelverse
uv run --frozen python -m panelverse.inspect_run
git add .gitignore README.md config panelverse tests pyproject.toml uv.lock
git commit -m "Ingest Open Library works and Wikidata links with replayable Bronze storage"
```

Edit config/titles.json to change the 12 search terms. To test pagination, try `--title Berserk --title Watchmen --pages 2`. Larger page limits increase traffic. Use published dumps for bulk data. A 500-work target depends on search coverage and overlap.

## Operating limits

Run one process at a time. This local cache has no expiry. Use --refresh for new source data. The inspector reads the latest run, which may be partial if interrupted. A new run can reuse completed pages. A failing request with a previous good cache requires --refresh to retry live. There are four attempts for transient network failures and selected HTTP statuses, with backoff and Retry-After support. Check failed events for errors. Invalid payloads are logged and excluded from the raw catalog. Data and environment files are ignored by Git.

## 7. Build Silver and report coverage

Replace `RUN_ID` with a completed ID from `uv run --frozen python -m panelverse.inspect_run --list-runs`. Build each Silver dataset for that same run:

```bash
uv run --frozen python -m panelverse.silver --run-id RUN_ID
uv run --frozen python -m panelverse.silver --run-id RUN_ID --dataset work_hit_lineage
uv run --frozen python -m panelverse.silver --run-id RUN_ID --dataset work_item_link
uv run --frozen python -m panelverse.silver --run-id RUN_ID --dataset item_author
```

Run `uv run --frozen python -m panelverse.gold --run-id RUN_ID` for a JSON report. DuckDB queries the snapshot and link Parquet partitions directly.

To materialize the selected run in `data/panelverse.duckdb`, replace `RUN_ID` below. The dbt model `run_coverage` replaces the previous report with one row for the selected run. If a link has no snapshot work in the same run, `dbt build` skips the downstream report. Check the report's `run_id` before using an existing table after a failed build.

```bash
uv run --frozen dbt build --profiles-dir . --vars '{"run_id":"RUN_ID"}'
```

## Working with a coding agent

Start with [project instructions](AGENTS.md) and [skill examples](SKILLS.md). Review [data contracts](docs/data-contracts.md) and [the backlog](docs/roadmap.md) before extending the pipeline. The GitHub Actions workflow runs the offline tests on pushes and pull requests.
# panelverse
