# Streamlit Community Cloud deploy

The owner deploys Shiftwise Streamlit v1 from a personal Streamlit Community
Cloud account. Do not deploy this app to another host from this repository.

## What Community Cloud needs

| Setting | Value |
| --- | --- |
| Repository | `SyedFaquar/shiftwise` |
| Branch | `main` after merge, or the Phase 4c branch for a preview |
| Main file path | `app/streamlit_app.py` |
| Python dependencies | `app/requirements.txt` |
| Secrets | none |

Community Cloud searches the entrypoint directory first. `app/requirements.txt`
keeps the public app on Streamlit, pandas, and PyArrow. The root `uv.lock`
stays the local and CI lockfile.

The app reads `exports/latest/*.parquet` when that folder has files, otherwise
`exports/sample/*.parquet`. The sample files are committed so the first deploy
works without DuckDB, Snowflake, or R2.

## Deploy steps

1. Sign in at [https://share.streamlit.io](https://share.streamlit.io).
2. Create an app from the Shiftwise GitHub repository.
3. Set **Main file path** to `app/streamlit_app.py`.
4. Deploy. Confirm Overview, Reconciliation, State report, and Adoption load.
5. Copy the public URL into the README live-link placeholder.

## Refreshing the sample

```bash
make setup
uv run python scripts/build_sample_exports.py
```

That script rebuilds the Phase 4 money-model fixture, exports Parquet, and
overwrites `exports/sample/`. Commit the new sample if Community Cloud should
show the refreshed numbers.

A full local rebuild is:

```bash
make simulate
make extract
make publish-landing SOURCE=landing_v1
make land
make publish-landing SOURCE=landing_clean
make land
make load
make build
make export
make file-report RUN_ID=md-2026-annual
make app
```

`make export` writes `exports/latest/`. `make file-report` files the Maryland
report under `exports/filed/`. Filed files and `exports/latest/` are gitignored.

## dbt docs

Enable GitHub Pages in the repository settings: Settings > Pages > Source:
GitHub Actions. The `docs.yml` workflow builds dbt docs and publishes them
only after a merge to `main`.

## App pages

- **Overview:** health strip (data-through date, last run, status), settlement
  defect detection rate, and Maryland tie-out.
- **Reconciliation:** breaks by pay period, with drill-down to the break rows.
- **State report:** Maryland annual metrics and `rpt_md_tieout`.
- **Adoption:** employer-product cohorts. Immature follow-up months are
  greyed out and excluded from averages.
