"""Copy simulator landing files into the pipeline landing zone."""

from __future__ import annotations

from pathlib import Path

from shiftwise_pipeline.config import repo_root
from shiftwise_pipeline.storage import StorageBackend

LANDING_FOLDERS = ("settlement", "payroll_deductions")


def publish_simulated_landing(
    storage: StorageBackend,
    simulator_output: Path | None = None,
) -> dict[str, int]:
    """Copy clean simulated settlement and deduction files into landing/."""
    root = simulator_output or (repo_root() / "simulator" / "output")
    copied = {folder: 0 for folder in LANDING_FOLDERS}
    for folder in LANDING_FOLDERS:
        source_root = root / "landing_clean" / folder
        if not source_root.exists():
            continue
        for path in sorted(source_root.rglob("*.csv")):
            relative = path.relative_to(root / "landing_clean").as_posix()
            storage.write_bytes(f"landing/{relative}", path.read_bytes())
            copied[folder] += 1
    return copied
