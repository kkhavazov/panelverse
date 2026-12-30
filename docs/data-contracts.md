# Data contracts

## Current Bronze contract

Each line of data/bronze/manifest.jsonl represents a logical request. Retries occur inside that request. All events carry run_id, source, ingested_at, request_key, url, params, status and record_count.

| Status | Meaning |
|---|---|
| saved | A new file was stored |
| cached | Previously saved bytes passed their checksum and were reused |
| unchanged | A new HTTP response matched the cached bytes |
| failed | An error was recorded. No usable file is promised |

Successful events have file_path relative to the Bronze root and response_hash over the stored bytes. Select by run_id, including cached and unchanged events. Never infer run membership from the folder date. The manifest has no completion marker. Missing pages or interrupted runs can yield partial results even without failed events.

Open Library docs are search hits. The same key may recur across queries. Accept work IDs matching OL followed by digits and W. Wikidata results.bindings rows can repeat the same ol.value and item.value with different authors. Retain all distinct item links. Source names are open_library and wikidata.

## PV-202 completion record

The `runs/<run_id>.json` file, relative to the Bronze root, holds one JSON object with `run_id` and `request_count`. The count is the expected number of manifest rows for this run once the ingestion code reaches finalization. It includes cached and failed requests, with retries still grouped into one logical request. For example, a run that logs one cached and one failed request has `request_count: 2`.

Ingestion publishes the record atomically after the final manifest append. The inspector rejects malformed records. Its completion status contract is:

| Completion record | Manifest rows for the run | Status |
|---|---|---|
| Absent, including for runs created before PV-202 | Any count | `unconfirmed` |
| Present | Matches the record's `request_count` | `complete` |
| Present | Fewer or more than `request_count` | `count mismatch` |

Completion and success are separate: request failures remain visible and affect the inspector exit status even when the run is complete.

## PV-203 Silver work hits

The work reader takes an explicit, reconciled Bronze run with no failed Open Library requests. It checksum-verifies each selected Open Library payload, including cached files. One staged hit represents one valid work row in a logical request. Preserve `run_id`, `work_id`, `request_key`, `file_path` and `row_index` (zero-based within `docs`). Keep repeated hits here; the snapshot will deduplicate separately.

Keep `original_title` verbatim when it is a string; missing or non-string input is null. The `normalized_title` is still a display title: use Unicode NFC, trim leading and trailing whitespace, and collapse each internal run of Unicode whitespace to a single space. Preserve case, punctuation and multilingual text. Null, empty or whitespace-only titles normalize to null.

## PV-203 work snapshot

Select one whole hit per `(run_id, work_id)`. Prefer a hit with a non-null normalized title. If multiple hits have one, keep the first; if none have one, keep the first hit. Return keys in first-seen order, even when a later hit supplies the selected title. Keep the original and normalized title and the selected hit's lineage together. An empty input produces no rows.

The CLI publishes `work_snapshot/run_id=<run_id>/part.parquet` under `data/silver/`. Rebuilding the same run replaces the file rather than appending.

## PV-203 work-hit lineage

One row per `(run_id, request_key, file_path, row_index)`. Several hits for the same `work_id` are separate evidence if they differ on any part of this key. A repeated manifest reference to the same request, file and row within a run does not create new evidence; keep the first whole hit for that key and preserve first-seen order. An empty input yields no rows. Keep the source title, normalized title and work ID with each hit.

The `work_hit_lineage` dataset writes `work_hit_lineage/run_id=<run_id>/part.parquet` under `data/silver/`. Each rebuild replaces that file and does not write the snapshot. The request manifest remains the record of all logical requests, including multiple uses of the same evidence.

## PV-203 work-item links

Read only checksum-verified Wikidata bindings from the same reconciled run as the Silver work snapshot. A failed Wikidata request blocks this build; a successful request with zero bindings does not. Each binding supplies an Open Library work ID at `ol.value` and a Wikidata item URI at `item.value`. Only include work IDs in the snapshot. Emit one `WorkItemLink` per `(run_id, work_id, item_uri)` in first-seen order, preserving the full item URI. A missing author does not invalidate a link, and repeated author bindings cannot add copies of it.

