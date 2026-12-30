"""Published Community Cloud exports: source order, labels, and publish refusals."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import date
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from app.lib.data import health_snapshot, load_app_tables, missing_tables, tieout_summary
from app.lib.paths import (
    exports_dir,
    is_published_exports,
    is_sample_exports,
    published_exports_dir,
    sample_exports_dir,
)
from streamlit.testing.v1 import AppTest

from shiftwise_pipeline.export_marts import ExportError, table_to_parquet_bytes
from shiftwise_pipeline.publish_app_data import publish_app_data
from shiftwise_pipeline.storage import sha256_bytes

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_DIR = REPO_ROOT / "exports" / "sample"
APP_PATH = REPO_ROOT / "app" / "streamlit_app.py"
APP_TEST_TIMEOUT = 180


def _run_app() -> AppTest:
    last_error: RuntimeError | None = None
    for _ in range(2):
        app = AppTest.from_file(str(APP_PATH), default_timeout=APP_TEST_TIMEOUT)
        try:
            app.run()
        except RuntimeError as exc:
            if "timed out" not in str(exc):
                raise
            last_error = exc
            continue
        return app
    assert last_error is not None
    raise last_error


@pytest.fixture(scope="module", autouse=True)
def _warm_streamlit_apptest() -> None:
    """Pay Streamlit's first AppTest startup cost before the labeled cases."""
    _run_app()


def _copy_sample(dest: Path) -> Path:
    dest.mkdir(parents=True, exist_ok=True)
    for path in SAMPLE_DIR.iterdir():
        if path.is_file():
            shutil.copy2(path, dest / path.name)
    return dest


def _write_health(path: Path, **overrides: object) -> None:
    row = {
        "run_id": "published-run",
        "exported_at": "2026-01-15T12:00:00+00:00",
        "data_through_date": "2026-01-10",
        "status": "healthy",
        "stale": False,
        "tieout_passed": True,
        "detection_rate": 1.0,
        "defects_planted": 6,
        "defects_detected": 6,
        "latest_break_periods": 0,
    }
    row.update(overrides)
    pq.write_table(pa.Table.from_pylist([row]), path)


def _seed_latest(exports_root: Path) -> Path:
    return _copy_sample(exports_root / "latest")


def _metric_map(app: AppTest) -> dict[str, str]:
    return {metric.label: str(metric.value) for metric in app.metric}


