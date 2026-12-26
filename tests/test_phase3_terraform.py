"""Snowflake Terraform layout, least privilege, and secret hygiene."""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SNOWFLAKE = REPO_ROOT / "infra" / "terraform" / "snowflake"
WORKFLOW = (REPO_ROOT / ".github" / "workflows" / "terraform.yml").read_text(encoding="utf-8")


def test_snowflake_terraform_declares_required_objects() -> None:
    main = (SNOWFLAKE / "main.tf").read_text(encoding="utf-8")
    versions = (SNOWFLAKE / "versions.tf").read_text(encoding="utf-8")
    variables = (SNOWFLAKE / "variables.tf").read_text(encoding="utf-8")
    for schema in (
        "RAW",
        "STAGING",
        "INTERMEDIATE",
        "MARTS",
        "REPORTS",
        "OPS",
        "SNAPSHOTS",
    ):
        assert f'"{schema}"' in main
    assert 'warehouse_size   = "XSMALL"' in main
    assert "auto_suspend     = 60" in main
    assert 'auto_resume      = "true"' in main
    assert "suspend_trigger = 100" in main
    assert 'name            = "SHIFTWISE_MONTHLY"' in main
    assert 'name    = "LOADER"' in main
    assert 'name    = "TRANSFORMER"' in main
    assert 'name    = "REPORTER"' in main
    assert "rsa_public_key" in main
    assert 'name = "shiftwise-snowflake"' in versions
    assert "monthly_credit_quota" in variables
    assert "sensitive   = true" in variables


def test_snowflake_terraform_does_not_commit_secrets() -> None:
    combined = "\n".join(
        path.read_text(encoding="utf-8") for path in SNOWFLAKE.glob("*") if path.is_file()
    )
    assert "BEGIN PRIVATE KEY" not in combined
    assert "BEGIN RSA PRIVATE KEY" not in combined
    assert not list(SNOWFLAKE.glob("*.tfvars"))
    assert not list(SNOWFLAKE.glob("*.tfvars.json"))


def test_terraform_workflow_keeps_sha256_checkout_and_skips_unconfigured_plan() -> None:
    assert "git init --object-format=sha256" in WORKFLOW
    assert "uses: actions/checkout" not in WORKFLOW
    assert "infra/terraform/snowflake" in WORKFLOW
    assert "skipping terraform plan" in WORKFLOW
    assert "terraform fmt -check -recursive" in WORKFLOW
    assert "terraform validate" in WORKFLOW