The CLI publishes `work_item_link/run_id=<run_id>/part.parquet` under `data/silver/`. Build `work_snapshot` for the same run first. A rebuild replaces the link file. Author relationships will use their own grain in `item_author`.

## PV-203 item authors

For items in this run's `work_item_link` partition, retain one `ItemAuthor` per `(run_id, item_uri, author_uri)` in first-seen order. Preserve the full `item.value` and `author.value` URIs. The same relationship can recur under several Open Library work IDs. Distinct authors on an item and distinct items by an author each need their own rows. A missing optional `author` binding supplies no relationship. No qualifying bindings means an empty list.

Build `item_author` after `work_item_link`. The CLI replaces `item_author/run_id=<run_id>/part.parquet` under `data/silver/` using the same run's verified Wikidata payloads.

## PV-204 Gold coverage

The DuckDB views `work_snapshot` and `work_item_link` each contain one selected run. Return exactly one row with columns `total_works`, `linked_works`, `coverage` in that order. The CLI attaches the run ID. Count distinct snapshot works and distinct snapshot works with at least one item link. Express coverage as a fraction from 0 to 1. An empty snapshot yields `(0, 0, NULL)`; a nonempty snapshot with no links has zero coverage. Missing partitions are errors, not empty datasets.

The dbt table `run_coverage` adds `run_id` and materializes only the selected run. Every link must reference a snapshot row with the same `(run_id, work_id)`. The singular test `orphan_work_links` returns `run_id`, `work_id`, `item_uri` from each offending link, in that column order. Valid data returns zero rows. An unlinked snapshot work is valid.

## PV-205 edition sample

`--edition-sample` starts at offset zero for the lexicographically first discovered work ID. The Bronze source `open_library_editions` retains the parent work in the request URL and counts all raw `entries`, including duplicates and missing keys. Inspection counts distinct valid edition IDs on each page separately. Accept only complete `/books/OL123M`-style strings with one or more ASCII digits. Return the bare ID (`OL123M`) or `None` for invalid input. A work key is never an edition key.

`--edition-pages` caps requests (default one), with 50 entries requested per page. Offsets count raw entries, not valid or distinct editions. An empty page always ends paging. With a known total (`size`), stop at or beyond that total, allowing short intermediate pages. With unknown total, a short page ends paging. Failed requests stop the sample and remain in the manifest.

`work_edition` records observed relationships, not a complete edition catalog. Each page supplies a snapshot work ID from its request URL and a list of raw entries. Emit one `WorkEdition(run_id, work_id, edition_id)` per distinct triple in first-seen order across pages. Ignore invalid or absent edition keys. Keep different parent associations even when the same edition ID appears under both. A successful empty page yields no links; missing requests, failed requests or a parent outside the selected snapshot block publication.

## PV-205 edition batches

`--edition-works N` selects at most N distinct discovered work IDs in ascending string order. The optional `--edition-after` cursor excludes IDs at or before its value, even if the cursor itself is absent. Inputs are valid bare work IDs and N is positive. Each selected work starts at offset zero with its own page cap. A successful nonempty batch reports `last_edition_work` for manual continuation. This marks work selection, not complete edition coverage. Use the same search inputs; newly discovered earlier IDs require a fresh sweep.

## PV-205 ISBN-13

Build `edition_isbn13` after `work_edition`. For observed work-edition pairs, read strings from `isbn_13` arrays. Strip ASCII spaces and hyphens; require 13 ASCII digits starting with 978 or 979. The learner validator receives only these normalized strings. ISBN-13 weights alternate 1 and 3 starting on the left; the final check digit makes the weighted total divisible by 10. This checks transcription, not whether an ISBN was issued.

Keep one row per `(run_id, edition_id, isbn_13)` in first-seen order. Store ISBNs as strings. Missing, malformed and invalid values produce no relationship. Preserve raw evidence in Bronze.

