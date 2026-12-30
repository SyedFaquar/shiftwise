"""Fail when a warehouse model or snapshot column lacks a description."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from tests.test_phase3_dbt import TRANSFORM, _run_dbt
from tests.test_phase3_load import _config
from tests.test_phase4_money_models import _build

from shiftwise_pipeline.load_warehouse import load_warehouse
from shiftwise_pipeline.storage import LocalStorage


def test_catalog_columns_have_descriptions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    load_warehouse(storage=storage, config=config)
    _build(config.duckdb_path)
    docs = _run_dbt(["docs", "generate"], config.duckdb_path)
    assert docs.returncode == 0, docs.stdout + docs.stderr
    manifest = json.loads((TRANSFORM / "target" / "manifest.json").read_text(encoding="utf-8"))
    catalog = json.loads((TRANSFORM / "target" / "catalog.json").read_text(encoding="utf-8"))
    missing: list[str] = []
    for unique_id, catalog_node in catalog.get("nodes", {}).items():
        if not (unique_id.startswith("model.") or unique_id.startswith("snapshot.")):
            continue
        documented = manifest.get("nodes", {}).get(unique_id, {}).get("columns", {})
        model_description = str(
            manifest.get("nodes", {}).get(unique_id, {}).get("description") or ""
        ).strip()
        if not model_description:
            missing.append(f"{unique_id} missing model description")
        for column_name in catalog_node.get("columns", {}):
            description = str(documented.get(column_name, {}).get("description") or "").strip()
            if not description:
                missing.append(f"{unique_id}.{column_name}")
    assert missing == []
