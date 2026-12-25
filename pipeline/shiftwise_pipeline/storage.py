"""Object storage backends for local runs and Cloudflare R2."""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from pathlib import Path
from typing import Protocol

from shiftwise_pipeline.config import PipelineConfig, load_pipeline_config


class StorageBackend(Protocol):
    def read_bytes(self, key: str) -> bytes: ...

    def write_bytes(self, key: str, data: bytes) -> None: ...

    def exists(self, key: str) -> bool: ...

    def list_keys(self, prefix: str) -> list[str]: ...

    def copy(self, source_key: str, dest_key: str) -> None: ...

    def delete(self, key: str) -> None: ...


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def normalize_key(key: str) -> str:
    cleaned = key.replace("\\", "/").lstrip("/")
    if ".." in Path(cleaned).parts:
        raise ValueError(f"Illegal storage key: {key}")
    return cleaned


class LocalStorage:
    """Filesystem backend rooted at a local directory."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        return self.root / normalize_key(key)

    def read_bytes(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def write_bytes(self, key: str, data: bytes) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def list_keys(self, prefix: str) -> list[str]:
        prefix = normalize_key(prefix) if prefix else ""
        keys: list[str] = []
        if not self.root.exists():
            return keys
        for path in self.root.rglob("*"):
            if not path.is_file():
                continue
            relative = path.relative_to(self.root).as_posix()
            if relative.startswith(prefix):
                keys.append(relative)
        return sorted(keys)

    def copy(self, source_key: str, dest_key: str) -> None:
        self.write_bytes(dest_key, self.read_bytes(source_key))

    def delete(self, key: str) -> None:
        path = self._path(key)
        if path.is_file():
            path.unlink()


class R2Storage:
    """S3-compatible Cloudflare R2 backend."""

    def __init__(
        self,
        bucket: str,
        access_key_id: str,
        secret_access_key: str,
        account_id: str = "",
        endpoint_url: str = "",
    ) -> None:
        import boto3

        self.bucket = bucket
        resolved_endpoint = endpoint_url or f"https://{account_id}.r2.cloudflarestorage.com"
        self.client = boto3.client(
            "s3",
            endpoint_url=resolved_endpoint,
            aws_access_key_id=access_key_id,
            aws_secret_access_key=secret_access_key,
            region_name="auto",
        )

    def read_bytes(self, key: str) -> bytes:
        response = self.client.get_object(Bucket=self.bucket, Key=normalize_key(key))
        return response["Body"].read()

    def write_bytes(self, key: str, data: bytes) -> None:
        self.client.put_object(Bucket=self.bucket, Key=normalize_key(key), Body=data)

    def exists(self, key: str) -> bool:
        from botocore.exceptions import ClientError

        try:
            self.client.head_object(Bucket=self.bucket, Key=normalize_key(key))
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in {"404", "NoSuchKey", "NotFound"}:
                return False
            raise
        return True

    def list_keys(self, prefix: str) -> list[str]:
        keys: list[str] = []
        paginator = self.client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix=normalize_key(prefix)):
            for item in page.get("Contents", []):
                keys.append(item["Key"])
        return sorted(keys)

    def copy(self, source_key: str, dest_key: str) -> None:
        self.client.copy_object(
            Bucket=self.bucket,
            CopySource={"Bucket": self.bucket, "Key": normalize_key(source_key)},
            Key=normalize_key(dest_key),
        )

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=normalize_key(key))


def get_storage(config: PipelineConfig | None = None) -> StorageBackend:
    resolved = config or load_pipeline_config()
    if resolved.use_r2:
        return R2Storage(
            bucket=resolved.r2_bucket,
            access_key_id=resolved.r2_access_key_id,
            secret_access_key=resolved.r2_secret_access_key,
            account_id=resolved.r2_account_id,
            endpoint_url=resolved.r2_endpoint_url,
        )
    return LocalStorage(resolved.storage_root)


def read_json(storage: StorageBackend, key: str) -> dict | list | None:
    import json

    if not storage.exists(key):
        return None
    return json.loads(storage.read_bytes(key).decode("utf-8"))


def write_json(storage: StorageBackend, key: str, payload: object) -> None:
    import json

    data = json.dumps(payload, indent=2, sort_keys=True, default=str).encode("utf-8") + b"\n"
    storage.write_bytes(key, data)


def iter_data_keys(keys: Iterable[str]) -> list[str]:
    skip_names = {"reason.json", ".gitkeep"}
    return [key for key in keys if Path(key).name not in skip_names]
