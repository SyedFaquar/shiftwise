# Client HR extract contract

- File type: `client_hr_extract`
- Grain: one row = one worker employment spell in a client HR drop
- Delivery: place files under `landing/client_hr_extract/`
- Cadence: weekly extracts, and again when a corrected file replaces the same
  coverage period. Older files may omit the Phase 5 columns.

Worker IDs are SHA-256 hashes. Employer IDs are roster slugs. The file stores
no person names, SSNs, or bank details. Coverage periods in file names such as
`2024-01` decide which extract is latest when several files load in one batch.

## Columns

| Column | Type | Why it is needed |
| --- | --- | --- |
| `employer_id` | string `emp_<slug>` | Slice utilization, adoption, and largest-client metrics by employer |
| `worker_id` | hashed `wrk_` + 24 hex chars | Count active workers and join shifts, transfers, and payroll |
| `hired_date` | date | Tenure, go-live eligibility, and retention denominators |
| `terminated_date` | date or empty | Turnover and active-spell flags; empty while the spell is open |
| `hourly_wage_usd` | number > 0 | Accrued-wage and advance-capacity metrics |
| `state` | two-letter code | State regulation and minimum-wage comparisons |
| `role` | `associate`, `lead`, or `supervisor` (optional on older files) | Role-change history |
| `location` | `site_` code (optional on older files) | Work-site history. Not a street address |
| `employment_status` | `active`, `leave`, or `terminated` (optional) | Status history. Missing from a file is not a termination |
| `extract_date` | date (optional) | Weekly extract date used for change capture |
| `enrolled_date` | date (optional) | Product enrollment date for usage eligibility |

## Forbidden columns

Do not deliver PII columns such as `name`, `First Name`, `firstname`,
`ssn`, `ssn1`, `email_address`, `e_mail`, `phone`, `phonenumber`,
`date_of_birth`, `dateofbirth`, `middle_name`, `legal_name`, `address`,
`street_address`, `home_address`, `homeaddress`, `mailing_address`,
`Address Line 1`, `addr`, `city`, `zip`, `zip_code`, `postal_code`,
`bank_account`, `routing_number`, `iban`, `tax_id`, `passport`, or
`drivers_license`. Column names are normalized before matching, including
compact aliases, prefixed or suffixed variants, and nested JSON keys. Any
PII column is a hard rejection: the payload is deleted from `landing/` and
is not copied to `raw/` or `quarantine/`. Only a metadata `reason.json` is
retained, and that record stores matched PII rule tokens rather than raw
header strings.

## Schema change policy

The contract is a strict column allowlist. Only the columns listed above
may appear, including nested JSON keys.

- Unknown or extra columns: reject the file. Write metadata-only
  `reason.json` and a manifest record. Report only the unexpected-column
  count, never the header or cell values. Do not copy the payload to
  `quarantine/`. Leave a non-PII original in `landing/`.
- Invalid hashed IDs: treat the payload as potentially sensitive.
  Metadata-only rejection; do not copy the raw file to `quarantine/`.
- Contract error messages name the row and column only. They never echo
  cell values.
- Nested objects or keys that are not in the contract: reject the file.
- Removed required columns: quarantine the file.
- Retyped columns: quarantine the file.
- Forbidden PII columns: write metadata-only `reason.json`, delete the
  payload from `landing/`, and do not copy it to `raw/` or `quarantine/`.
- Unparseable files, unrecognized folders, or unsupported suffixes:
  metadata-only rejection. Leave a non-PII original in `landing/`.
- Zero data rows or malformed hashed IDs: quarantine the file.

The coverage key is the full relative path below `landing/`, including
subdirectories, stem, and extension. A later file with a new checksum for
the same coverage key lands as `v2`, `v3`, and so on. The previous raw
object stays in place.
