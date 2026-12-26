"""Redact credentials before logs, exceptions, manifests, or quarantine files."""

from __future__ import annotations

import os
import re
from collections.abc import Iterable
from urllib.parse import unquote

SECRET_ENV_NAMES = (
    "SUPABASE_DB_URL",
    "SUPABASE_RO_DB_URL",
    "R2_ACCESS_KEY_ID",
    "R2_SECRET_ACCESS_KEY",
    "R2_ACCOUNT_ID",
    "CLOUDFLARE_API_TOKEN",
    "CLOUDFLARE_ACCOUNT_ID",
    "TF_API_TOKEN",
    "TF_TOKEN_APP_TERRAFORM_IO",
    "BLS_API_KEY",
    "GITHUB_TOKEN",
    "SNOWFLAKE_PRIVATE_KEY",
    "SNOWFLAKE_PRIVATE_KEY_PASSPHRASE",
    "SNOWFLAKE_TERRAFORM_PRIVATE_KEY",
)

_SCHEME_AUTHORITY = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*://)([^/\s?#]+)")
_HOST_FRAGMENT = re.compile(r"(?<![A-Za-z0-9._-])([^\s'\"/@]+@[A-Za-z0-9.-]+)")
_BEARER = re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-+=/]+")


def _authority_secrets(url: str) -> list[str]:
    secrets: list[str] = []
    if "://" not in url:
        return secrets
    rest = url.split("://", 1)[1]
    authority = rest.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    if "@" not in authority:
        return secrets
    userinfo, _host = authority.rsplit("@", 1)
    secrets.append(userinfo)
    if ":" in userinfo:
        _user, password = userinfo.split(":", 1)
        secrets.append(password)
        secrets.append(unquote(password))
    secrets.append(authority)
    return [item for item in secrets if item]


def credential_values(extra: Iterable[str] = ()) -> list[str]:
    values = [os.environ.get(name, "").strip() for name in SECRET_ENV_NAMES]
    extras = [str(item).strip() for item in extra]
    values.extend(extras)
    for item in list(values):
        values.extend(_authority_secrets(item))
    return [value for value in values if len(value) >= 4]


def _redact_url_userinfo(text: str) -> str:
    def replace(match: re.Match[str]) -> str:
        scheme, authority = match.group(1), match.group(2)
        if "@" not in authority:
            return match.group(0)
        _userinfo, host = authority.rsplit("@", 1)
        return f"{scheme}[REDACTED]@{host}"

    return _SCHEME_AUTHORITY.sub(replace, text)


def redact_text(value: object, extra_credentials: Iterable[str] = ()) -> str:
    text = str(value)
    for credential in sorted(set(credential_values(extra_credentials)), key=len, reverse=True):
        text = text.replace(credential, "[REDACTED]")
    text = _redact_url_userinfo(text)
    text = _HOST_FRAGMENT.sub("[REDACTED]", text)
    text = _BEARER.sub(r"\1[REDACTED]", text)
    return text


def redact_exception(exc: BaseException, extra_credentials: Iterable[str] = ()) -> str:
    return redact_text(exc, extra_credentials)


def assert_no_credentials(payload: object, extra_credentials: Iterable[str] = ()) -> None:
    text = str(payload)
    for credential in credential_values(extra_credentials):
        if credential in text:
            raise RuntimeError("Refusing to persist or print a credential value")
