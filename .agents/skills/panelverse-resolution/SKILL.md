---
name: panelverse-resolution
description: Design and evaluate PanelVerse entity matching, candidate generation, review queues and optional Jev or OpenAI decisions. Use for cross-source identity and AI benchmark work.
---

# Evaluate a proposed relationship

Follow AGENTS.md. Work in production modules with real callers and repository tests. Complete independent wiring while the learner owns the key logic. Use the checklist below as a reference for one task at a time. Leave the matching rule or evaluation metric to the learner. Provide labeled pairs and a mock provider. Stop at the learner TODO. Review attempts with hints. Only reveal a solution on explicit request for this task.

1. Inspect docs/data-contracts.md. Establish the level of both records. For unmatched works, obtain independent candidates before classification. P648-only retrieval cannot discover missing P648 links.
2. Start with validated identifiers and contradictions. Compare candidates with a rules-only baseline. Different volume numbers preclude an edition match. A shared series alone does not identify a volume.
3. Separate candidate generation from pair classification. Hold out entire works or series across calibration and evaluation. Hide the identifier used to derive a test label when evaluating inference without it.
4. Use a mock provider by default. Allow same_edition, same_work, same_series, different or review. Pass only necessary metadata as data. Validate the response and route unsupported decisions, conflicting evidence, timeouts and refusals to review.
5. Keep new providers in shadow mode during evaluation. Enforce budget and permissions in code. Record input version, candidate ID, model, prompt version, proposed and final decision, override reason, latency and available usage. Never expose credentials.
6. Test same title by different authors, adjacent volumes, translated editions, omnibus versus single volume and insufficient evidence. Report candidate recall, false merges, review rate, cost and latency separately. Label mock metrics explicitly.
