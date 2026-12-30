# PV-302 · Preview provider inputs offline (in progress)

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

**Completed — PV-205 edition pagination:** Offsets advance by raw entries received. Tests cover known and unknown totals, nonstandard page sizes, bounded requests and cached Silver replay.

**Completed — PV-205 edition batches:** The ingestion CLI selects bounded, distinct work IDs in lexical order. Manual continuation works even when the previous cursor is absent. Offline tests verify multi-work Silver output.

**Completed — PV-301 title search keys:** Local search normalizes compatibility characters before case folding. Offline tests verify styled capitals, multilingual titles, missing keys and preservation of same-title works.

**Completed — PV-301 batch lookup:** Repeated `--title` queries share a single title index. Tests verify collisions, missing titles, repeat queries and snapshot order.

**Completed — PV-301 candidate recall:** The CLI evaluates distinct labeled pairs. Tests cover empty labels, duplicate labels, misses, extra candidates and wrong-query hits.

**Completed — PV-301 multilingual retrieval:** The offline Wikidata reader uses labels and aliases without identifier claims. Candidate lists retain distinct works in first-hit order across overlapping title groups.

**Completed — PV-301 retrieval comparison:** The CLI compares labeled pairs on the same queries, reporting both recall values and counts of recovered and lost pairs. Unlabeled candidates do not affect these counts.

**Completed — PV-301 candidate workload:** `--workload` reports zero, one and multiple candidates per query for both strategies, including unlabeled candidates and queries with no results.

**Completed — PV-301 title similarity:** Jaccard scoring ranks partial title matches with deterministic ties. Offline fixtures verify retrieval, recall and workload; live catalog quality remains unmeasured.

**Completed — PV-302 volume evidence:** Explicit trailing volume numbers produce conflict, agreement or unknown evidence. Offline CLI checks confirm that malformed markers stay unknown.

**Completed — PV-302 review queue:** The CLI prioritizes explicit volume conflicts and preserves similarity rank inside each review group. Unknown volumes remain distinct from agreement.

**Completed — PV-302 work-pair baseline:** `rules_v1` gives explicit volume conflicts precedence over title and author evidence. Offline checks cover missing authors, normalized titles and abstention.

**Completed — PV-302 work-pair metrics:** `--metrics` reports false matches, precision on resolved positive proposals and review rate across all pairs. Unresolved labels do not count as false matches.

**Completed — PV-302 mock proposals:** Offline replay validates decisions and confidence, keeps missing responses in review and overrides positive matches with conflicting volumes. The CLI reports `mock_v1` metrics without merging links.

**Completed — PV-302 paired comparison:** `--compare-rules` reports both methods' metrics and counts pairs entering and leaving review. Offline checks verify that identical review rates can hide changes in the reviewed pairs.

**Completed — PV-302 work match recall:** `--match-recall` measures known matches found by each method. Offline tests distinguish no known positives from missing all positives and keep abstentions in the denominator.

**Completed — PV-302 confidence threshold:** `--min-confidence` accepts finite values from 0 to 1 inclusive. Offline CLI checks verify that only mock decisions change and explicit thresholds appear in metrics.

**Completed — PV-302 offline sweep:** The CLI compares distinct thresholds in ascending order on the same saved responses. Tests verify independent result rows even when a callback reuses its dictionary.

**Completed — PV-302 split audit:** `--audit-splits` reports shared group IDs in sorted order, including series found on opposite sides of different pairs.

**Completed — PV-302 overlap impact:** `--impact` counts each affected held-out pair once, including repeated group combinations under distinct pair IDs.

**Completed — PV-302 strict split audit:** `--fail-on-overlap` preserves the audit JSON and exits 1 on overlap, 0 for disjoint groups. Invalid inputs exit 2.

**Your part:** Implement `provider_work` in `panelverse/resolution.py` following the [provider preview contract](data-contracts.md#pv-302-provider-preview).

```bash
uv run --frozen python -m unittest -v tests.test_resolution.ProviderPreview
uv run --frozen python -m unittest -v
```

The two preview checks currently raise `NotImplementedError`.

## Implementation backlog

Week 1 includes Open Library search, batched Wikidata lookups, cached Bronze storage, inspection and offline tests. The following tickets are planned.

| Ticket | Deliverable | Acceptance check |
|---|---|---|
| PV-201 (done) | Read an explicit run from the manifest | Include cached pages, surface failures and reject checksum mismatches |
| PV-202 (done) | Record and reconcile run completion and expected request counts | An interrupted run cannot appear complete |
| PV-203 (done) | Normalize work titles and author links to Parquet | Preserve multilingual text and lineage, rerun without duplicates |
| PV-204 (done) | Build DuckDB and dbt coverage mart | Verify the fixture in data-contracts.md and a zero denominator |
| PV-205 (done) | Fetch editions separately | Validate ISBNs and retain parent work IDs |
| PV-301 (done) | Generate independent match candidates | Measure retrieval recall on labeled examples |
| PV-302 | Evaluate rules and optional AI providers | Compare on the same held-out pairs with no automatic merges |
| PV-401 | Add orchestration and dashboard | Rebuild one run and show coverage, failures and freshness |