def test_exports_dir_prefers_latest_then_published_then_sample(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SHIFTWISE_EXPORTS_DIR", raising=False)
    monkeypatch.setattr("app.lib.paths.repo_root", lambda: tmp_path)
    sample = tmp_path / "exports" / "sample"
    published = tmp_path / "exports" / "published"
    latest = tmp_path / "exports" / "latest"
    _copy_sample(sample)
    assert exports_dir() == sample
    assert is_sample_exports() is True
    assert is_published_exports() is False

    _copy_sample(published)
    assert exports_dir() == published
    assert is_published_exports() is True
    assert is_sample_exports() is False

    _copy_sample(latest)
    assert exports_dir() == latest
    assert is_published_exports() is False
    assert is_sample_exports() is False


def test_empty_published_folder_falls_back_to_sample(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SHIFTWISE_EXPORTS_DIR", raising=False)
    monkeypatch.setattr("app.lib.paths.repo_root", lambda: tmp_path)
    _copy_sample(tmp_path / "exports" / "sample")
    (tmp_path / "exports" / "published").mkdir(parents=True)
    (tmp_path / "exports" / "latest").mkdir(parents=True)
    assert exports_dir() == tmp_path / "exports" / "sample"


def test_published_health_keeps_real_dates_and_computed_status() -> None:
    health = pd.DataFrame(
        [
            {
                "data_through_date": "2026-01-10",
                "exported_at": "2026-01-15T12:00:00+00:00",
                "status": "healthy",
                "stale": False,
                "tieout_passed": True,
                "detection_rate": 1.0,
                "defects_planted": 6,
                "defects_detected": 6,
                "run_id": "published-run",
                "latest_break_periods": 0,
            }
        ]
    )
    fresh = health_snapshot(health, today=date(2026, 1, 16), stale_after_days=7)
    assert fresh["status"] == "healthy"
    assert fresh["status"] != "sample"
    assert fresh["data_through_date"] == "2026-01-10"
    assert fresh["last_run"] == "2026-01-15T12:00:00+00:00"
    stale = health_snapshot(health, today=date(2026, 1, 20), stale_after_days=7)
    assert stale["stale"] is True
    assert stale["status"] == "stale"


def test_publish_app_data_copies_verified_latest_atomically(tmp_path: Path) -> None:
    exports_root = tmp_path / "exports"
    latest = _seed_latest(exports_root)
    published = publish_app_data(exports_root=exports_root)
    assert published == exports_root / "published"
    assert (published / "export_manifest.json").read_bytes() == (
        latest / "export_manifest.json"
    ).read_bytes()
    for path in latest.iterdir():
        if path.is_file():
            assert (published / path.name).read_bytes() == path.read_bytes()
    assert not list(exports_root.glob(".published-staging*"))

    previous = {path.name: path.read_bytes() for path in published.iterdir() if path.is_file()}
    target = latest / "app_health.parquet"
    target.write_bytes(target.read_bytes() + b"tamper")
    with pytest.raises(ExportError, match="checksum"):
        publish_app_data(exports_root=exports_root)
    current = {path.name: path.read_bytes() for path in published.iterdir() if path.is_file()}
    assert current == previous


def test_publish_app_data_replaces_published_only_after_a_complete_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    exports_root = tmp_path / "exports"
    latest = _seed_latest(exports_root)
    published = publish_app_data(exports_root=exports_root)
    original = {path.name: path.read_bytes() for path in published.iterdir() if path.is_file()}

    def _boom(source: Path, dest: Path) -> None:
        dest.mkdir(parents=True, exist_ok=True)
        first = next(path for path in sorted(source.iterdir()) if path.is_file())
        (dest / first.name).write_bytes(first.read_bytes())
        raise OSError("simulated copy failure")

    monkeypatch.setattr("shiftwise_pipeline.publish_app_data._copy_export_files", _boom)
    with pytest.raises(OSError, match="simulated copy failure"):
        publish_app_data(exports_root=exports_root)
    current = {path.name: path.read_bytes() for path in published.iterdir() if path.is_file()}
    assert current == original
    assert (latest / "export_manifest.json").is_file()
    assert not list(exports_root.glob(".published-staging*"))


@pytest.mark.parametrize(
    ("mutate", "match"),
    [
        ("missing", "missing or incomplete"),
        ("incomplete", "missing or incomplete"),
        ("checksum", "checksum"),
        ("tieout", "tie-out failed"),
        ("bad_json", "not valid JSON"),
    ],
)
def test_publish_app_data_refuses_unverified_latest(
    tmp_path: Path, mutate: str, match: str
) -> None:
    exports_root = tmp_path / "exports"
    if mutate != "missing":
        latest = _seed_latest(exports_root)
        if mutate == "incomplete":
            (latest / "mart_reconciliation.parquet").unlink()
        elif mutate == "checksum":
            target = latest / "app_health.parquet"
            target.write_bytes(target.read_bytes() + b"tamper")
        elif mutate == "tieout":
            failed = pa.table(
                {
                    "check_name": ["report_transactions_vs_facts"],
                    "left_value": [3.0],
                    "right_value": [2.0],
                    "passed": [False],
                }
            )
            payload = table_to_parquet_bytes(failed)
            (latest / "rpt_md_tieout.parquet").write_bytes(payload)
            manifest_path = latest / "export_manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["tables"]["rpt_md_tieout"]["sha256"] = sha256_bytes(payload)
            manifest_path.write_text(
                json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
        elif mutate == "bad_json":
            (latest / "export_manifest.json").write_text("{", encoding="utf-8")
    with pytest.raises(ExportError, match=match):
        publish_app_data(exports_root=exports_root)
    assert not (exports_root / "published").exists()


def test_make_publish_app_data_refuses_missing_latest(tmp_path: Path) -> None:
    env = os.environ.copy()
    env["PATH"] = str(Path.home() / ".local" / "bin") + os.pathsep + env.get("PATH", "")
    env["PYTHONPATH"] = "simulator:pipeline:.:app"
    env["SHIFTWISE_EXPORTS_ROOT"] = str(tmp_path / "exports")
    result = subprocess.run(
        ["make", "publish-app-data"],
        cwd=REPO_ROOT,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "missing or incomplete" in (result.stdout + result.stderr)
    assert not (tmp_path / "exports" / "published").exists()


def test_app_renders_published_data_without_sample_label(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SHIFTWISE_EXPORTS_DIR", raising=False)
    monkeypatch.setattr("app.lib.paths.repo_root", lambda: tmp_path)
    _copy_sample(tmp_path / "exports" / "sample")
    published = _copy_sample(tmp_path / "exports" / "published")
    _write_health(published / "app_health.parquet")
    app = _run_app()
    assert not app.exception
    info_text = " ".join(str(item.value) for item in app.info)
    assert "Published data" in info_text
    assert "Sample data" not in info_text
    metrics = _metric_map(app)
    assert metrics["Data through"] == "2026-01-10"
    assert metrics["Last run"] == "2026-01-15"
    assert metrics["Status"] != "sample"
    assert metrics["Status"] in {"healthy", "stale", "attention", "degraded", "error"}
    detected = metrics.get("Detected / planted")
    if detected is not None:
        assert detected == "2 / 2"


def test_app_published_data_still_warns_when_stale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SHIFTWISE_EXPORTS_DIR", raising=False)
    monkeypatch.setattr("app.lib.paths.repo_root", lambda: tmp_path)
    _copy_sample(tmp_path / "exports" / "sample")
    published = _copy_sample(tmp_path / "exports" / "published")
    _write_health(
        published / "app_health.parquet",
        data_through_date="2025-01-01",
        exported_at="2025-01-02T00:00:00+00:00",
        status="healthy",
    )
    app = _run_app()
    assert not app.exception
    warnings = " ".join(str(item.value) for item in app.warning)
    assert "more than 7 days before today" in warnings
    metrics = _metric_map(app)
    assert metrics["Status"] == "stale"
    assert metrics["Status"] != "sample"


def test_app_sample_fallback_keeps_sample_label(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SHIFTWISE_EXPORTS_DIR", raising=False)
    monkeypatch.setattr("app.lib.paths.repo_root", lambda: tmp_path)
    _copy_sample(tmp_path / "exports" / "sample")
    app = _run_app()
    assert not app.exception
    info_text = " ".join(str(item.value) for item in app.info)
    assert "Sample data" in info_text
    assert _metric_map(app)["Status"] == "sample"


def test_committed_sample_helpers_still_resolve() -> None:
    assert sample_exports_dir() == REPO_ROOT / "exports" / "sample"
    assert published_exports_dir() == REPO_ROOT / "exports" / "published"
    loaded = load_app_tables(SAMPLE_DIR)
    assert missing_tables(loaded) == []
    assert tieout_summary(loaded["rpt_md_tieout"].frame)["all_passed"] is True


def test_committed_published_export_is_the_full_run() -> None:
    published = REPO_ROOT / "exports" / "published"
    loaded = load_app_tables(published)
    assert missing_tables(loaded) == []
    health = health_snapshot(loaded["app_health"].frame)
    tieout = tieout_summary(loaded["rpt_md_tieout"].frame)
    detection = loaded["defect_detection"].frame
    assert health["defects_planted"] == 6
    assert health["defects_detected"] == 6
    assert health["detection_rate"] == 1.0
    assert health["status"] != "sample"
    assert int(len(detection)) == 6
    assert tieout == {"checks": 13, "passed": 13, "failed": 0, "all_passed": True}
    manifest = json.loads((published / "export_manifest.json").read_text(encoding="utf-8"))
    assert manifest["detection"]["planted"] == 6
    assert manifest["detection"]["detected"] == 6
    assert manifest["health"]["tieout_passed"] is True


def test_app_renders_committed_published_export(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SHIFTWISE_EXPORTS_DIR", str(REPO_ROOT / "exports" / "published"))
    app = _run_app()
    assert not app.exception
    info_text = " ".join(str(item.value) for item in app.info)
    assert "Published data" in info_text
    assert "Sample data" not in info_text
    metrics = _metric_map(app)
    assert metrics["Data through"] == "2025-12-31"
    assert metrics["Last run"] == "2026-12-30"
    assert metrics["Status"] != "sample"
    assert metrics["Detected / planted"] == "6 / 6"
    assert metrics["Checks passed"] == "13 / 13"
