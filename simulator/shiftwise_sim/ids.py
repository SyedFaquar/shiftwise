"""Hashed identifier helpers. Worker IDs never embed personal names."""

from __future__ import annotations

import hashlib


def hashed_id(prefix: str, *parts: object) -> str:
    material = "|".join(str(part) for part in parts)
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()[:24]
    return f"{prefix}_{digest}"
