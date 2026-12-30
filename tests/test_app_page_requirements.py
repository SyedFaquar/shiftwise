"""Per-page export requirements and Adoption empty-maturity copy."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import streamlit as st
from app.lib.paths import CORE_REQUIRED_TABLES, repo_root
from streamlit.testing.v1 import AppTest

SAMPLE_DIR = repo_root() / "exports" / "sample"
MISSING_ADOPTION_MESSAGE = (
    "Adoption cohorts are not in this export yet; run a full export and make publish-app-data."
)
PAGE_MODULES = {
    "Overview": "app.views.overview",
    "Reconciliation": "app.views.reconciliation",
    "State report": "app.views.state_report",
    "Adoption": "app.views.adoption",
}


def _copy_sample(destination: Path, *, include_adoption: bool) -> Path:
    destination.mkdir(parents=True, exist_ok=True)
    for path in SAMPLE_DIR.iterdir():
        if path.name == "mart_adoption_cohorts.parquet" and not include_adoption:
            continue
        if path.is_file():
            shutil.copy2(path, destination / path.name)
    return destination


def _page_script(directory: Path, title: str) -> Path:
    script = directory / f"{title.lower().replace(' ', '_')}.py"
    script.write_text(
        "import sys\n"
        f"sys.path.insert(0, {str(repo_root())!r})\n"
        f"from {PAGE_MODULES[title]} import render\n"
        "render()\n",
        encoding="utf-8",
    )
    return script


def _run_page(
    title: str,
    monkeypatch: pytest.MonkeyPatch,
    exports_dir: Path,
    script_dir: Path,
) -> AppTest:
    monkeypatch.setenv("SHIFTWISE_EXPORTS_DIR", str(exports_dir))
    st.cache_data.clear()
    app = AppTest.from_file(str(_page_script(script_dir, title)), default_timeout=45)
    app.run()
    return app


def _joined(elements) -> str:
    return " ".join(str(item.value) for item in elements)


def test_core_pages_render_when_only_adoption_cohorts_are_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    exports_dir = _copy_sample(tmp_path / "exports", include_adoption=False)
    assert not (exports_dir / "mart_adoption_cohorts.parquet").exists()
    for name in CORE_REQUIRED_TABLES:
        assert (exports_dir / f"{name}.parquet").is_file()

    for title in ("Overview", "Reconciliation", "State report"):
        app = _run_page(title, monkeypatch, exports_dir, tmp_path)
        assert not app.exception
        assert "Required Parquet exports are missing" not in _joined(app.error)
        assert "mart_adoption_cohorts.parquet" not in _joined(app.error)
        assert app.title[0].value == title

    adoption = _run_page("Adoption", monkeypatch, exports_dir, tmp_path)
    assert not adoption.exception
    assert "Required Parquet exports are missing" not in _joined(adoption.error)
    assert MISSING_ADOPTION_MESSAGE in _joined(adoption.info)


def test_core_page_still_errors_when_a_core_table_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    exports_dir = _copy_sample(tmp_path / "exports", include_adoption=True)
    (exports_dir / "mart_reconciliation.parquet").unlink()
    app = _run_page("Overview", monkeypatch, exports_dir, tmp_path)
    visible = " ".join(
        [
            _joined(app.error),
            _joined(app.markdown),
            _joined(app.text),
        ]
    )
    assert "Required Parquet exports are missing" in visible
    assert "mart_reconciliation.parquet" in visible


def test_adoption_page_says_when_no_cohorts_are_mature(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    exports_dir = _copy_sample(tmp_path / "exports", include_adoption=True)
    app = _run_page("Adoption", monkeypatch, exports_dir, tmp_path)
    assert not app.exception
    metric_values = [str(item.value) for item in app.metric]
    assert "No mature cohorts yet" in metric_values
    assert "n/a" not in metric_values
    assert "No mature cohorts yet" in _joined(app.info)
