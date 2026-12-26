---
name: panelverse-modeling
description: Build or review PanelVerse manifest readers, Silver normalization, Parquet outputs, DuckDB and dbt Gold marts, lineage checks and data quality tests.
---

# Model one dataset at a time

Read docs/data-contracts.md and docs/roadmap.md. Check which planned dependencies and models exist before using them.

Follow AGENTS.md. Work in production modules with real callers and repository tests. Complete independent wiring while the learner owns the key logic. Use the checklist below as a reference for one task at a time. Leave the row selection, normalization or SQL aggregation to the learner. Provide input rows and expected counts. Stop at the learner TODO. Review attempts with hints. Only reveal a solution on explicit request for this task.

1. State the grain, source fields and stable key. Select one run explicitly. Verify each referenced file and hash, including files reused from earlier runs. Surface incomplete inputs.
2. Build small fixtures covering repeated search hits, multiple author bindings, absent labels and a cached response. Keep raw source values and evidence paths alongside normalized values.
3. Keep display titles separate from search keys. Preserve non-Latin text. Never default an unknown volume to 1. A work's first publication year cannot date a specific edition.
4. Deduplicate at the declared grain. Preserve distinct creator links. Quarantine invalid rows with a reason and lineage. Publish only validated outputs and test rebuilding the same run twice.
5. For analytics, declare the denominator and count distinct works before joining creators. Test that a second author does not inflate work totals. Add uniqueness, null and relationship tests where applicable.
6. Run the Python suite and any implemented model tests. Report input, accepted, rejected and duplicate counts at a consistent grain. Document any residual ambiguity.
