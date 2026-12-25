# ADR 0003: Watermark overlap, not log-based CDC

- Status: Accepted
- Date: 2026-12-25
- Deciders: Shiftwise Analytics
- Related: ADR 0002, Phase 2 extract and landing

## Context

Phase 2 pulls operational tables from Supabase into append-only Parquet under
`raw/supabase/`. The extract must be incremental, idempotent, and able to
survive a later warehouse switch. Supabase is Postgres, so log-based change
data capture is technically possible. The project still has to run on a laptop
and in CI without a replication slot, a CDC connector, or extra cloud secrets.

Clock skew and late commits can hide rows if an extract uses a strict
`updated_at > watermark` predicate. Re-runs must not invent duplicate raw
objects when the source has not changed.

## Decision

Shiftwise uses a **per-table watermark with a 1-hour overlap**, stored in
`state/watermarks.json`.

- Each extract reads `updated_at > watermark - interval '1 hour'`.
- The first run has no watermark and reads the full table.
- A table watermark advances only after that table's Parquet file is written.
- If every returned row is still inside the previous watermark, the run writes
  no file.
- Raw objects stay append-only. Downstream models merge on the declared grain
  and tolerate the overlap.

Log-based CDC is deferred. The operational source is simulated, batch-loaded,
and small enough for watermark pulls.

## Consequences

### Positive

- Extracts stay portable across local JSONL, Supabase, and a later warehouse.
- The 1-hour overlap catches late commits without a replication slot.
- Watermarks live in object storage, so they survive compute restarts.

### Negative

- Overlap can re-extract the last hour of changed rows when new data arrives.
- Deletes are not captured. Phase 2 source tables are upsert-only.

### Neutral

- Landing-file checksums remain the idempotency key for client drops.
- Public BLS extracts use payload comparison, not this watermark.

## Alternatives considered

- Log-based CDC from Postgres WAL: rejected because it needs a replication
  slot, extra credentials, and a always-on consumer the current phases do not
  run.
- Strict watermark with no overlap: rejected because late commits and clock
  skew can skip rows.
- Full refresh on every run: rejected because raw storage is append-only and
  repeated full dumps would grow without adding information.
