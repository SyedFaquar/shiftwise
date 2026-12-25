"""Calibration constants for the Phase 1 simulator.

Quit rates are BLS JOLTS annual-average monthly rates for 2024-2025.
Minimum wages are published state rates for the same window. Live API pulls
land in Phase 3.
"""

from __future__ import annotations

from datetime import date

DEFAULT_SEED = 20240101
TRANSFER_FEE_USD = 2.99
MAX_ADVANCE_RATIO = 0.50

# Monthly quit probability approximated from BLS JOLTS annual averages.
INDUSTRY_MONTHLY_QUIT_RATE = {
    "retail": 0.0265,  # Retail trade: 2.7% (2024), 2.6% (2025)
    "restaurants": 0.0415,  # Accommodation and food services: 4.1% / 4.2%
    "auto_services": 0.0235,  # Other services: 2.5% (2024), 2.2% (2025)
}

INDUSTRY_WAGE_PREMIUM = {
    "retail": (0.75, 3.00),
    "restaurants": (0.50, 2.50),
    "auto_services": (2.00, 6.00),
}

# Probability a worker is scheduled on a given weekday (Mon=0).
INDUSTRY_WORK_PROBABILITY = {
    "retail": (0.55, 0.55, 0.55, 0.55, 0.55, 0.40, 0.35),
    "restaurants": (0.45, 0.45, 0.50, 0.55, 0.65, 0.70, 0.60),
    "auto_services": (0.60, 0.60, 0.60, 0.60, 0.60, 0.30, 0.10),
}

PII_FIELD_NAMES = {
    "name",
    "first_name",
    "last_name",
    "full_name",
    "ssn",
    "social_security_number",
    "email",
    "phone",
    "bank_account",
    "routing_number",
    "account_number",
}


def state_minimum_wage(state: str, as_of: date) -> float:
    """Return the published hourly minimum wage for a roster state."""
    if state == "MD":
        return 15.00
    if state == "NV":
        # Two-tier system ended 2024-07-01; use the no-health-benefit floor before then.
        return 12.00 if as_of >= date(2024, 7, 1) else 11.25
    if state == "OH":
        return 10.70 if as_of >= date(2025, 1, 1) else 10.45
    if state in {"PA", "TX"}:
        return 7.25
    raise ValueError(f"No minimum-wage calibration for state {state}")
