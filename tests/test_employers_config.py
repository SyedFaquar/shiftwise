"""Validate Phase 0 employer roster invariants."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import yaml

CONFIG_PATH = Path(__file__).resolve().parents[1] / "simulator" / "config" / "employers.yaml"
VALID_INDUSTRIES = {"retail", "restaurants", "auto_services"}
VALID_PAY_FREQUENCIES = {"weekly", "biweekly"}
REQUIRED_STATES = {"MD", "NV"}
REQUIRED_FIELDS = {
    "employer_id",
    "name",
    "industry",
    "state",
    "headcount",
    "pay_frequency",
    "go_live_date",
    "is_largest_client",
}


def _load_config() -> dict:
    with CONFIG_PATH.open(encoding="utf-8") as handle:
        payload = yaml.safe_load(handle)
    assert isinstance(payload, dict)
    return payload


def _parse_iso_date(value: object) -> date:
    assert isinstance(value, str), f"go_live_date must be an ISO string, got {value!r}"
    parsed = date.fromisoformat(value)
    assert parsed.isoformat() == value
    return parsed


def test_employers_config_invariants() -> None:
    config = _load_config()
    employers = config["employers"]
    history_start = _parse_iso_date(config["history_start"])
    history_end = _parse_iso_date(config["history_end"])

    assert len(employers) == 8

    employer_ids = [row["employer_id"] for row in employers]
    assert len(employer_ids) == len(set(employer_ids))

    states = set()
    largest_flags = []

    for row in employers:
        assert set(row) >= REQUIRED_FIELDS
        assert row["industry"] in VALID_INDUSTRIES
        assert row["pay_frequency"] in VALID_PAY_FREQUENCIES
        assert isinstance(row["headcount"], int)
        assert row["headcount"] > 0
        assert isinstance(row["is_largest_client"], bool)
        go_live = _parse_iso_date(row["go_live_date"])
        assert history_start <= go_live <= history_end
        states.add(row["state"])
        largest_flags.append(row["is_largest_client"])

    assert states >= REQUIRED_STATES
    assert largest_flags.count(True) == 1

    largest = next(row for row in employers if row["is_largest_client"])
    other_headcounts = [row["headcount"] for row in employers if not row["is_largest_client"]]
    assert largest["headcount"] == max(row["headcount"] for row in employers)
    assert largest["headcount"] > max(other_headcounts)
    assert largest["headcount"] >= 2 * max(other_headcounts)

    largest_go_live = _parse_iso_date(largest["go_live_date"])
    span_days = (history_end - history_start).days
    offset_days = (largest_go_live - history_start).days
    assert span_days * 0.25 <= offset_days <= span_days * 0.75

    other_go_lives = [
        _parse_iso_date(row["go_live_date"]) for row in employers if not row["is_largest_client"]
    ]
    assert min(other_go_lives) < largest_go_live
