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
| `transfer_ts` | timestamp | Daily and pay-period timing of earned-wage draws |
| `amount_usd` | number > 0 | Transfer volume and outstanding advance metrics |
| `fee_usd` | number >= 0 | Fee revenue; Shiftwise charges a flat fee per settled transfer |
| `status` | string, `settled` | Only settled transfers enter product metrics |

Do not sum running balances from settlement files. Aggregate transfer events,
then compute outstanding advances.

## Forbidden columns

Do not deliver `name`, `first_name`, `last_name`, `full_name`, `employee_name`,
`worker_name`, `ssn`, `social_security_number`, `email`, `phone`,
`bank_account`, `routing_number`, `account_number`, or `iban`.

## Schema change policy

- New columns: accept the file and record a warning on the manifest.
- Removed required columns: quarantine the file.
- Retyped columns: quarantine the file.
- Forbidden PII columns: quarantine the file.
- Zero data rows or malformed hashed IDs: quarantine the file.
