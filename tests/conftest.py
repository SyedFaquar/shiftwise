"""Shared pytest fixtures for Shiftwise."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _fast_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep tenacity retry tests from sleeping between attempts."""
    monkeypatch.setattr("time.sleep", lambda *_args, **_kwargs: None)
