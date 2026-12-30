"""CLI for extract, land, warehouse load, export, and filing jobs."""

from __future__ import annotations

import argparse
import gc
import json
import os
import sys

from shiftwise_pipeline.export_marts import export_marts, file_maryland_report
from shiftwise_pipeline.extract_bls import extract_bls, is_bls_unreachable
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
            "file-report",
            "publish-app-data",
        ),
    )
    parser.add_argument(
        "--source",
        default=os.environ.get("SHIFTWISE_LANDING_SOURCE", "landing_clean"),
        help="Simulator landing folder for publish-landing: landing_clean or landing_v1.",
    )
    parser.add_argument(
        "--run-id",
        default=os.environ.get("SHIFTWISE_EXPORT_RUN_ID") or None,
        help="Required run id for file-report.",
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
                file_report=False,
            )
            print(
                json.dumps(
                    {
                        "export": {
                            "run_id": export_result.run_id,
                            "latest_dir": str(export_result.latest_dir),
                            "health": export_result.health,
                            "detection_rate": export_result.detection["detection_rate"],
                        }
                    },
                    indent=2,
                    default=str,
                )
            )
            return

        if args.command == "publish-app-data":
            from shiftwise_pipeline.publish_app_data import publish_app_data

            published = publish_app_data()
            print(
                json.dumps(
                    {"publish_app_data": {"published_dir": str(published)}},
                    indent=2,
                )
            )
            return

        if args.command == "file-report":
            from shiftwise_pipeline.config import load_pipeline_config

            if not args.run_id:
                raise RuntimeError("file-report requires --run-id or SHIFTWISE_EXPORT_RUN_ID")
            config = load_pipeline_config()
            filed = file_maryland_report(
                run_id=args.run_id,
                config=config,
                storage=storage if config.use_r2 else None,
                publish_remote=config.use_r2,
            )
            print(
                json.dumps(
                    {"file_report": {"path": str(filed), "run_id": args.run_id}},
                    indent=2,
                )
            )
            gc.collect()
            return

        if args.command in {"extract", "extract-supabase"}:
            supabase_results = extract_supabase(storage=storage)
            print(json.dumps({"supabase": supabase_results}, indent=2, default=str))
            record_extract_heartbeat(storage, "supabase")
        if args.command in {"extract", "extract-bls"}:
            try:
                bls_result = extract_bls(storage=storage)
            except Exception as exc:
                if args.command == "extract-bls" or not is_bls_unreachable(exc):
                    raise
                print(
                    json.dumps(
                        {
                            "bls": {
                                "status": "skipped",
                                "reason": "BLS fetch unreachable",
                                "detail": redact_exception(exc),
                            }
                        },
                        indent=2,
                    ),
                    file=sys.stderr,
                )
            else:
                print(json.dumps({"bls": bls_result}, indent=2, default=str))
                record_extract_heartbeat(storage, "bls")
        if args.command == "publish-landing":
            published = publish_simulated_landing(storage=storage, source_folder=args.source)
            print(
                json.dumps(
                    {"publish_landing": published, "source": args.source},
                    indent=2,
                    default=str,
                )
            )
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
