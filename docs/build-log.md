# Shiftwise build log

Record incidents, surprises, and phase outcomes here. Architecture decisions
belong in `docs/adr/`.

## 2026-12-25 — Phase 0: Setup and conventions

- Scaffolded the repository layout, Python tooling (`uv`, `ruff`, `sqlfluff`,
  `pytest`, `pre-commit`), and CI v0.
- Documented engineering conventions in `CLAUDE.md` and `AGENTS.md`.
- Accepted ADR 0001: product data is simulated; public labor-market benchmarks
  are real; zero PII.
- Added the 8-employer roster and config invariant tests.
- Deferred simulator engine logic, Supabase migrations, Terraform, dbt models,
  and the Streamlit app to later phases.
- CI checkout now fetches `refs/pull/<n>/merge` on pull requests so the default
  token can retrieve the merge commit.
- Replaced `actions/checkout@v4` with a SHA-256 `git init` / `git fetch` step.
  The official checkout action initializes a SHA-1 repository, which cannot
  fetch from this SHA-256 remote.
