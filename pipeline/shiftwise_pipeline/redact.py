"""Redact credentials before logs, exceptions, manifests, or quarantine files."""

from __future__ import annotations

import os
import re
from collections.abc import Iterable

SECRET_ENV_NAMES = (
    "SUPABASE_DB_URL",
    "SUPABASE_RO_DB_URL",
    "R2_ACCESS_KEY_ID",
    "R2_SECRET_ACCESS_KEY",
    "R2_ACCOUNT_ID",
    "CLOUDFLARE_API_TOKEN",
    "CLOUDFLARE_ACCOUNT_ID",
    "TF_API_TOKEN",
    "BLS_API_KEY",
    "GITHUB_TOKEN",
)

_URL_USERINFO = re.compile(r"(://[^:/?#\s]+):([^@/?#\s]+)@")
_BEARER = re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-+=/]+")


def credential_values(extra: Iterable[str] = ()) -> list[str]:
    values = [os.environ.get(name, "").strip() for name in SECRET_ENV_NAMES]
    values.extend(str(item).strip() for item in extra)
    return [value for value in values if len(value) >= 4]


def redact_text(value: object, extra_credentials: Iterable[str] = ()) -> str:
    text = str(value)
    for credential in sorted(credential_values(extra_credentials), key=len, reverse=True):
        text = text.replace(credential, "[REDACTED]")
    text = _URL_USERINFO.sub(r"\1:[REDACTED]@", text)
    text = _BEARER.sub(r"\1[REDACTED]", text)
    return text


def redact_exception(exc: BaseException, extra_credentials: Iterable[str] = ()) -> str:
    return redact_text(exc, extra_credentials)


def assert_no_credentials(payload: object, extra_credentials: Iterable[str] = ()) -> None:
    text = str(payload)
    for credential in credential_values(extra_credentials):
        if credential in text:
            raise RuntimeError("Refusing to persist or print a credential value")
