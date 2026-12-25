"""Load employer roster and simulation settings."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from shiftwise_sim.constants import DEFAULT_SEED, MAX_ADVANCE_RATIO, TRANSFER_FEE_USD


@dataclass(frozen=True)
class Employer:
    employer_id: str
    name: str
    industry: str
    state: str
    headcount: int
    pay_frequency: str
    go_live_date: date
    is_largest_client: bool


@dataclass(frozen=True)
class SimulationConfig:
    history_start: date
    history_end: date
    employers: tuple[Employer, ...]
    seed: int
    transfer_fee_usd: float
    max_advance_ratio: float
    output_dir: Path


def _parse_date(value: object) -> date:
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        return date.fromisoformat(value)
    raise TypeError(f"Expected ISO date, got {value!r}")


def load_yaml(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as handle:
        payload = yaml.safe_load(handle)
    if not isinstance(payload, dict):
        raise ValueError(f"{path} must contain a mapping")
    return payload


def load_simulation_config(
    employers_path: Path,
    simulation_path: Path | None = None,
    output_dir: Path | None = None,
    seed: int | None = None,
) -> SimulationConfig:
    roster = load_yaml(employers_path)
    settings = load_yaml(simulation_path) if simulation_path and simulation_path.exists() else {}

    employers = tuple(
        Employer(
            employer_id=row["employer_id"],
            name=row["name"],
            industry=row["industry"],
            state=row["state"],
            headcount=int(row["headcount"]),
            pay_frequency=row["pay_frequency"],
            go_live_date=_parse_date(row["go_live_date"]),
            is_largest_client=bool(row["is_largest_client"]),
        )
        for row in roster["employers"]
    )

    resolved_output = output_dir or Path(settings.get("output_dir", "simulator/output"))
    return SimulationConfig(
        history_start=_parse_date(roster["history_start"]),
        history_end=_parse_date(roster["history_end"]),
        employers=employers,
        seed=int(seed if seed is not None else settings.get("seed", DEFAULT_SEED)),
        transfer_fee_usd=float(settings.get("transfer_fee_usd", TRANSFER_FEE_USD)),
        max_advance_ratio=float(settings.get("max_advance_ratio", MAX_ADVANCE_RATIO)),
        output_dir=resolved_output,
    )
