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


def app_required_tables() -> tuple[str, ...]:
    from app.lib.paths import REQUIRED_TABLES

    return REQUIRED_TABLES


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
    tables_meta = manifest.get("tables")
    if not isinstance(tables_meta, dict):
        raise ExportError("Refusing to publish app data: latest export is missing or incomplete")
    for name in app_required_tables():
        path = latest_dir / f"{name}.parquet"
        meta = tables_meta.get(name)
        expected = meta.get("sha256") if isinstance(meta, dict) else None
        if not path.is_file() or expected != sha256_bytes(path.read_bytes()):
            raise ExportError(
                "Refusing to publish app data: latest export is incomplete "
                "or a manifest checksum does not match"
            )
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


def published_manifest_for_app(manifest: dict[str, object]) -> dict[str, object]:
    tables_meta = manifest.get("tables")
    if not isinstance(tables_meta, dict):
        raise ExportError("Refusing to publish app data: latest export is missing or incomplete")
    filtered_tables: dict[str, object] = {}
    for name in app_required_tables():
        meta = tables_meta.get(name)
        if not isinstance(meta, dict) or "sha256" not in meta:
            raise ExportError(
                "Refusing to publish app data: latest export is missing or incomplete"
            )
        filtered_tables[name] = meta
    published = dict(manifest)
    published["tables"] = filtered_tables
    return published


def _copy_export_files(source: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    manifest = published_manifest_for_app(_load_latest_manifest(source))
    for name in app_required_tables():
        _write_local(dest / f"{name}.parquet", (source / f"{name}.parquet").read_bytes())
    manifest_bytes = json.dumps(manifest, indent=2, sort_keys=True, default=str).encode("utf-8") + (
        b"\n"
    )
    _write_local(dest / "export_manifest.json", manifest_bytes)


def _verify_published_subset(directory: Path) -> None:
    manifest = _load_latest_manifest(directory)
    tables_meta = manifest.get("tables")
    if not isinstance(tables_meta, dict):
        raise ExportError("Refusing to publish app data: staged copy is incomplete")
    expected_names = set(app_required_tables())
    if set(tables_meta) != expected_names:
        raise ExportError("Refusing to publish app data: staged copy is incomplete")
    parquet_names = {path.stem for path in directory.glob("*.parquet")}
    if parquet_names != expected_names:
        raise ExportError("Refusing to publish app data: staged copy is incomplete")
    if not (directory / "export_manifest.json").is_file():
        raise ExportError("Refusing to publish app data: staged copy is missing the manifest")
    for name in app_required_tables():
        path = directory / f"{name}.parquet"
        meta = tables_meta.get(name)
        expected = meta.get("sha256") if isinstance(meta, dict) else None
        if not path.is_file() or expected != sha256_bytes(path.read_bytes()):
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
    """Copy verified app tables from exports/latest/ into exports/published/."""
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
            _verify_published_subset(staging_dir)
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
