"""Object storage for uploaded files, isolated per user.

Local disk in development. An S3 implementation with the same interface is added for
production (M5). Keys always start with the owner's user id, so whole-account deletion
is a single prefix delete.
"""

import shutil
import uuid
from pathlib import Path
from typing import Protocol

from app.config import get_settings


class Storage(Protocol):
    async def put(self, user_id: uuid.UUID, data: bytes, suffix: str) -> str: ...
    async def get(self, key: str) -> bytes: ...
    async def delete_user(self, user_id: uuid.UUID) -> None: ...


class LocalStorage:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if not path.is_relative_to(self.root):  # defence in depth against path traversal
            raise ValueError("invalid storage key")
        return path

    async def put(self, user_id: uuid.UUID, data: bytes, suffix: str) -> str:
        key = f"{user_id}/{uuid.uuid4().hex}{suffix}"
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return key

    async def get(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    async def delete_user(self, user_id: uuid.UUID) -> None:
        shutil.rmtree(self._path(str(user_id)), ignore_errors=True)


def get_storage() -> Storage:
    return LocalStorage(get_settings().storage_dir)
