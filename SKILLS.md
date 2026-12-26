# PanelVerse agent workflows

Open the extracted repository root in Codex. The project guidance lives in [AGENTS.md](AGENTS.md). Each workflow is a separate SKILL.md under .agents/skills. If your client does not discover skills, point it to the linked file directly.

| Workflow | Example task |
|---|---|
| [panelverse-ingestion](.agents/skills/panelverse-ingestion/SKILL.md) | $panelverse-ingestion Give me a mock 503 response and let me write the retry assertions. |
| [panelverse-modeling](.agents/skills/panelverse-modeling/SKILL.md) | $panelverse-modeling Coach me through the live --run-id feature in PV-201. Review my run filter without rewriting it. |
| [panelverse-resolution](.agents/skills/panelverse-resolution/SKILL.md) | $panelverse-resolution Give me three manga pairs to classify and let me write the decision rule. |

For a task spanning several stages, follow data flow from ingestion to modeling to matching. Use the smallest relevant set of workflows. The latter two describe planned features.
