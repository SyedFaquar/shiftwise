"""CLI entry point for `python -m shiftwise_sim`."""

from __future__ import annotations

import argparse
from pathlib import Path

from shiftwise_sim.config import load_simulation_config
from shiftwise_sim.engine import run_simulation


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def main() -> None:
    root = _repo_root()
    parser = argparse.ArgumentParser(description="Generate seeded Shiftwise product data.")
    parser.add_argument(
        "--employers-config",
        type=Path,
        default=root / "simulator" / "config" / "employers.yaml",
    )
    parser.add_argument(
        "--simulation-config",
        type=Path,
        default=root / "simulator" / "config" / "simulation.yaml",
    )
    parser.add_argument("--output-dir", type=Path, default=None)
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument(
        "--skip-supabase",
        action="store_true",
        help="Write local output only, even if SUPABASE_DB_URL is set.",
    )
    args = parser.parse_args()

    config = load_simulation_config(
        employers_path=args.employers_config,
        simulation_path=args.simulation_config,
        output_dir=args.output_dir,
        seed=args.seed,
    )
    if not config.output_dir.is_absolute():
        config = load_simulation_config(
            employers_path=args.employers_config,
            simulation_path=args.simulation_config,
            output_dir=(root / config.output_dir),
            seed=config.seed,
        )

    result = run_simulation(config, load_supabase=not args.skip_supabase)
    print(f"Wrote seeded output to {result.output_dir} (seed={result.seed})")
    for name, count in result.row_counts.items():
        print(f"  {name}: {count}")
    if result.supabase_loaded:
        print("Loaded clean operational tables into Supabase.")
    else:
        print("Skipped Supabase load; set the SUPABASE_DB_URL GitHub secret for the load workflow.")


if __name__ == "__main__":
    main()
