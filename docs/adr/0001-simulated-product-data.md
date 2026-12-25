# ADR 0001: Simulated product data

- Status: Accepted
- Date: 2026-12-25
- Deciders: Shiftwise Analytics
- Related: Phase 0 scaffold, `simulator/config/employers.yaml`

## Context

Shiftwise Analytics needs employer, worker, shift, transfer, and payroll history
for an earned-wage access product. Real customer data is unavailable and would
carry privacy risk. The project still needs realistic operational patterns:
industry mix, state regulation, staggered employer launches, and self-selection
into early-pay usage.

Public labor-market series can be pulled from official APIs. Product events
cannot.

## Decision

Shiftwise uses **simulated product data** for a fictional earned-wage access /
early-pay app operating across **8 employers**.

Real data is limited to public labor-market benchmarks:

- BLS JOLTS
- DOL
- Indeed
- Open States

The simulator is calibrated with:

- BLS industry quits rates
- State minimum wages
- A hidden engagement score that creates causal ROI self-selection bias
- A planted `defects_manifest.jsonl` answer key for later data-quality work

Product identifiers are hashed. The project follows a **zero-PII policy**: no
names, SSNs, or bank details, including fake values.

## Consequences

### Positive

- The warehouse, tests, and app can be built without customer data.
- Planted defects and the hidden engagement score make later analysis falsifiable.
- Public benchmarks stay real, so state and industry comparisons have an external check.

### Negative

- Simulated behavior is only as good as the calibration assumptions.
- Findings about Shiftwise employers describe the synthetic world, not a live book of business.

### Neutral

- Maryland and Nevada remain in the employer roster so later regulatory reports have real statute context.

## Alternatives considered

- Use a public HR or payroll dataset: rejected because those sets do not model earned-wage access transfers or employer go-live events.
- Partner for anonymized production extracts: rejected because the project must stay zero-PII and independently reproducible.
