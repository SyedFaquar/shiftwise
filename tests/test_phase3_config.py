"""Phase 3 warehouse target and Snowflake environment validation."""

from __future__ import annotations

from pathlib import Path

import pytest

from shiftwise_pipeline.config import load_pipeline_config, resolve_warehouse_target

FAKE_PRIVATE_KEY = "-----BEGIN PRIVATE KEY-----\nfake-phase3-key\n-----END PRIVATE KEY-----"


def _clear_snowflake(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "SNOWFLAKE_ACCOUNT",
        "SNOWFLAKE_ORGANIZATION_NAME",
        "SNOWFLAKE_ACCOUNT_NAME",
        "SNOWFLAKE_USER",
        "SNOWFLAKE_PRIVATE_KEY",
        "SNOWFLAKE_PRIVATE_KEY_PATH",
        "SNOWFLAKE_PRIVATE_KEY_PASSPHRASE",
        "SNOWFLAKE_WAREHOUSE",
        "SNOWFLAKE_DATABASE",
        "SNOWFLAKE_SCHEMA",
        "SNOWFLAKE_ROLE",
        "SNOWFLAKE_STAGE",
        "SHIFTWISE_WAREHOUSE_TARGET",
        "SHIFTWISE_DUCKDB_PATH",
    ):
        monkeypatch.delenv(name, raising=False)


def test_default_target_is_duckdb_when_snowflake_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_snowflake(monkeypatch)
    config = load_pipeline_config()
    assert config.warehouse_target == "duckdb"
    assert config.use_snowflake is False
    assert config.duckdb_path.name == "dev.duckdb"


def test_full_snowflake_config_selects_prod(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _clear_snowflake(monkeypatch)
    monkeypatch.setenv("SNOWFLAKE_ACCOUNT", "org-account")
    monkeypatch.setenv("SNOWFLAKE_USER", "SHIFTWISE_LOADER")
    monkeypatch.setenv("SNOWFLAKE_PRIVATE_KEY", FAKE_PRIVATE_KEY)
    monkeypatch.setenv("SHIFTWISE_DUCKDB_PATH", str(tmp_path / "unused.duckdb"))
    config = load_pipeline_config()
    assert config.warehouse_target == "snowflake"
    assert "fake-phase3-key" not in repr(config)
    assert "[SET]" in repr(config)


def test_org_and_account_name_form_identifier(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_snowflake(monkeypatch)
    monkeypatch.setenv("SNOWFLAKE_ORGANIZATION_NAME", "shiftorg")
    monkeypatch.setenv("SNOWFLAKE_ACCOUNT_NAME", "shiftacct")
    monkeypatch.setenv("SNOWFLAKE_USER", "SHIFTWISE_LOADER")
    key_path = Path("/tmp/shiftwise-unused.p8")
    monkeypatch.setenv("SNOWFLAKE_PRIVATE_KEY_PATH", str(key_path))
    config = load_pipeline_config()
    assert config.snowflake_account == "shiftorg-shiftacct"


@pytest.mark.parametrize(
    "present",
    [
        {"SNOWFLAKE_ACCOUNT": "org-account"},
        {"SNOWFLAKE_USER": "SHIFTWISE_LOADER"},
        {"SNOWFLAKE_PRIVATE_KEY": FAKE_PRIVATE_KEY},
        {"SNOWFLAKE_WAREHOUSE": "SHIFTWISE_WH"},
        {"SNOWFLAKE_ORGANIZATION_NAME": "shiftorg"},
    ],
)
def test_partial_snowflake_config_is_rejected(
    monkeypatch: pytest.MonkeyPatch, present: dict[str, str]
) -> None:
    _clear_snowflake(monkeypatch)
    for name, value in present.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(RuntimeError, match="Partial Snowflake configuration"):
        load_pipeline_config()


def test_prod_target_without_credentials_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_snowflake(monkeypatch)
    monkeypatch.setenv("SHIFTWISE_WAREHOUSE_TARGET", "prod")
    with pytest.raises(RuntimeError, match="Partial Snowflake configuration"):
        load_pipeline_config()


def test_explicit_dev_target_stays_on_duckdb(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_snowflake(monkeypatch)
    monkeypatch.setenv("SHIFTWISE_WAREHOUSE_TARGET", "dev")
    monkeypatch.setenv("SNOWFLAKE_ACCOUNT", "org-account")
    monkeypatch.setenv("SNOWFLAKE_USER", "SHIFTWISE_LOADER")
    monkeypatch.setenv("SNOWFLAKE_PRIVATE_KEY", FAKE_PRIVATE_KEY)
    assert resolve_warehouse_target() == "duckdb"
    assert load_pipeline_config().warehouse_target == "duckdb"


def test_unknown_warehouse_target_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_snowflake(monkeypatch)
    monkeypatch.setenv("SHIFTWISE_WAREHOUSE_TARGET", "motherduck")
    with pytest.raises(RuntimeError, match="SHIFTWISE_WAREHOUSE_TARGET"):
        resolve_warehouse_target()
