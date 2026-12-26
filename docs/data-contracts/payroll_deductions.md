# Payroll deductions contract

- File type: `payroll_deductions`
- Grain: one row = one worker in one payroll run
- Delivery: place files under `landing/payroll_deductions/`
- Cadence: each employer pay date; a corrected file for the same coverage
  period lands as a new version

Worker and payroll IDs are hashes. The file stores no person names, SSNs, or
bank details. Coverage periods in file names decide the latest version for an
employer; rows removed in a later version stay removed.

## Columns

| Column | Type | Why it is needed |
| --- | --- | --- |
| `payroll_line_id` | hashed `pln_` + 24 hex chars | Unique payroll-line grain |
| `payroll_run_id` | hashed `pay_` + 24 hex chars | Join lines to the employer pay period |
| `worker_id` | hashed `wrk_` + 24 hex chars | Recover advances against the worker spell |
| `employer_id` | string `emp_<slug>` | Employer payroll recovery and largest-client reporting |
| `gross_pay_usd` | number >= 0 | Pay-period earnings denominator |
| `transfer_deduction_usd` | number >= 0 | Amount recovered from payroll for prior transfers |
| `net_pay_usd` | number | Must equal `gross_pay_usd - transfer_deduction_usd` |

Do not sum running balances from this file. Aggregate shift and transfer
events, then compute pay.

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
- Zero data rows, malformed hashed IDs, or broken net-pay math: quarantine
  the file.

The coverage key is the full relative path below `landing/`.
