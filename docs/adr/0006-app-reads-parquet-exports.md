# ADR 0006: The Streamlit app reads Parquet exports, not the warehouse

- Status: Accepted
- Date: 2026-12-28
- Deciders: Shiftwise Analytics
- Related: ADR 0004, Phase 4c exports and Streamlit v1

## Context

Phase 4 ends with a public Streamlit app. The warehouse is DuckDB locally and
Snowflake in production, and later MotherDuck. A public app that queried the
warehouse would need credentials, network access, and a live warehouse. That
conflicts with Streamlit Community Cloud, least-privilege roles, and the rule
that every displayed number traces to a mart.

## Decision

`export_marts.py` writes consumer tables to Parquet. The Streamlit app reads
only those files with `st.cache_data`.

- Current marts and reports land in `exports/latest/`.
- Filing is a separate `make file-report RUN_ID=...` step. Each filed Maryland
  report is written to `exports/filed/<state>/<period>/<run_id>.parquet` with
  input checksums copied from `export_manifest.json`. Filing does not open the
  warehouse. A retry may upload a missing remote copy when the checksum
  matches; a different checksum is refused.
- An empty report or a failed tie-out is not filed.
- Community Cloud uses committed published Parquet in `exports/published/`
  when present, otherwise the sample in `exports/sample/`, plus
  `app/requirements.txt`. The owner deploys the app from a personal account.
- `make publish-app-data` copies the app-required tables from a verified
  `exports/latest/` into `exports/published/` and refuses an incomplete
  export, a checksum mismatch, or a failed tie-out. The published manifest
  lists only that copied subset.

## Consequences

### Positive

- The public app needs no warehouse credentials.
- Filed reports stay immutable for a regulator follow-up.
- Local, CI, and Community Cloud all read the same Parquet contract.

### Negative

- The live app is only as fresh as the last export.
- Published Parquet must be refreshed after a full rebuild when the live app
  should show newer numbers.
- Sample Parquet must be regenerated when the fixture contract changes.

### Neutral

- Nightly export automation stays in Phase 7.
- `ops_pipeline_runs` is still a later-phase health source. Phase 4c writes
  `app_health.parquet` from the export itself.

## Alternatives considered

- Query DuckDB or Snowflake from Streamlit: rejected because Community Cloud
  should not hold warehouse credentials.
- Have Community Cloud run dbt on boot: rejected because the full pipeline is
  slower and needs more dependencies than the public app.