## PV-205 ISBN-10

Build `edition_isbn10` after `work_edition`. Read strings from `isbn_10` arrays, strip ASCII spaces and hyphens, and normalize lowercase `x` to `X`. The validator receives nine ASCII digits followed by one digit or `X`. The weights from left to right are 10 through 1; a final `X` represents 10. A valid weighted total is divisible by 11. Preserve leading zeros and the final `X` in storage. Deduplicate within each run and edition in first-seen order.

## PV-301 title search keys

For comparison only, use Unicode NFKC compatibility normalization, case folding and single spaces between words. Discard surrounding whitespace. Return `None` for missing, empty or whitespace-only titles. Retain accents, punctuation, non-Latin text and volume numbers. Never overwrite the original or display title with the search key.

The local search returns every matching work in the selected snapshot, preserving its `run_id`, `work_id` and `normalized_title`. Missing keys cannot match. Equal keys suggest candidates, not identity.

For batch search, the in-memory index maps each nonempty `title_search_key` to a list of complete work rows in snapshot order. Omit missing keys. A batch returns one result per query in input order, including repeated queries and empty candidate lists.

## PV-301 candidate recall

`--labels` reads UTF-8 JSONL with one positive work-level pair per line, for example `{"run_id":"A","query_id":"q1","title":"Dune","work_id":"OL1W"}`. Each query ID has one title and may have multiple expected works. Only titles are used for retrieval. Duplicate pairs count once. A work retrieved for a different query does not count as a hit.

Report the fraction of distinct expected pairs retrieved, or null when there are no expected pairs. Extra candidates do not reduce recall. Evaluate against the selected snapshot; the synthetic tests measure local behavior, not live catalog quality.

## PV-301 Wikidata aliases

`--wikidata-items` accepts a curated UTF-8 JSONL sample of work-level Wikidata items, one per line, such as `{"id":"Q1","labels":{"en":{"value":"Example"}},"aliases":{"de":[{"value":"Beispiel"}]}}`. Supply work items independently of P648 links. Only label and alias strings enter lookup, in file order within each field, labels first. Claims are ignored.

Use the existing title key and one selected run's index. Return complete snapshot rows once per work ID per item, in first-hit order, retaining snapshot order within each bucket. Blank or unknown titles contribute nothing. Empty results remain visible. These are candidates only.

## PV-301 retrieval comparison

Use `--labels labels.jsonl --compare-items items.jsonl` on one Silver snapshot. Each distinct labeled query ID must correspond to exactly one Wikidata item ID; file order may differ. The baseline uses the labeled query title. The alternative uses the item's own labels and aliases. Both use the same expected work pairs.

Count `recovered_pairs` (labeled positives found only by the alternative) and `lost_pairs` (labeled positives found only by the baseline). Unlabeled pairs do not affect these counts. With no positives both counts are zero and recall is null.

## PV-301 candidate workload

With `--workload`, the comparison report adds separate `baseline` and `aliases` summaries under `workload`. Each summary counts queries with `zero`, `one` or `multiple` distinct candidate works. Include every query exactly once, even when there are no hits. Pairs are distinct `(query_id, work_id)` tuples for the given query IDs. All retrieved candidates count, including unlabeled ones. An empty query set has three zero counts. These counts measure workload, not match correctness.

## PV-301 title similarity

`--similar-title` ranks works in a selected snapshot for review. Tokens are distinct Unicode word sequences from the existing search key. Jaccard similarity is the fraction of all distinct tokens shared by both titles. Two empty sets have no score (`None`); one empty set scores zero against a nonempty set. Only candidates sharing a token are displayed, by descending score then ascending work ID. A score is not an identity decision.

## PV-302 volume evidence

`--check-volumes` adds evidence to `--similar-title` results. `volume_from_key` receives a normalized key or `None`. Recognize a final standalone `vol`, `vol.` or `volume` followed by a space and an ASCII integer (including zero and leading zeros). Return `None` for unsupported formats such as bare numbers, ranges and Roman numerals. Never infer volume one. The conflict flag is null if either side is unknown, true for different explicit numbers and false for equal numbers. Equal numbers alone do not establish identity.

