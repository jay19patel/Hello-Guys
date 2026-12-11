"""Unified file storage abstraction and safe local filesystem adapter."""

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

from app.core.exceptions import ValidationError


@dataclass(frozen=True, slots=True)
class StoredFile:
    """Result metadata after persisting an uploaded or generated file."""

    relative_path: str
    size_bytes: int
    content_type: str


@runtime_checkable
class StoragePort(Protocol):
    """Storage interface enabling local disk now and S3/R2 swap later (OCP/LSP)."""

    async def save_bytes(
        self,
        relative_path: str,
        content: bytes,
        *,
        content_type: str = "application/octet-stream",
    ) -> StoredFile: ...

    async def delete(self, relative_path: str) -> bool: ...
    def resolve_path(self, relative_path: str) -> Path: ...


class LocalStorageAdapter:
    """Safe path-traversal-proof local filesystem storage adapter."""

    def __init__(self, root: Path, *, max_bytes: int = 25 * 1024 * 1024) -> None:
        self._root = root.expanduser().resolve()
        self._max_bytes = max_bytes

    def resolve_path(self, relative_path: str) -> Path:
        clean = relative_path.lstrip("/")
        candidate = (self._root / clean).resolve()
        if self._root not in candidate.parents and candidate != self._root:
            raise ValidationError("Invalid storage path traversal attempt.", code="invalid_path")
        return candidate

    async def save_bytes(
        self,
        relative_path: str,
        content: bytes,
        *,
        content_type: str = "application/octet-stream",
    ) -> StoredFile:
        if len(content) > self._max_bytes:
            raise ValidationError(
                f"File exceeds maximum size limit of {self._max_bytes} bytes.",
                code="file_too_large",
            )
        target = self.resolve_path(relative_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        return StoredFile(
            relative_path=relative_path.lstrip("/"),
            size_bytes=len(content),
            content_type=content_type,
        )

    async def delete(self, relative_path: str) -> bool:
        target = self.resolve_path(relative_path)
        if target.exists() and target.is_file():
            target.unlink()
            return True
        return False
