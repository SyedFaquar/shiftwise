"""CLI for Phase 2 extract and land jobs."""

from __future__ import annotations

import argparse
import json

from shiftwise_pipeline.extract_bls import extract_bls
from shiftwise_pipeline.extract_supabase import extract_supabase
from shiftwise_pipeline.land_files import land_files
from shiftwise_pipeline.storage import get_storage


def main() -> None:
    parser = argparse.ArgumentParser(description="Shiftwise Phase 2 extract and landing jobs.")
    parser.add_argument("command", choices=("extract", "land", "extract-supabase", "extract-bls"))
    args = parser.parse_args()
    storage = get_storage()

    if args.command in {"extract", "extract-supabase"}:
        supabase_results = extract_supabase(storage=storage)
        print(json.dumps({"supabase": supabase_results}, indent=2, default=str))
    if args.command in {"extract", "extract-bls"}:
        bls_result = extract_bls(storage=storage)
        print(json.dumps({"bls": bls_result}, indent=2, default=str))
    if args.command == "land":
        land_results = land_files(storage=storage)
        print(json.dumps({"land": land_results}, indent=2, default=str))


if __name__ == "__main__":
    main()