## PV-302 review queue

`--review-queue` prioritizes `--similar-title` candidates for manual inspection. Each row gets one reason, in descending review priority: `volume_conflict` for contradictory explicit numbers, `exact_title` for equal nonempty search keys, `same_volume` for explicit volume agreement, `partial_title` for other candidates. An unknown volume is not agreement. Conflicts take precedence even when evidence disagrees. Keep the prior rank within each group. This is an inspection order, not a ranking of match confidence. No canonical links are changed.

## PV-302 work-pair baseline

`--work-pairs` reads a curated UTF-8 JSONL evaluation file for the selected run, one pair per line. Use individual works, including individual volumes, not series, omnibus collections or editions. Keep whole works and series together when splitting evaluation data. Example:

```json
{"run_id":"A","pair_id":"p1","left":{"title":"Dune","author_ids":["Q1"]},"right":{"title":"DUNE","author_ids":["Q1"]},"label":"same_work"}
```

Use unique pair IDs and independently supplied author QIDs on both sides. Missing titles or authors supply no positive evidence. The baseline sees only equality of nonempty title keys, shared author evidence and the three-state volume conflict flag. Explicit volume conflicts take precedence and propose `different`. A `same_work` proposal requires an exact title and a shared author. Other cases go to `review`. These three strings are also the allowed labels. The report keeps labels separate from `rules_v1` proposals and writes no links.

## PV-302 work-pair metrics

`--work-pairs pairs.jsonl --metrics` reports the run ID, method, total pairs and three metrics. The learner function receives one iterable of validated evaluation rows for one method and returns only:

- `false_matches`: number of `same_work` proposals labeled `different`. These are proposals, not actual merges.
- `precision`: fraction of `same_work` proposals with a definitive label that are labeled `same_work`. Exclude unresolved `review` labels from precision. Return null if no proposal qualifies.
- `review_rate`: fraction of all rows proposed as `review`, including rows whose label is unresolved. Return null for an empty input.

## PV-302 mock proposals

`--work-pairs pairs.jsonl --mock-proposals responses.jsonl` replays offline responses without network calls or writes. Each response line has a run and pair ID and a response payload:

```json
{"run_id":"A","pair_id":"p1","response":{"decision":"same_work","confidence":0.9}}
```

`validate_proposal` receives only the response payload. It must be a dictionary with a decision of `same_work`, `different` or `review` and numeric confidence (int or float, excluding booleans) between 0.8 and 1 inclusive. Route missing, unsupported, malformed or low-confidence responses to `review`. The threshold is for this exercise in offline evaluation, not a calibrated probability.

Replay rejects mismatched runs, duplicate IDs and unknown pairs. Missing responses remain in the evaluation. Explicit volume conflicts override a positive mock proposal to `review`. `--metrics` identifies mock results as `mock_v1`. No proposals are merged.

## PV-302 paired comparison

Add `--compare-rules` to `--work-pairs pairs.jsonl --mock-proposals responses.jsonl --metrics`.
Both methods evaluate the same pairs. The report includes `run_id`, `pairs`, the existing metrics
under `rules_v1` and `mock_v1`, and `review_changes`.

`review_changes` receives a single-pass iterable of `(rules_decision, mock_decision)` tuples
after conflict checks. Return two integer counts: `left_review` for pairs reviewed only by
rules and `entered_review` for pairs reviewed only by the mock method. Count repeated tuples
as separate pairs. Empty input gives two zeros. These counts measure workload, not correctness.

## PV-302 work match recall

`--match-recall` adds `match_recall` to `--work-pairs ... --metrics`, separately for
each method when comparing. The input is a single-pass iterable of evaluation rows
with `label` and `proposed`. Measure the fraction of pairs labeled `same_work` that
the method proposes as `same_work`. Both `different` and `review` miss a known
match. Exclude `different` and unresolved `review` labels. Return `None` (JSON null)
when there are no known matches. This measures classification on supplied pairs,
not retrieval or end-to-end recall.

