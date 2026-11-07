"""Object storage for uploaded files, isolated per user.

Local disk in development, S3 in production (STORAGE_BACKEND=s3). Keys always start with
the owner's user id, so whole-account deletion is a single prefix delete. Objects are
private: the bucket is never public and files are only read server-side.
"""

import asyncio
import shutil
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any, Protocol

from app.config import get_settings


class Storage(Protocol):
    async def put(self, user_id: uuid.UUID, data: bytes, suffix: str) -> str: ...
    async def get(self, key: str) -> bytes: ...
    async def delete_user(self, user_id: uuid.UUID) -> None: ...


def _new_key(user_id: uuid.UUID, suffix: str) -> str:
    return f"{user_id}/{uuid.uuid4().hex}{suffix}"


class LocalStorage:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if not path.is_relative_to(self.root):  # defence in depth against path traversal
            raise ValueError("invalid storage key")
        return path

    async def put(self, user_id: uuid.UUID, data: bytes, suffix: str) -> str:
        key = _new_key(user_id, suffix)
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return key

    async def get(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    async def delete_user(self, user_id: uuid.UUID) -> None:
        shutil.rmtree(self._path(str(user_id)), ignore_errors=True)


class S3Storage:
    """boto3 is synchronous, so calls run in worker threads to keep the event loop free.
    Credentials come from the environment / instance role (never from code or settings)."""

    def __init__(self, bucket: str, region: str, client: Any = None) -> None:
        import boto3

        self.bucket = bucket
        self.s3 = client or boto3.client("s3", region_name=region)

    async def put(self, user_id: uuid.UUID, data: bytes, suffix: str) -> str:
        key = _new_key(user_id, suffix)
        await asyncio.to_thread(
            self.s3.put_object,
            Bucket=self.bucket,
            Key=key,
            Body=data,
            ContentType="application/pdf" if suffix == ".pdf" else "application/octet-stream",
            ServerSideEncryption="AES256",
        )
        return key

    async def get(self, key: str) -> bytes:
        obj = await asyncio.to_thread(self.s3.get_object, Bucket=self.bucket, Key=key)
        body: bytes = await asyncio.to_thread(obj["Body"].read)
        return body

    async def delete_user(self, user_id: uuid.UUID) -> None:
        def _delete() -> None:
            paginator = self.s3.get_paginator("list_objects_v2")
            for page in paginator.paginate(Bucket=self.bucket, Prefix=f"{user_id}/"):
                keys = [{"Key": o["Key"]} for o in page.get("Contents", [])]
                if keys:  # delete_objects takes at most 1000 keys = one page
                    self.s3.delete_objects(Bucket=self.bucket, Delete={"Objects": keys})

        await asyncio.to_thread(_delete)


@lru_cache
def get_storage() -> Storage:
    s = get_settings()
    if s.storage_backend == "s3":
        return S3Storage(s.s3_bucket, s.aws_region)
    return LocalStorage(s.storage_dir)
