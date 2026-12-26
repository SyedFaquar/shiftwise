# ADR 0005: Maryland EWA reporting period for the first annual filing

- Status: Accepted
- Date: 2026-12-26
- Deciders: Shiftwise Analytics
- Related: ADR 0001, Phase 4b Maryland annual EWA report

## Context

Maryland Commercial Law §12-1506 requires earned-wage access providers to file
an annual report with the Office of Financial Regulation on or before July 1,
beginning in 2026. The Office published an industry advisory on May 5, 2026
that specifies the first-year data request:

https://labor.maryland.gov/finance/advisories/advisory-ind-earnedwageaccessproviders.shtml

The advisory contains an internal date conflict:

- The purpose and heading describe information for the **reporting year ending
  June 30, 2026**.
- Sections II.B, III, and IV instruct providers to cover the **reporting
  period of October 1, 2025 to April 30, 2026**.
- Submission instructions again say the July 1, 2026 report covers
  October 1, 2025 through April 30, 2026.

Shiftwise needs one activity window so `rpt_md_ewa_annual` is reproducible.
The simulated product history currently ends on 2025-12-31, so a July–June
window and an October–April window would not contain the same events.

## Decision

Shiftwise treats **October 1, 2025 through April 30, 2026** as the activity
window for the first Maryland annual report.

- `rpt_md_ewa_annual` filters completed Maryland-resident transfers to that
  window.
- The phrase "reporting year ending June 30, 2026" is stored as the filing-year
  label, not as a July 1, 2025–June 30, 2026 activity window.
- The dbt `as_of` variable defaults to `2026-07-01`, the statutory due date, so
  a rebuild can reproduce the report as it would have looked on an earlier day
  by excluding transfers after `as_of`.
- A transfer reversed after `as_of` is still counted on the earlier date,
  because `updated_at` records the reversal timestamp.
- Worker Maryland residency and settlement file versions remain current-state
  attributes. The warehouse does not yet snapshot those dimensions, so an
  `as_of` rebuild cannot reconstruct a worker who later changed state or a
  settlement file that arrived after `as_of`.
- Later annual reports can change the window through
  `md_report_period_start` and `md_report_period_end` without rewriting the
  metric definitions.

## Consequences

### Positive

- The report follows the period the advisory repeatedly tells providers to
  cover.
- `as_of` rebuilds stay comparable because the activity window is explicit.
- The date conflict is documented instead of silently choosing June 30.

### Negative

- If OFR later clarifies that the first filing should have used a July–June
  year, the period variables and this ADR must be updated.
- Simulated history currently ends on 2025-12-31, so January–April 2026
  activity is empty until the simulator window is extended.

### Neutral

- Metric definitions still follow the advisory: Maryland-resident consumers,
  repeat consumers, no-cost share, and the $75 advance split.

## Alternatives considered

- Use July 1, 2025 through June 30, 2026 because the advisory title says
  "reporting year ending June 30, 2026": rejected because the required-item
  sections and the submission instructions both name October 1, 2025 through
  April 30, 2026.
- Use calendar year 2025: rejected because the advisory does not name that
  window.
- Leave the period unspecified and let each rebuild pass dates: rejected
  because the annual report needs a documented default.
