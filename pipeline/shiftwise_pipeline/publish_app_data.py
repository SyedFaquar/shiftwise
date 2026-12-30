"""Copy a verified local export into the committed Community Cloud folder."""

from __future__ import annotations

import json
import os
import shutil
import uuid
from pathlib import Path

from shiftwise_pipeline.export_marts import (
    ExportError,
    _exclusive_file_lock,
    _export_dir_is_complete,
    _rename_exchange,
    _tieout_passed,
    _validate_latest_manifest,
    _write_local,
    default_exports_root,
    parquet_file_to_table,
    recover_latest_export,
)
from shiftwise_pipeline.storage import sha256_bytes

PUBLISHED_DIR_NAME = "published"


def published_exports_dir(exports_root: Path | None = None) -> Path:
    root = Path(exports_root) if exports_root is not None else default_exports_root()
    return root / PUBLISHED_DIR_NAME


def _cleanup_published_staging(exports_root: Path, keep: Path | None = None) -> None:
    for path in exports_root.glob(".published-staging*"):
        if path.is_dir() and path != keep:
            shutil.rmtree(path)


def _load_latest_manifest(latest_dir: Path) -> dict[str, object]:
    manifest_path = latest_dir / "export_manifest.json"
    if not latest_dir.is_dir() or not manifest_path.is_file():
        raise ExportError("Refusing to publish app data: latest export is missing or incomplete")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ExportError(
            "Refusing to publish app data: export manifest is not valid JSON"
        ) from exc
    if not isinstance(manifest, dict):
        raise ExportError("Refusing to publish app data: export manifest is not a JSON object")
    return manifest


def _require_verified_latest(latest_dir: Path) -> dict[str, object]:
    manifest = _load_latest_manifest(latest_dir)
    if not _export_dir_is_complete(latest_dir):
        raise ExportError("Refusing to publish app data: latest export is missing or incomplete")
    try:
        _validate_latest_manifest(latest_dir, manifest)
    except ExportError as exc:
        raise ExportError(
            "Refusing to publish app data: latest export is incomplete "
            "or a manifest checksum does not match"
        ) from exc
    tieout_path = latest_dir / "rpt_md_tieout.parquet"
    if not tieout_path.is_file():
        raise ExportError("Refusing to publish app data: latest export is missing or incomplete")
    try:
        tieout = parquet_file_to_table(tieout_path)
    except Exception as exc:
        raise ExportError(
            "Refusing to publish app data: Maryland tie-out export is unreadable"
        ) from exc
    if _tieout_passed(tieout) is not True:
        raise ExportError("Refusing to publish app data: Maryland tie-out failed")
    return manifest


def _copy_export_files(source: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    for path in sorted(source.iterdir()):
        if path.is_file():
            _write_local(dest / path.name, path.read_bytes())


def _published_matches_source(source: Path, dest: Path) -> None:
    source_files = sorted(path.name for path in source.iterdir() if path.is_file())
    dest_files = sorted(path.name for path in dest.iterdir() if path.is_file())
    if source_files != dest_files:
        raise ExportError("Refusing to publish app data: staged copy is incomplete")
    if "export_manifest.json" not in dest_files:
        raise ExportError("Refusing to publish app data: staged copy is missing the manifest")
    for name in source_files:
        if sha256_bytes((source / name).read_bytes()) != sha256_bytes((dest / name).read_bytes()):
            raise ExportError("Refusing to publish app data: staged copy checksum mismatch")


def publish_staged_app_data(exports_root: Path, staging_dir: Path) -> Path:
    published_dir = exports_root / PUBLISHED_DIR_NAME
    if published_dir.exists():
        _rename_exchange(staging_dir, published_dir)
        shutil.rmtree(staging_dir)
    else:
        staging_dir.rename(published_dir)
    return published_dir


def publish_app_data(*, exports_root: Path | None = None) -> Path:
    """Copy a complete, verified exports/latest/ into exports/published/."""
    root = Path(exports_root) if exports_root is not None else default_exports_root()
    root.mkdir(parents=True, exist_ok=True)
    with _exclusive_file_lock(root / ".export.lock"):
        recover_latest_export(root)
        latest_dir = root / "latest"
        _require_verified_latest(latest_dir)
        _cleanup_published_staging(root)
        staging_dir = root / f".published-staging-{os.getpid()}-{uuid.uuid4().hex}"
        staging_dir.mkdir(parents=True, exist_ok=True)
        try:
            _copy_export_files(latest_dir, staging_dir)
            _published_matches_source(latest_dir, staging_dir)
            return publish_staged_app_data(root, staging_dir)
        except Exception:
            if staging_dir.exists():
                shutil.rmtree(staging_dir)
            raise


def main(argv: list[str] | None = None) -> Path:
    import argparse

    parser = argparse.ArgumentParser(
        description="Copy a verified exports/latest/ folder into exports/published/."
    )
    parser.add_argument("--exports-root", type=Path, default=None)
    args = parser.parse_args(argv)
    published = publish_app_data(exports_root=args.exports_root)
    print(
        json.dumps(
            {"publish_app_data": {"published_dir": str(published)}},
            indent=2,
        )
    )
    return published
