# Streamlit Community Cloud deploy

The owner deploys Shiftwise Streamlit v1 from a personal Streamlit Community
Cloud account. Do not deploy this app to another host from this repository.

## What Community Cloud needs

| Setting | Value |
| --- | --- |
| Repository | `SyedFaquar/shiftwise` |
| Branch | `main` |
| Main file path | `app/streamlit_app.py` |
| Python dependencies | `app/requirements.txt` |
| Secrets | none |
| Live URL | https://shiftwise-pddzmjcfkpkcpkjuale8kf.streamlit.app/ |

Community Cloud searches the entrypoint directory first. `app/requirements.txt`
keeps the public app on Streamlit, pandas, and PyArrow. The root `uv.lock`
stays the local and CI lockfile.

The app reads Parquet in this order:

1. `exports/latest/*.parquet` when that local folder has files
2. `exports/published/*.parquet` when the committed full-run export is present
3. `exports/sample/*.parquet` as the fallback fixture

`exports/latest/` is gitignored, so Community Cloud shows the committed
published export. The health strip labels that snapshot `published` and
captions its data-through and export dates. A committed simulated snapshot is
not a live feed, so the seven-day stale warning applies only to
`exports/latest/`. Published data still shows `error` when the Maryland
tie-out failed and `attention` when settlement defects were missed.

## Deploy steps

1. Sign in at [https://share.streamlit.io](https://share.streamlit.io).
2. Create an app from the Shiftwise GitHub repository.
3. Set **Main file path** to `app/streamlit_app.py`.
4. Deploy. Confirm Overview, Reconciliation, and State report load.
5. The public URL is
   [https://shiftwise-pddzmjcfkpkcpkjuale8kf.streamlit.app/](https://shiftwise-pddzmjcfkpkcpkjuale8kf.streamlit.app/).

## Refreshing published app data

Run a full local rebuild, copy the verified export, commit, and let Community
Cloud redeploy from `main`:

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
make publish-app-data
```

`make export` writes `exports/latest/`. `make publish-app-data` copies only
the tables the app reads into `exports/published/` when the latest export is
complete, every manifest checksum matches, and the Maryland tie-out passed.
The published folder keeps a filtered `export_manifest.json` whose table
checksums match the copied subset. Tables the app does not load, including
`fct_ewa_transfers.parquet`, stay out of the committed snapshot. Commit
`exports/published/` and merge to `main`. Community Cloud redeploys from
`main`.

If the BLS site is unreachable, `make extract` still finishes the operational
pull. `SHIFTWISE_BLS_FIXTURE` can point at
`tests/fixtures/bls_jolts_payload.json` for a hermetic extract.

`make file-report RUN_ID=...` files the Maryland report under `exports/filed/`.
Filed files and `exports/latest/` are gitignored.

## Refreshing the sample

```bash
make setup
uv run python scripts/build_sample_exports.py
```

That script rebuilds the Phase 4 money-model fixture, exports Parquet, and
overwrites `exports/sample/`. Commit the new sample only when the fallback
fixture itself should change. Community Cloud uses the sample only when
`exports/published/` is missing.

## App pages

- **Overview:** health strip (data-through date, last run, status), settlement
  defect detection rate, and Maryland tie-out.
- **Reconciliation:** breaks by pay period, with drill-down to the break rows.
- **State report:** Maryland annual metrics and `rpt_md_tieout`.
