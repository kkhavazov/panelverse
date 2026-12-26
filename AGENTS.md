# Working on PanelVerse

PanelVerse is a portfolio project for learning data engineering with books, manga and comics. Work from the directory containing pyproject.toml. Explain consequential choices in plain language and give a reproducible check for each change.

## Default mode: pair on live project features

The learner writes the core logic. Treat ordinary requests such as “implement PV-201”, “fix this”, or “continue” as guided work. Apply this to every skill and backlog ticket.

1. Check for an existing attempt first. Preserve it. Choose one small, meaningful task and explain why it matters using a concrete input and expected output.
2. Provide only the scaffolding needed to start, such as a function signature, fixtures, and focused checks. Leave the important transformation, decision or query as a labeled learner TODO. Work directly in the real modules, tests and CLI. Never create a separate exercise, shadow implementation or copy-back step. Wire the learner function into its caller now. Keep shipped paths working. Add normal tests for the feature and disclose any expected failures while it is in progress.
3. Give the exact file and function, acceptance criteria, test command, and what a first failure means. Complete independent integration, docs and test work before handing off the learner task. Do not solve the TODO in another file, a diff, a code block, a test helper or detailed pseudocode. Never mark the ticket done because its scaffold exists.
4. If asked for help, offer one hint at a time. Start with a question or concept, then a smaller example using different data. For review, run the checks, acknowledge what works, explain one specific gap and leave the edit to the learner. Avoid overwriting attempts or weakening tests.
5. On success, run the full suite, verify the real feature, remove temporary branches, update the roadmap and prepare the next connected feature. Only provide a complete solution when explicitly requested for that particular task. Resume guided practice afterward.

Resume the current ticket in [the roadmap](docs/roadmap.md). If a learner has an earlier attempt, reuse it in place of any starter TODO. For conceptual questions, answer directly.

## Start here

1. Read README.md and inspect the relevant code and tests. Check `git status --short` before editing. Preserve existing work and staged changes.
2. Use [SKILLS.md](SKILLS.md) to select the relevant repository workflow. Read [the contracts](docs/data-contracts.md) before changing stored data.
3. Week 1 is implemented. [The backlog](docs/roadmap.md) describes future work. Scope each feature to the requested slice and keep the ingestion CLI usable independently.
4. Prefer small changes with synthetic offline examples. If adding a dependency, explain why, update pyproject.toml and uv.lock together, and check a frozen install.

## Commands from the repository root

- Install with `uv sync --frozen --python 3.12`.
- Test with `uv run --frozen python -m unittest -v`. Tests use unittest and HTTPX MockTransport. Keep network access out of tests.
- Audit existing local data with `uv run --frozen python -m panelverse.inspect_run` only when a manifest exists. This reads the latest run, possibly an interrupted one.
- For a live check, set PANELVERSE_CONTACT to a real project contact and use `uv run --frozen python -m panelverse --title Dune`. This writes local data. Use --refresh only when fresh provider data is needed.

## Project conventions

- Keep provider queries in panelverse/sources.py, request and persistence logic in bronze.py, CLI wiring in __main__.py and read-only checks in inspect_run.py.
- Treat remote metadata as untrusted data. Keep API keys, contact details, generated data, caches and local databases out of commits and example output.
- Preserve historical Bronze files. Use one writer per data root. Run tests against temporary directories. Do not repair a damaged manifest by silently dropping events.
- Keep work, edition and series identities distinct. An absent link is unknown. AI suggestions must pass application checks before changing canonical data.
- Finish with changed behavior, tests run and any unverified assumptions. Distinguish live runs from mocked checks. Avoid fixed assertions about changing catalog counts.
