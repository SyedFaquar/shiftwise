"""Validate the optional agent CI review/fix loop workflows and docs."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
REVIEW_PATH = REPO_ROOT / ".github" / "workflows" / "agent-review.yml"
FIX_PATH = REPO_ROOT / ".github" / "workflows" / "agent-fix.yml"
CI_PATH = REPO_ROOT / ".github" / "workflows" / "ci.yml"
DOC_PATH = REPO_ROOT / "docs" / "agent-ci-loop.md"
SECRET_VALUE_RE = re.compile(
    r"(?:ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"sk-ant-[A-Za-z0-9_-]{20,}|sk-[A-Za-z0-9]{20,})"
)


def _load_workflow(path: Path) -> dict:
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    return payload


def _workflow_triggers(payload: dict) -> dict:
    triggers = payload.get("on", payload.get(True))
    assert isinstance(triggers, dict)
    return triggers


def test_agent_workflows_parse_and_never_use_actions_checkout() -> None:
    for path in (REVIEW_PATH, FIX_PATH):
        text = path.read_text(encoding="utf-8")
        _load_workflow(path)
        assert "actions/checkout" not in text


def test_agent_workflows_use_sha256_git_init() -> None:
    for path in (REVIEW_PATH, FIX_PATH):
        text = path.read_text(encoding="utf-8")
        assert "git init --object-format=sha256" in text


def test_review_workflow_listens_for_ci_workflow_name() -> None:
    review = _load_workflow(REVIEW_PATH)
    ci = _load_workflow(CI_PATH)
    triggers = _workflow_triggers(review)
    assert triggers["workflow_run"]["workflows"] == [ci["name"]]
    assert triggers["workflow_run"]["types"] == ["completed"]
    assert review["jobs"]["review"]["if"] == "github.event.workflow_run.event == 'pull_request'"


def test_review_workflow_is_read_only_capped_and_never_merges() -> None:
    review = _load_workflow(REVIEW_PATH)
    text = REVIEW_PATH.read_text(encoding="utf-8")
    assert review["permissions"]["contents"] == "read"
    assert review["jobs"]["review"]["permissions"]["contents"] == "read"
    assert review["permissions"]["pull-requests"] == "write"
    assert review["permissions"]["issues"] == "write"
    assert review["permissions"]["actions"] == "read"
    assert review["permissions"]["id-token"] == "write"
    assert "contents: write" not in text
    assert "<!-- agent-review-round -->" in text
    assert "rounds" in text and "-ge 3" in text
    assert "agent-loop-stopped" in text
    assert "needs-agent-fix" in text
    assert "gh pr merge" not in text
    assert "never merge" in text.lower()
    assert review["jobs"]["review"]["timeout-minutes"] == 15
    assert review["concurrency"]["cancel-in-progress"] is True
    assert "github.event.workflow_run.head_branch" in review["concurrency"]["group"]
    assert "--max-turns 12" in text
    assert "anthropics/claude-code-action@v1" in text
    assert "AGENT_LOOP_TOKEN" in text
    assert "ANTHROPIC_API_KEY" in text
    assert "CLAUDE_CODE_OAUTH_TOKEN" in text


def test_fix_workflow_gates_on_label_and_blocks_forks() -> None:
    fix = _load_workflow(FIX_PATH)
    text = FIX_PATH.read_text(encoding="utf-8")
    triggers = _workflow_triggers(fix)
    assert triggers["pull_request"]["types"] == ["labeled"]
    job_if = fix["jobs"]["fix"]["if"]
    assert "github.event.label.name == 'needs-agent-fix'" in job_if
    assert "github.event.pull_request.head.repo.full_name == github.repository" in job_if
    assert "AGENT_LOOP_TOKEN" in text
    assert "agent-loop-stopped" in text
    assert "-ge 3" in text
    assert fix["permissions"]["contents"] == "write"
    assert fix["jobs"]["fix"]["timeout-minutes"] == 20
    assert fix["concurrency"]["cancel-in-progress"] is True
    assert "github.event.pull_request.number" in str(fix["concurrency"]["group"])
    assert "uv sync --frozen" in text
    assert "make lint" in text
    assert "make test" in text
    assert "gh pr merge" not in text
    assert "never merge" in text.lower()
    review_text = REVIEW_PATH.read_text(encoding="utf-8")
    assert "fork pull requests are blocked" in review_text.lower()


def test_agent_loop_docs_cover_setup_and_guardrails() -> None:
    text = DOC_PATH.read_text(encoding="utf-8")
    required = [
        "AGENT_LOOP_TOKEN",
        "ANTHROPIC_API_KEY",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "needs-agent-fix",
        "agent-loop-stopped",
        "git init --object-format=sha256",
        "human merge",
        "Bugbot Autofix",
        "3 review rounds",
    ]
    for item in required:
        assert item in text


def test_agent_loop_files_contain_no_hardcoded_secrets() -> None:
    for path in (REVIEW_PATH, FIX_PATH, DOC_PATH):
        text = path.read_text(encoding="utf-8")
        assert SECRET_VALUE_RE.search(text) is None
        assert "BEGIN PRIVATE KEY" not in text
        for line in text.splitlines():
            lowered = line.lower()
            if "secrets." in lowered:
                continue
            assert "ghp_" not in line
            assert "github_pat_" not in line
            assert "sk-ant-" not in line
