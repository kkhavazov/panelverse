---
name: panelverse-ingestion
description: Maintain PanelVerse Open Library and Wikidata connectors, Bronze caching, manifest auditing, request retries and offline ingestion tests. Use for source changes or diagnosing missing raw data.
---

# Trace an ingestion run

Follow AGENTS.md. Work in production modules with real callers and repository tests. Complete independent wiring while the learner owns the key logic. Use the checklist below as a reference for one task at a time. Leave retry classification or pagination termination to the learner. Provide a mocked response sequence. Stop at the learner TODO. Review attempts with hints. Only reveal a solution on explicit request for this task.

1. Inspect panelverse/sources.py, bronze.py, __main__.py, inspect_run.py and tests/test_pipeline.py. Identify whether the issue concerns search results, transport, cached bytes or join coverage.
2. Reproduce with HTTPX MockTransport and a temporary root. Include the provider response envelope. Use docs for Open Library and results.bindings for Wikidata.
3. Preserve title paging, stable batch ordering, validated work IDs and P648 lookups. A result like /works/OL9M is an edition even under the works path. Keep optional P50 values optional.
4. When adding a provider, separate the query, payload validation and inspector dispatch. Both Bronze and the inspector currently assume the second provider is Wikidata. Update both before accepting a third.
5. Exercise success, empty results and malformed responses. For cache edits, check first save, replay with zero requests, unchanged refresh, changed refresh and damaged cache recovery. Assert raw bytes and event counts.
6. Run the offline suite in AGENTS.md. For live investigations, report failed requests separately from empty pages. Compare distinct IDs and binding rows separately. Check whether stale cached pages explain apparent gaps before refreshing.
