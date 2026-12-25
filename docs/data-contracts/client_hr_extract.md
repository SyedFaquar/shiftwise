# Client HR extract contract

- File type: `client_hr_extract`
- Grain: one row = one worker employment spell in a client HR drop
- Delivery: place files under `landing/client_hr_extract/`
- Cadence: each employer pay period, and again when a corrected file replaces
  the same coverage period

Worker IDs are SHA-256 hashes. Employer IDs are roster slugs. The file stores
no person names, SSNs, or bank details.

## Columns

| Column | Type | Why it is needed |
| --- | --- | --- |
| `employer_id` | string `emp_<slug>` | Slice utilization, adoption, and largest-client metrics by employer |
| `worker_id` | hashed `wrk_` + 24 hex chars | Count active workers and join shifts, transfers, and payroll |
| `hired_date` | date | Tenure, go-live eligibility, and retention denominators |
| `terminated_date` | date or empty | Turnover and active-spell flags; empty while the spell is open |
| `hourly_wage_usd` | number > 0 | Accrued-wage and advance-capacity metrics |
| `state` | two-letter code | State regulation and minimum-wage comparisons |

## Forbidden columns

Do not deliver `name`, `first_name`, `last_name`, `full_name`, `employee_name`,
`worker_name`, `ssn`, `social_security_number`, `email`, `phone`,
`bank_account`, `routing_number`, `account_number`, or `iban`. Fake PII is
still PII and is quarantined.

## Schema change policy

- New columns: accept the file and record a warning on the manifest.
- Removed required columns: quarantine the file.
- Retyped columns: quarantine the file.
- Forbidden PII columns: quarantine the file.
- Zero data rows or malformed hashed IDs: quarantine the file.

A later file with a new checksum for the same coverage key lands as `v2`,
`v3`, and so on. The previous raw object stays in place.
