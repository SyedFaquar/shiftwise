# Settlement contract

- File type: `settlement`
- Grain: one row = one settled earned-wage transfer
- Delivery: place files under `landing/settlement/`
- Cadence: daily after the settlement window closes; a corrected file for the
  same coverage date lands as a new version

Worker and transfer IDs are hashes. The file stores no person names, SSNs, or
bank details.

## Columns

| Column | Type | Why it is needed |
| --- | --- | --- |
| `transfer_id` | hashed `xfr_` + 24 hex chars | Unique settlement grain for counts and fee totals |
| `worker_id` | hashed `wrk_` + 24 hex chars | Repeat-user, adoption, and engagement metrics |
| `employer_id` | string `emp_<slug>` | Employer-level transfer volume and fee revenue |
| `transfer_ts` | timestamp | Daily and pay-period timing of earned-wage draws. Naive timestamps without an offset are treated as UTC. |
| `amount_usd` | number > 0 | Transfer volume and outstanding advance metrics |
| `fee_usd` | number >= 0 | Fee revenue; Shiftwise charges a flat fee per settled transfer |
| `status` | string, `settled` | Only settled transfers enter product metrics |

Do not sum running balances from settlement files. Aggregate transfer events,
then compute outstanding advances.

## Forbidden columns

Do not deliver `name`, `first_name`, `firstname`, `last_name`, `full_name`,
`employee_name`, `worker_name`, `ssn`, `ssn1`, `social_security_number`,
`email`, `e_mail`, `phone`, `phonenumber`, `address`, `street_address`,
`homeaddress`, `Address Line 1`, `city`, `zip_code`, `bank_account`,
`routing_number`, `account_number`, or `iban`. Nested JSON keys are
checked with the same rules. Compact aliases and prefixed or suffixed
variants are normalized before matching.

## Schema change policy

The contract is a strict column allowlist. Only the columns listed above
may appear, including nested JSON keys.

- Unknown or extra columns: reject the file with metadata-only
  `reason.json`. Do not copy the payload to `quarantine/`. Leave a
  non-PII original in `landing/`.
- Nested objects or keys that are not in the contract: reject the file.
- Removed required columns: quarantine the file.
- Retyped columns: quarantine the file.
- Forbidden PII columns: write metadata-only `reason.json`, delete the
  payload from `landing/`, and do not copy it to `raw/` or `quarantine/`.
- Unparseable files or unrecognized folders: metadata-only rejection.
  Leave a non-PII original in `landing/`.
- Zero data rows or malformed hashed IDs: quarantine the file.

The coverage key is the full relative path below `landing/`.
