"""CLI for extract, land, and warehouse load jobs."""

from __future__ import annotations

import argparse
import json
import sys

from shiftwise_pipeline.export_marts import export_marts
from shiftwise_pipeline.extract_bls import extract_bls
from shiftwise_pipeline.extract_supabase import extract_supabase
from shiftwise_pipeline.heartbeat import record_extract_heartbeat
from shiftwise_pipeline.land_files import land_files
from shiftwise_pipeline.load_warehouse import load_warehouse
from shiftwise_pipeline.publish_landing import publish_simulated_landing
from shiftwise_pipeline.redact import redact_exception
from shiftwise_pipeline.storage import get_storage


def main() -> None:
    parser = argparse.ArgumentParser(description="Shiftwise extract, landing, and warehouse jobs.")
    parser.add_argument(
        "command",
        choices=(
            "extract",
            "land",
            "load",
            "extract-supabase",
            "extract-bls",
            "publish-landing",
            "export",
        ),
    )
    args = parser.parse_args()
    try:
        storage = get_storage()

        if args.command == "export":
            from shiftwise_pipeline.config import load_pipeline_config

            config = load_pipeline_config()
            export_result = export_marts(
                config=config,
                storage=storage if config.use_r2 else None,
            )
            print(
                json.dumps(
                    {
                        "export": {
                            "run_id": export_result.run_id,
                            "latest_dir": str(export_result.latest_dir),
                            "filed_report": (
                                str(export_result.filed_report)
                                if export_result.filed_report
                                else None
                            ),
                            "health": export_result.health,
                            "detection_rate": export_result.detection["detection_rate"],
                        }
                    },
                    indent=2,
                    default=str,
                )
            )
            return

        if args.command in {"extract", "extract-supabase"}:
            supabase_results = extract_supabase(storage=storage)
            print(json.dumps({"supabase": supabase_results}, indent=2, default=str))
            record_extract_heartbeat(storage, "supabase")
        if args.command in {"extract", "extract-bls"}:
            bls_result = extract_bls(storage=storage)
            print(json.dumps({"bls": bls_result}, indent=2, default=str))
            record_extract_heartbeat(storage, "bls")
        if args.command == "publish-landing":
            published = publish_simulated_landing(storage=storage)
            print(json.dumps({"publish_landing": published}, indent=2, default=str))
        if args.command == "land":
            land_results = land_files(storage=storage)
            print(json.dumps({"land": land_results}, indent=2, default=str))
        if args.command == "load":
            load_results = load_warehouse(storage=storage)
            print(json.dumps({"load": load_results}, indent=2, default=str))
    except Exception as exc:
        print(redact_exception(exc), file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
