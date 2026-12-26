# SPDX-License-Identifier: MPL-2.0
"""CAS/atomic persistence seam for Task013-owned context metadata.

TEST_ONLY. NOT_PRODUCT_AUTHORITY. NO_LIVE_TASK7_BINDING.  The payload contains
Task013 metadata and references, never authoritative PersonalDataVault bytes.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
from typing import Protocol, runtime_checkable


CONTEXT_STORAGE_PORT_VERSION = "context-storage-port/v1"
TEST_ONLY = True
NOT_PRODUCT_AUTHORITY = True
NO_LIVE_TASK7_BINDING = True


class ContextStorageError(RuntimeError):
    """Base context storage failure."""


class ContextStorageConflictError(ContextStorageError):
    """Raised when compare-and-swap generation truth is stale."""


class ContextStorageCorruptionError(ContextStorageError):
    """Raised for partial promotion or payload integrity failure."""


@dataclass(frozen=True, slots=True)
class StoredContextScopeV1:
    owner_profile: str
    project_scope: str
    storage_generation: int
    payload_utf8: bytes
    payload_sha256: str
    port_version: str = CONTEXT_STORAGE_PORT_VERSION

    def __post_init__(self) -> None:
        for name in ("owner_profile", "project_scope"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value or "\x00" in value:
                raise ValueError(f"{name}_invalid")
        if isinstance(self.storage_generation, bool) or not isinstance(self.storage_generation, int) or self.storage_generation < 1:
            raise ValueError("storage_generation_invalid")
        if not isinstance(self.payload_utf8, bytes) or not self.payload_utf8:
            raise ValueError("payload_utf8_invalid")
        if self.payload_sha256 != hashlib.sha256(self.payload_utf8).hexdigest():
            raise ContextStorageCorruptionError("context_payload_hash_mismatch")
        if self.port_version != CONTEXT_STORAGE_PORT_VERSION:
            raise ValueError("context_storage_port_version_invalid")


@dataclass(frozen=True, slots=True)
class ContextStorageWriteReceiptV1:
    owner_profile: str
    project_scope: str
    storage_generation: int
    payload_sha256: str
    atomically_promoted: bool
    port_version: str = CONTEXT_STORAGE_PORT_VERSION

    def __post_init__(self) -> None:
        if not self.atomically_promoted:
            raise ContextStorageCorruptionError("context_snapshot_not_atomically_promoted")
        if self.port_version != CONTEXT_STORAGE_PORT_VERSION:
            raise ValueError("context_storage_receipt_version_invalid")


@runtime_checkable
class ContextStoragePortV1(Protocol):
    """Persist one profile/project metadata snapshot using strict CAS."""

    TEST_ONLY: bool
    NOT_PRODUCT_AUTHORITY: bool
    NO_LIVE_TASK7_BINDING: bool

    def read_latest(self, owner_profile: str, project_scope: str) -> StoredContextScopeV1 | None:
        ...

    def write_snapshot(
        self,
        record: StoredContextScopeV1,
        *,
        expected_storage_generation: int,
        fail_at: str | None = None,
    ) -> ContextStorageWriteReceiptV1:
        ...


__all__ = [
    "CONTEXT_STORAGE_PORT_VERSION",
    "ContextStorageConflictError",
    "ContextStorageCorruptionError",
    "ContextStorageError",
    "ContextStoragePortV1",
    "ContextStorageWriteReceiptV1",
    "NO_LIVE_TASK7_BINDING",
    "NOT_PRODUCT_AUTHORITY",
    "StoredContextScopeV1",
    "TEST_ONLY",
]
