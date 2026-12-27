# PV-205 · Paginate edition samples (in progress)

**Completed — PV-201:** The inspector uses the same selector for latest and explicit runs. Offline tests verify that both modes agree for the latest run, cached pages count, failed requests stay visible, and modified files fail checksum validation.

**Completed — PV-202:** Ingestion atomically publishes a completion record after finalization. The inspector reconciles its count with the manifest and reports completion separately from request errors and coverage.

**Completed — PV-203 title staging:** Silver verifies Bronze payloads, preserves source titles and lineage, and produces Unicode-normalized display titles. Empty and whitespace-only titles normalize to null.

**Completed — PV-203 work snapshot:** Silver builds one Parquet row per run and work, selecting a whole representative hit and retaining its source location. Offline tests verify title preference, run isolation and idempotent rebuilds.

**Completed — PV-203 work-hit lineage:** Silver persists distinct Bronze evidence locations, including evidence reused from cached responses, in a separate Parquet partition.

**Completed — PV-203 work-item links:** Silver restricts links to snapshot works and retains distinct Wikidata items without counting the same link twice for multiple authors.

**Completed — PV-203 item authors:** Silver preserves distinct authors per linked item, skips absent author bindings and replaces the same Parquet partition on rebuild.

**Completed — PV-204 coverage query:** The CLI and dbt use `panelverse/coverage.sql`. Offline tests verify distinct work counts, unlinked works and null coverage for empty snapshots.

**Completed — PV-204 referential integrity:** `orphan_work_links` reports each link missing a same-run work. Offline tests verify multiple items, wrong-run links and a blocked downstream report during `dbt build`.

**Completed — PV-204 documentation:** The dbt manifest includes the coverage definition, scale and empty snapshot behavior. Offline checks verify the report's dependency on the coverage model.

**Completed — PV-205 edition keys:** `edition_id_from_key` validates canonical book keys. The inspector counts distinct editions without changing Bronze record counts.

**Completed — PV-205 work-edition relationships:** Silver preserves first-seen distinct work-edition pairs across pages, including multiple parents, and replaces the same partition on cached rebuilds.

**Completed — PV-205 ISBN-13:** The validator handles a zero check digit and rejects the tested digit swap. Offline builds verify normalization, deduplication and repeatable Parquet output.

**Completed — PV-205 ISBN-10:** Silver validates numeric and X check digits, preserves leading zeros and rebuilds the edition ISBN-10 partition without duplicates.

**Your part:** Implement `next_edition_offset` in `panelverse/sources.py` following the [edition paging contract](data-contracts.md#pv-205-edition-sample). The ingestion CLI handles the request cap and passes raw page counts.

```bash
uv run --frozen python -m unittest -v tests.test_editions
uv run --frozen python -m unittest -v
```

The offset and multi-page cache replay tests currently raise `NotImplementedError`.

## Implementation backlog

Week 1 includes Open Library search, batched Wikidata lookups, cached Bronze storage, inspection and offline tests. The following tickets are planned.

| Ticket | Deliverable | Acceptance check |
|---|---|---|
| PV-201 (done) | Read an explicit run from the manifest | Include cached pages, surface failures and reject checksum mismatches |
| PV-202 (done) | Record and reconcile run completion and expected request counts | An interrupted run cannot appear complete |
| PV-203 (done) | Normalize work titles and author links to Parquet | Preserve multilingual text and lineage, rerun without duplicates |
| PV-204 (done) | Build DuckDB and dbt coverage mart | Verify the fixture in data-contracts.md and a zero denominator |
| PV-205 | Fetch editions separately | Validate ISBNs and retain parent work IDs |
| PV-301 | Generate independent match candidates | Measure retrieval recall on labeled examples |
| PV-302 | Evaluate rules and optional AI providers | Compare on the same held-out pairs with no automatic merges |
| PV-401 | Add orchestration and dashboard | Rebuild one run and show coverage, failures and freshness |
