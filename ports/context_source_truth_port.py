# SPDX-License-Identifier: MPL-2.0
"""Read-only Task7-style source-truth seam for Task013.

This is a narrow pre-reconciliation consumer contract.  It does not implement,
import, or replace PersonalDataVault.  Tests provide deterministic descriptors;
Task016 may later supply an owner-reviewed live adapter.
"""
from __future__ import annotations

from typing import Protocol, runtime_checkable

from schemas.context_lineage_schema import ContextSourceDescriptorV1


CONTEXT_SOURCE_TRUTH_PORT_VERSION = "context-source-truth-port/v1"
TEST_ONLY = True
NOT_PRODUCT_AUTHORITY = True
NO_LIVE_TASK7_BINDING = True


class ContextSourceTruthError(RuntimeError):
    """Base error for unavailable or untrusted source truth."""


@runtime_checkable
class ContextSourceTruthPortV1(Protocol):
    """Resolve authoritative descriptors; references supplied by callers are not proof."""

    TEST_ONLY: bool
    NOT_PRODUCT_AUTHORITY: bool
    NO_LIVE_TASK7_BINDING: bool

    def read_source(
        self,
        owner_profile: str,
        project_scope: str,
        source_id: str,
    ) -> ContextSourceDescriptorV1 | None:
        ...


__all__ = [
    "CONTEXT_SOURCE_TRUTH_PORT_VERSION",
    "ContextSourceTruthError",
    "ContextSourceTruthPortV1",
    "NO_LIVE_TASK7_BINDING",
    "NOT_PRODUCT_AUTHORITY",
    "TEST_ONLY",
]
