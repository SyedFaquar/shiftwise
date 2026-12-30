"""Copy simulator landing files into the pipeline landing zone."""

from __future__ import annotations

import os
from pathlib import Path

from shiftwise_pipeline.config import repo_root
from shiftwise_pipeline.manifest import load_manifest
from shiftwise_pipeline.storage import StorageBackend, sha256_bytes

LANDING_FOLDERS = ("settlement", "payroll_deductions", "client_hr_extract")
ALLOWED_SOURCES = ("landing_clean", "landing_v1")


def publish_simulated_landing(
    storage: StorageBackend,
    simulator_output: Path | None = None,
    source_folder: str = "landing_clean",
) -> dict[str, int]:
    """Copy simulated settlement and deduction files into landing/."""
    if source_folder not in ALLOWED_SOURCES:
        raise ValueError("source_folder must be one of: " + ", ".join(ALLOWED_SOURCES))
    env_output = os.environ.get("SHIFTWISE_SIMULATOR_OUTPUT", "").strip()
    default_output = repo_root() / "simulator" / "output"
    root = simulator_output or (Path(env_output) if env_output else default_output)
    copied = {folder: 0 for folder in LANDING_FOLDERS}
    skipped = {folder: 0 for folder in LANDING_FOLDERS}
    landed = {
        (str(record.get("coverage_key")), str(record.get("checksum")))
        for record in load_manifest(storage)
        if record.get("status") == "landed"
    }
    source_base = root / source_folder
    for folder in LANDING_FOLDERS:
        source_root = source_base / folder
        if not source_root.exists():
            continue
        for path in sorted(source_root.rglob("*.csv")):
            relative = path.relative_to(source_base).as_posix()
            payload = path.read_bytes()
            checksum = sha256_bytes(payload)
            if source_folder == "landing_v1" and (relative, checksum) in landed:
                skipped[folder] += 1
                continue
            storage.write_bytes(f"landing/{relative}", payload)
            copied[folder] += 1
    copied["skipped"] = sum(skipped.values())
    return copied