## PV-302 confidence threshold

`--min-confidence` is optional with `--mock-proposals`. The default remains 0.8.
`parse_confidence_threshold` receives CLI text and returns a finite float in [0, 1],
including both endpoints. Raise `ValueError` for invalid text, NaN, infinities or
out-of-range settings so argparse stops before evaluation. An explicit threshold
appears as `min_confidence` in the metrics report and applies only to mock decisions.
Provider confidence must still be numeric, never a string. A score equal to the
threshold qualifies. Volume conflicts still override positive mock decisions.

## PV-302 offline sweep

`--work-pairs pairs.jsonl --mock-proposals responses.jsonl --metrics --sweep-confidence 0.7 0.8 0.9`
compares mock thresholds on one fixed set of pairs. Use calibration data for tuning and
reserve held-out pairs for final evaluation. The sweep always includes match recall.

`threshold_sweep` receives a possibly single-pass iterable of validated floats and
an `evaluate` callback accepting one float and returning a metrics dictionary.
Call it exactly once per distinct threshold in ascending order. Return a list of
flat dictionaries, each containing `min_confidence` and all returned metric fields.
Empty input returns an empty list. No threshold is selected automatically.

## PV-302 split audit

`--audit-splits calibration.jsonl held-out.jsonl` reads two nonempty work-pair files for
the same run. Pair IDs must be unique across both files. For this audit only, each
side requires a nonblank, trimmed `group_id` string. Use one curated ID for an entire
series (e.g. `series:akira`) or a standalone work across sources and translations.
Group IDs are case-sensitive and never enter matching decisions.

`shared_groups` takes two sets of IDs and returns a lexicographically sorted list of
IDs present in both, or `[]` if none overlap. The audit reports both pair counts and
the shared IDs. Resolve any overlap before using the held-out file for final scoring.
The audit cannot detect inconsistent group assignments.

`--impact` adds `affected_held_out_pairs`. `affected_pair_count` receives a single-pass
iterable of held-out `(left_group, right_group)` tuples and the set of shared IDs.
Count each pair with at least one shared ID once, even when both sides overlap.
Repeated tuples represent separate pair IDs. Empty inputs yield zero.

`--fail-on-overlap` turns the audit into a quality gate. `split_audit_exit_code`
receives a valid audit report and returns integer status 0 for disjoint groups or
1 for any overlap, with or without `--impact`. The CLI prints the same JSON in
both cases. Invalid inputs are handled separately by argparse (status 2).
Without the flag, a valid audit remains informational.

## PV-302 provider preview

`--preview-requests pairs.jsonl` reads validated work pairs and prints one JSON array
in input order. Each entry has a local `pair_id` and a `payload` containing only
`left` and `right`. No network calls or writes occur.

`provider_work` receives one validated side and returns a fresh dictionary with
exactly `title` (original string or null if absent) and `author_ids` (an independent
list in original order, empty if absent). Preserve the source record. Exclude all
other fields, including group IDs, work identifiers and notes. Author IDs are
independently supplied evidence. Labels and routing IDs stay outside the payload.

## Dataset grains

| Dataset | Grain | Validation |
|---|---|---|
| work_snapshot | Run and Open Library work ID | One row per key, original and normalized title retained |
| work_edition | Run, work ID and edition ID | Distinct observed pairs for snapshot works |
| edition_isbn13 | Run, edition ID and ISBN-13 | Distinct normalized values passing the check digit test |
| edition_isbn10 | Run, edition ID and ISBN-10 | Distinct normalized values passing the check digit test |
| work_item_link | Run, work ID and Wikidata item URI | Work exists in selected snapshot |
| item_author | Run, item URI and author URI | No invented creator for a missing binding |
| coverage | One row per run | Distinct linked works divided by distinct valid works, null for zero denominator |

Keep separate lineage rows for multiple source hits. Flag partial runs in coverage reports. Example fixture with three hits for two works and two author bindings for one linked work gives 50% coverage.
