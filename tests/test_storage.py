"""Local storage backend used by extract and landing tests."""

from __future__ import annotations

from pathlib import Path

from shiftwise_pipeline.storage import LocalStorage, sha256_bytes


def test_local_storage_round_trip(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    storage.write_bytes("landing/demo.txt", b"shiftwise")
    assert storage.exists("landing/demo.txt")
    assert storage.read_bytes("landing/demo.txt") == b"shiftwise"
    storage.copy("landing/demo.txt", "raw/demo.txt")
    assert storage.list_keys("raw/") == ["raw/demo.txt"]
    assert sha256_bytes(b"shiftwise") == sha256_bytes(storage.read_bytes("raw/demo.txt"))
