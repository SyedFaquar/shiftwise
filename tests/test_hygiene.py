"""Secret hygiene: ignore rules, redaction, and no credentials in outputs."""

from __future__ import annotations

from pathlib import Path

from shiftwise_pipeline.config import load_pipeline_config
from shiftwise_pipeline.land_files import land_files
from shiftwise_pipeline.manifest import load_manifest
from shiftwise_pipeline.redact import redact_exception, redact_text
from shiftwise_pipeline.storage import LocalStorage

REPO_ROOT = Path(__file__).resolve().parents[1]
GITIGNORE = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
REQUIRED_IGNORE_PATTERNS = (
    ".env",
    ".env.*",
    "*.tfvars",
    "*.tfvars.json",
    "*.tfstate",
    "*.tfstate.*",
    ".terraform/",
    "*.pem",
    "*.key",
    "*.p8",
    "*credentials*",
    "*secret*",
)
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "landing"
FAKE_DB_URL = "postgresql://shiftwise:s3cret-value@localhost:5432/shiftwise"
FAKE_R2_SECRET = "r2-secret-access-key-value"


def test_gitignore_blocks_secret_and_local_cloud_files() -> None:
    for pattern in REQUIRED_IGNORE_PATTERNS:
        assert pattern in GITIGNORE
    assert ".aws/" in GITIGNORE
    assert "application_default_credentials.json" in GITIGNORE


def test_pipeline_config_reads_credentials_from_environment(
    monkeypatch,
) -> None:
    monkeypatch.setenv("SUPABASE_RO_DB_URL", FAKE_DB_URL)
    monkeypatch.setenv("R2_SECRET_ACCESS_KEY", FAKE_R2_SECRET)
    monkeypatch.setenv("R2_ACCESS_KEY_ID", "r2-access-key-id")
    monkeypatch.setenv("R2_BUCKET", "shiftwise-analytics")
    monkeypatch.setenv("R2_ACCOUNT_ID", "account123")
    config = load_pipeline_config()
    assert config.db_url == FAKE_DB_URL
    rendered = repr(config)
    assert FAKE_DB_URL not in rendered
    assert FAKE_R2_SECRET not in rendered
    assert "[SET]" in rendered


def test_redact_text_masks_connection_strings_and_env_secrets(monkeypatch) -> None:
    monkeypatch.setenv("SUPABASE_DB_URL", FAKE_DB_URL)
    message = f"could not connect to {FAKE_DB_URL}"
    redacted = redact_text(message)
    assert FAKE_DB_URL not in redacted
    assert "s3cret-value" not in redacted
    assert "[REDACTED]" in redacted
    assert FAKE_DB_URL not in redact_exception(RuntimeError(message))


def test_manifest_and_reason_json_do_not_store_env_secrets(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SUPABASE_DB_URL", FAKE_DB_URL)
    monkeypatch.setenv("R2_SECRET_ACCESS_KEY", FAKE_R2_SECRET)
    storage = LocalStorage(tmp_path)
    storage.write_bytes(
        "landing/client_hr_extract/client_hr_extract_2024-01.csv",
        (FIXTURES / "client_hr_extract_good.csv").read_bytes(),
    )
    storage.write_bytes(
        "landing/client_hr_extract/client_hr_extract_bad.csv",
        (FIXTURES / "client_hr_extract_pii.csv").read_bytes(),
    )
    land_files(storage)
    manifest_text = storage.read_bytes("state/manifest.jsonl").decode("utf-8")
    assert FAKE_DB_URL not in manifest_text
    assert FAKE_R2_SECRET not in manifest_text
    quarantined = next(
        record for record in load_manifest(storage) if record["status"] == "quarantined"
    )
    reason = storage.read_bytes(
        f"quarantine/client_hr_extract/{quarantined['checksum']}/reason.json"
    ).decode("utf-8")
    assert FAKE_DB_URL not in reason
    assert FAKE_R2_SECRET not in reason
    assert "s3cret-value" not in reason
