# Payroll deductions contract

- File type: `payroll_deductions`
- Grain: one row = one worker in one payroll run
- Delivery: place files under `landing/payroll_deductions/`
- Cadence: each employer pay date; a corrected file for the same coverage
  period lands as a new version

Worker and payroll IDs are hashes. The file stores no person names, SSNs, or
bank details.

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

Do not deliver `name`, `first_name`, `last_name`, `full_name`, `employee_name`,
`worker_name`, `ssn`, `social_security_number`, `email`, `phone`,
`bank_account`, `routing_number`, `account_number`, or `iban`.

## Schema change policy

- New columns: accept the file and record a warning on the manifest.
- Removed required columns: quarantine the file.
- Retyped columns: quarantine the file.
- Forbidden PII columns: quarantine the file.
- Zero data rows, malformed hashed IDs, or broken net-pay math: quarantine the
  file.
