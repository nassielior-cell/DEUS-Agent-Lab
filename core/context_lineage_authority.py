# SPDX-License-Identifier: MPL-2.0
"""Deterministic context integrity, lineage, reconstruction, and trajectory owner.

ContextLineageAuthorityV1 owns Task013 metadata truth only.  It consumes source
truth through a read-only Task7-style port and persists only references and
bounded metadata through a pre-reconciliation CAS fixture.  It does not call a
model, summarize, retrieve, rank, learn, mutate another owner, or mint product
authority.
"""
from __future__ import annotations

from dataclasses import replace
from enum import Enum
import hashlib
from threading import RLock
import time
from typing import Callable, Iterable

from ports.context_source_truth_port import ContextSourceTruthPortV1
from ports.context_storage_port import (
    ContextStorageConflictError,
    ContextStorageCorruptionError,
    ContextStoragePortV1,
    StoredContextScopeV1,
)
from schemas.context_lineage_schema import (
    AnchorClass,
    ContextAnchorReplacementV1,
    ContextAnchorSetV1,
    ContextContinuationManifestV1,
    ContextItemState,
    ContextLimitsV1,
    ContextLineageItemV1,
    ContextLossAuthorityBasis,
    ContextLossClass,
    ContextLossRecordV1,
    ContextManifestItemRefV1,
    ContextParentRefV1,
    ContextRecordClass,
    ContextReconstructionManifestV1,
    ContextReconstructionReceiptV1,
    ContextReconstructionRequestV1,
    ContextScopeSnapshotV1,
    ContextSourceDescriptorV1,
    ContextSourceTombstoneV1,
    ContextTier,
    ContextTrajectoryEpisodeV1,
    ContextTrajectoryEventV1,
    LOSSLESS_CLASSES,
    ReconstructionCompleteness,
    SourceRetentionState,
    TIER_ORDER,
    canonical_context_json,
    context_digest,
    context_metadata_bytes,
    context_snapshot_from_json,
    context_snapshot_to_json,
    seal_context_item,
    seal_anchor_replacement,
    seal_continuation_manifest,
    seal_loss_record,
    seal_reconstruction_manifest,
    seal_reconstruction_receipt,
    seal_source_tombstone,
)


class ContextLineageErrorCode(str, Enum):
    INVALID_SCOPE = "INVALID_SCOPE"
    SOURCE_UNAVAILABLE = "SOURCE_UNAVAILABLE"
    SOURCE_TRUTH_MISMATCH = "SOURCE_TRUTH_MISMATCH"
    SOURCE_NOT_CURRENT = "SOURCE_NOT_CURRENT"
    NO_RESURRECTION = "NO_RESURRECTION"
    INTEGRITY_MISMATCH = "INTEGRITY_MISMATCH"
    DUPLICATE_ITEM_CONFLICT = "DUPLICATE_ITEM_CONFLICT"
    UNKNOWN_ITEM = "UNKNOWN_ITEM"
    UNKNOWN_PARENT = "UNKNOWN_PARENT"
    SELF_PARENT = "SELF_PARENT"
    LINEAGE_CYCLE = "LINEAGE_CYCLE"
    PARENT_BINDING_MISMATCH = "PARENT_BINDING_MISMATCH"
    STALE_ITEM_GENERATION = "STALE_ITEM_GENERATION"
    STALE_ANCHOR_SET_GENERATION = "STALE_ANCHOR_SET_GENERATION"
    STALE_RECONSTRUCTION_GENERATION = "STALE_RECONSTRUCTION_GENERATION"
    STALE_TRAJECTORY_GENERATION = "STALE_TRAJECTORY_GENERATION"
    CROSS_PROFILE = "CROSS_PROFILE"
    CROSS_PROJECT = "CROSS_PROJECT"
    CAPACITY_EXHAUSTED = "CAPACITY_EXHAUSTED"
    PINNED_ANCHOR_PROTECTED = "PINNED_ANCHOR_PROTECTED"
    ANCHOR_BINDING_MISMATCH = "ANCHOR_BINDING_MISMATCH"
    SILENT_LOSS_FORBIDDEN = "SILENT_LOSS_FORBIDDEN"
    UNTRUSTED_LOSS_AUTHORITY = "UNTRUSTED_LOSS_AUTHORITY"
    INVALID_ANCHOR_REPLACEMENT = "INVALID_ANCHOR_REPLACEMENT"
    STALE_RECONSTRUCTION_BASIS = "STALE_RECONSTRUCTION_BASIS"
    RECONSTRUCTION_BLOCKED = "RECONSTRUCTION_BLOCKED"
    TRAJECTORY_REJECTED = "TRAJECTORY_REJECTED"
    STORAGE_CORRUPTION = "STORAGE_CORRUPTION"


class ContextLineageError(RuntimeError):
    def __init__(self, code: ContextLineageErrorCode, detail: str) -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"{code.value}:{detail}")


class InjectedContextCrash(ContextLineageError):
    def __init__(self, boundary: str) -> None:
        self.boundary = boundary
        super().__init__(ContextLineageErrorCode.STORAGE_CORRUPTION, f"injected_crash:{boundary}")


def _stable_id(prefix: str, *parts: object) -> str:
    payload = "\x1f".join(str(part) for part in parts).encode("utf-8")
    return f"{prefix}.{hashlib.sha256(payload).hexdigest()[:48]}"


class ContextLineageAuthorityV1:
    """Exclusive deterministic owner of Task013 context metadata truth."""

    AUTHORITY_ID = "ContextLineageAuthorityV1"
    STORAGE_BOUNDARY = "TEST_ONLY_NOT_PRODUCT_AUTHORITY_NO_LIVE_TASK7_BINDING"
    SOURCE_TRUTH_BOUNDARY = "READ_ONLY_TEST_ONLY_NOT_PRODUCT_AUTHORITY_NO_LIVE_TASK7_BINDING"
    MODEL_OR_SEMANTIC_ACTIVITY = "NONE"
    MINTED_AUTHORITY = "NONE"

    def __init__(
        self,
        storage: ContextStoragePortV1,
        source_truth: ContextSourceTruthPortV1,
        *,
        limits: ContextLimitsV1 | None = None,
        clock_ms: Callable[[], int] | None = None,
    ) -> None:
        if not isinstance(storage, ContextStoragePortV1):
            raise TypeError("storage must implement ContextStoragePortV1")
        if not isinstance(source_truth, ContextSourceTruthPortV1):
            raise TypeError("source_truth must implement ContextSourceTruthPortV1")
        self._live_vault = False  # The lab supports marked test ports only.
        required_markers = ("TEST_ONLY", "NOT_PRODUCT_AUTHORITY", "NO_LIVE_TASK7_BINDING")
        if not self._live_vault and not all(getattr(storage, marker, False) for marker in required_markers):
            raise TypeError("storage_boundary_markers_invalid")
        if not self._live_vault and not all(getattr(source_truth, marker, False) for marker in required_markers):
            raise TypeError("source_truth_boundary_markers_invalid")
        if self._live_vault:
            self.STORAGE_BOUNDARY = "CANONICAL_VAULT_CONSENT_SCOPED_CAS"
            self.SOURCE_TRUTH_BOUNDARY = "READ_ONLY_CANONICAL_VAULT_SOURCE_OBSERVATION"
        self._storage = storage
        self._source_truth = source_truth
        self._limits = limits or ContextLimitsV1()
        self._clock_ms = clock_ms or ((lambda: time.time_ns() // 1_000_000) if self._live_vault else (lambda: 0))
        self._scopes: dict[tuple[str, str], ContextScopeSnapshotV1] = {}
        self._lock = RLock()

    @staticmethod
    def _crash(fail_at: str | None, boundary: str) -> None:
        if fail_at == boundary:
            raise InjectedContextCrash(boundary)

    def _now(self) -> int:
        value = self._clock_ms()
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ContextLineageError(ContextLineageErrorCode.INTEGRITY_MISMATCH, "clock_ms_invalid")
        return value

    @staticmethod
    def _scope_matches(owner_profile: str, project_scope: str, value: object) -> None:
        if getattr(value, "owner_profile", None) != owner_profile:
            raise ContextLineageError(ContextLineageErrorCode.CROSS_PROFILE, "owner_profile")
        if getattr(value, "project_scope", None) != project_scope:
            raise ContextLineageError(ContextLineageErrorCode.CROSS_PROJECT, "project_scope")

    @staticmethod
    def _empty(owner_profile: str, project_scope: str) -> ContextScopeSnapshotV1:
        return ContextScopeSnapshotV1(owner_profile, project_scope, 0, (), (), (), (), (), (), (), ())

    def _load(self, owner_profile: str, project_scope: str, *, force: bool = False) -> ContextScopeSnapshotV1:
        key = (owner_profile, project_scope)
        if not self._live_vault and not force and key in self._scopes:
            return self._scopes[key]
        stored = self._storage.read_latest(owner_profile, project_scope)
        if stored is None:
            snapshot = self._empty(owner_profile, project_scope)
        else:
            actual = hashlib.sha256(stored.payload_utf8).hexdigest()
            if actual != stored.payload_sha256:
                raise ContextLineageError(ContextLineageErrorCode.STORAGE_CORRUPTION, "payload_digest_mismatch")
            try:
                snapshot = context_snapshot_from_json(stored.payload_utf8.decode("utf-8"))
            except (UnicodeDecodeError, ValueError, KeyError, TypeError) as exc:
                raise ContextLineageError(ContextLineageErrorCode.STORAGE_CORRUPTION, type(exc).__name__) from exc
            self._scope_matches(owner_profile, project_scope, snapshot)
            if snapshot.storage_generation != stored.storage_generation:
                raise ContextLineageError(ContextLineageErrorCode.STORAGE_CORRUPTION, "storage_generation_mismatch")
            self._validate_integrity(snapshot)
        self._assert_bounds(snapshot)
        self._scopes[key] = snapshot
        return snapshot

    @staticmethod
    def _latest_by_id(values: Iterable[object], field: str, generation: str) -> dict[str, object]:
        result: dict[str, object] = {}
        for value in values:
            identity = str(getattr(value, field))
            if identity not in result or getattr(value, generation) > getattr(result[identity], generation):
                result[identity] = value
        return result

    @classmethod
    def _items(cls, snapshot: ContextScopeSnapshotV1) -> dict[str, ContextLineageItemV1]:
        return cls._latest_by_id(snapshot.lineage_items, "context_item_id", "item_generation")  # type: ignore[return-value]

    @classmethod
    def _anchor_sets(cls, snapshot: ContextScopeSnapshotV1) -> dict[str, ContextAnchorSetV1]:
        return cls._latest_by_id(snapshot.anchor_sets, "anchor_set_id", "anchor_set_generation")  # type: ignore[return-value]

    def _validate_integrity(self, snapshot: ContextScopeSnapshotV1) -> None:
        groups = (
            snapshot.lineage_items,
            snapshot.anchor_sets,
            snapshot.anchor_replacements,
            snapshot.loss_records,
            snapshot.source_tombstones,
            snapshot.reconstruction_manifests,
            snapshot.reconstruction_receipts,
            snapshot.continuation_manifests,
        )
        for group in groups:
            for item in group:
                valid = getattr(item, "integrity_valid", lambda: False)()
                if not valid:
                    raise ContextLineageError(ContextLineageErrorCode.INTEGRITY_MISMATCH, type(item).__name__)
        latest = self._items(snapshot)
        for item in latest.values():
            self._scope_matches(snapshot.owner_profile, snapshot.project_scope, item)
            if item.record_class in (ContextRecordClass.LOSSLESS_DERIVED, ContextRecordClass.LOSSY_DERIVED):
                for parent in item.parent_refs:
                    candidates = [row for row in snapshot.lineage_items if row.context_item_id == parent.context_item_id and row.item_generation == parent.item_generation]
                    if not candidates or candidates[-1].integrity_digest != parent.item_integrity_digest:
                        raise ContextLineageError(ContextLineageErrorCode.PARENT_BINDING_MISMATCH, item.context_item_id)

    def _assert_bounds(self, snapshot: ContextScopeSnapshotV1) -> None:
        unique_items = self._items(snapshot)
        if len(unique_items) > self._limits.max_context_items or len(snapshot.lineage_items) > self._limits.max_lineage_records:
            raise ContextLineageError(ContextLineageErrorCode.CAPACITY_EXHAUSTED, "lineage_records")
        if len(snapshot.loss_records) > self._limits.max_loss_records:
            raise ContextLineageError(ContextLineageErrorCode.CAPACITY_EXHAUSTED, "loss_records")
        if len(snapshot.source_tombstones) > self._limits.max_tombstones:
            raise ContextLineageError(ContextLineageErrorCode.CAPACITY_EXHAUSTED, "source_tombstones")
        if len(self._anchor_sets(snapshot)) > self._limits.max_context_items:
            raise ContextLineageError(ContextLineageErrorCode.CAPACITY_EXHAUSTED, "anchor_sets")
        if len(snapshot.anchor_replacements) > self._limits.max_context_items:
            raise ContextLineageError(ContextLineageErrorCode.CAPACITY_EXHAUSTED, "anchor_replacements")
        if len(snapshot.trajectory_episodes) > self._limits.max_trajectory_episodes:
            raise ContextLineageError(ContextLineageErrorCode.CAPACITY_EXHAUSTED, "trajectory_episodes")
        if any(len(row.events) > self._limits.max_trajectory_events_per_episode for row in snapshot.trajectory_episodes):
            raise ContextLineageError(ContextLineageErrorCode.CAPACITY_EXHAUSTED, "trajectory_events")
        if len(snapshot.reconstruction_receipts) > self._limits.max_reconstruction_receipts:
            raise ContextLineageError(ContextLineageErrorCode.CAPACITY_EXHAUSTED, "reconstruction_receipts")
        if context_metadata_bytes(snapshot) > self._limits.max_metadata_bytes:
            raise ContextLineageError(ContextLineageErrorCode.CAPACITY_EXHAUSTED, "metadata_bytes")

    def _commit(
        self,
        snapshot: ContextScopeSnapshotV1,
        *,
        fail_at: str | None = None,
        after_boundary: str = "AFTER_CONTEXT_SNAPSHOT_PERSISTENCE_BEFORE_ACKNOWLEDGMENT",
    ) -> ContextScopeSnapshotV1:
        self._crash(fail_at, "BEFORE_CONTEXT_SNAPSHOT_PERSISTENCE")
        self._assert_bounds(snapshot)
        promoted = replace(snapshot, storage_generation=snapshot.storage_generation + 1)
        payload = context_snapshot_to_json(promoted).encode("utf-8")
        if len(payload) > self._limits.max_metadata_bytes:
            raise ContextLineageError(ContextLineageErrorCode.CAPACITY_EXHAUSTED, "metadata_bytes")
        stored = StoredContextScopeV1(
            owner_profile=promoted.owner_profile,
            project_scope=promoted.project_scope,
            storage_generation=promoted.storage_generation,
            payload_utf8=payload,
            payload_sha256=hashlib.sha256(payload).hexdigest(),
        )
        try:
            receipt = self._storage.write_snapshot(
                stored,
                expected_storage_generation=snapshot.storage_generation,
                fail_at=fail_at,
            )
        except ContextStorageConflictError:
            self._scopes.pop((snapshot.owner_profile, snapshot.project_scope), None)
            raise
        except ContextStorageCorruptionError as exc:
            raise ContextLineageError(ContextLineageErrorCode.STORAGE_CORRUPTION, str(exc)) from exc
        if not receipt.atomically_promoted or receipt.payload_sha256 != stored.payload_sha256:
            raise ContextLineageError(ContextLineageErrorCode.STORAGE_CORRUPTION, "invalid_storage_receipt")
        self._scopes[(promoted.owner_profile, promoted.project_scope)] = promoted
        self._crash(fail_at, after_boundary)
        return promoted

    @staticmethod
    def _sealed(value: object, detail: str) -> None:
        if not getattr(value, "integrity_valid", lambda: False)():
            raise ContextLineageError(ContextLineageErrorCode.INTEGRITY_MISMATCH, detail)

    @staticmethod
    def _tombstone(snapshot: ContextScopeSnapshotV1, source_id: str) -> ContextSourceTombstoneV1 | None:
        rows = [row for row in snapshot.source_tombstones if row.source_id == source_id]
        return max(rows, key=lambda row: row.deletion_generation) if rows else None

    def _resolve_source(
        self,
        owner_profile: str,
        project_scope: str,
        source_id: str,
        *,
        now_ms: int,
        require_current: bool = True,
    ) -> ContextSourceDescriptorV1:
        if self._live_vault:
            source_id = self._source_truth.context_source_id(source_id)
        descriptor = self._source_truth.read_source(owner_profile, project_scope, source_id)
        if descriptor is None:
            raise ContextLineageError(ContextLineageErrorCode.SOURCE_UNAVAILABLE, source_id)
        self._scope_matches(owner_profile, project_scope, descriptor)
        if descriptor.source_id != source_id:
            raise ContextLineageError(ContextLineageErrorCode.SOURCE_TRUTH_MISMATCH, "source_id")
        if require_current and not descriptor.is_current_at(now_ms):
            raise ContextLineageError(ContextLineageErrorCode.SOURCE_NOT_CURRENT, descriptor.retention_state.value)
        return descriptor

    @staticmethod
    def _source_item_matches(item: ContextLineageItemV1, descriptor: ContextSourceDescriptorV1) -> bool:
        return (
            item.source_id == descriptor.source_id
            and item.source_reference == descriptor.source_reference
            and item.source_generation == descriptor.source_generation
            and item.source_hash == descriptor.content_hash
            and item.source_class == descriptor.source_class
            and item.owner_profile == descriptor.owner_profile
            and item.project_scope == descriptor.project_scope
            and item.retention_reference == descriptor.retention_reference
            and item.redaction_class == descriptor.redaction_class
            and item.valid_at_ms >= descriptor.valid_from_ms
            and (descriptor.valid_until_ms is None or item.valid_at_ms <= descriptor.valid_until_ms)
        )

    def register_source_reference(
        self,
        item: ContextLineageItemV1,
        *,
        fail_at: str | None = None,
    ) -> ContextLineageItemV1:
        """Register a reference only after independent source-truth resolution."""
        with self._lock:
            self._sealed(item, item.context_item_id)
            if item.record_class is not ContextRecordClass.AUTHORITATIVE_SOURCE_REFERENCE or item.state is not ContextItemState.CURRENT:
                raise ContextLineageError(ContextLineageErrorCode.SOURCE_TRUTH_MISMATCH, "record_class_or_state")
            snapshot = self._load(item.owner_profile, item.project_scope)
            if self._tombstone(snapshot, item.source_id) is not None:
                raise ContextLineageError(ContextLineageErrorCode.NO_RESURRECTION, item.source_id)
            current = self._items(snapshot).get(item.context_item_id)
            if current is not None:
                if current.integrity_digest == item.integrity_digest:
                    descriptor = self._resolve_source(item.owner_profile, item.project_scope, item.source_id, now_ms=self._now())
                    if not self._source_item_matches(item, descriptor):
                        raise ContextLineageError(ContextLineageErrorCode.SOURCE_TRUTH_MISMATCH, item.source_id)
                    return current
                raise ContextLineageError(ContextLineageErrorCode.DUPLICATE_ITEM_CONFLICT, item.context_item_id)
            self._crash(fail_at, "BEFORE_SOURCE_DESCRIPTOR_CONSUMPTION")
            descriptor = self._resolve_source(item.owner_profile, item.project_scope, item.source_id, now_ms=self._now())
            if not self._source_item_matches(item, descriptor):
                raise ContextLineageError(ContextLineageErrorCode.SOURCE_TRUTH_MISMATCH, item.source_id)
            self._crash(fail_at, "BEFORE_LINEAGE_ITEM_PERSISTENCE")
            candidate = replace(snapshot, lineage_items=snapshot.lineage_items + (item,))
            self._commit(candidate, fail_at=fail_at, after_boundary="AFTER_LINEAGE_PERSISTENCE_BEFORE_ACKNOWLEDGMENT")
            return item

    def register_source_references(
        self,
        items: tuple[ContextLineageItemV1, ...],
        *,
        fail_at: str | None = None,
    ) -> tuple[ContextLineageItemV1, ...]:
        """Atomically register a bounded batch after resolving every source independently."""
        if not items:
            return ()
        with self._lock:
            owner_profile = items[0].owner_profile
            project_scope = items[0].project_scope
            snapshot = self._load(owner_profile, project_scope)
            current = self._items(snapshot)
            seen: set[str] = set()
            for item in items:
                self._scope_matches(owner_profile, project_scope, item)
                self._sealed(item, item.context_item_id)
                if item.context_item_id in seen:
                    raise ContextLineageError(ContextLineageErrorCode.DUPLICATE_ITEM_CONFLICT, item.context_item_id)
                seen.add(item.context_item_id)
                if item.context_item_id in current:
                    raise ContextLineageError(ContextLineageErrorCode.DUPLICATE_ITEM_CONFLICT, item.context_item_id)
                if item.record_class is not ContextRecordClass.AUTHORITATIVE_SOURCE_REFERENCE or item.state is not ContextItemState.CURRENT:
                    raise ContextLineageError(ContextLineageErrorCode.SOURCE_TRUTH_MISMATCH, "record_class_or_state")
                if self._tombstone(snapshot, item.source_id) is not None:
                    raise ContextLineageError(ContextLineageErrorCode.NO_RESURRECTION, item.source_id)
                self._crash(fail_at, "BEFORE_SOURCE_DESCRIPTOR_CONSUMPTION")
                descriptor = self._resolve_source(owner_profile, project_scope, item.source_id, now_ms=self._now())
                if not self._source_item_matches(item, descriptor):
                    raise ContextLineageError(ContextLineageErrorCode.SOURCE_TRUTH_MISMATCH, item.source_id)
            self._crash(fail_at, "BEFORE_LINEAGE_ITEM_PERSISTENCE")
            candidate = replace(snapshot, lineage_items=snapshot.lineage_items + items)
            self._commit(candidate, fail_at=fail_at, after_boundary="AFTER_LINEAGE_PERSISTENCE_BEFORE_ACKNOWLEDGMENT")
            return items

    @staticmethod
    def parent_ref(item: ContextLineageItemV1) -> ContextParentRefV1:
        return ContextParentRefV1(
            context_item_id=item.context_item_id,
            item_generation=item.item_generation,
            item_integrity_digest=item.integrity_digest,
            source_generation=item.source_generation,
            source_hash=item.source_hash,
        )

    def _validate_parent(
        self,
        snapshot: ContextScopeSnapshotV1,
        child: ContextLineageItemV1,
        parent_ref: ContextParentRefV1,
    ) -> ContextLineageItemV1:
        if parent_ref.context_item_id == child.context_item_id:
            raise ContextLineageError(ContextLineageErrorCode.SELF_PARENT, child.context_item_id)
        parent = self._items(snapshot).get(parent_ref.context_item_id)
        if parent is None:
            raise ContextLineageError(ContextLineageErrorCode.UNKNOWN_PARENT, parent_ref.context_item_id)
        self._scope_matches(child.owner_profile, child.project_scope, parent)
        if (
            parent.item_generation != parent_ref.item_generation
            or parent.integrity_digest != parent_ref.item_integrity_digest
            or parent.source_generation != parent_ref.source_generation
            or parent.source_hash != parent_ref.source_hash
        ):
            raise ContextLineageError(ContextLineageErrorCode.PARENT_BINDING_MISMATCH, parent.context_item_id)
        if parent.state is not ContextItemState.CURRENT:
            raise ContextLineageError(ContextLineageErrorCode.STALE_ITEM_GENERATION, parent.context_item_id)
        return parent

    def _has_ancestor(self, items: dict[str, ContextLineageItemV1], start: str, sought: str, seen: set[str] | None = None) -> bool:
        if start == sought:
            return True
        seen = seen or set()
        if start in seen:
            raise ContextLineageError(ContextLineageErrorCode.LINEAGE_CYCLE, start)
        seen.add(start)
        item = items.get(start)
        if item is None:
            return False
        return any(self._has_ancestor(items, parent.context_item_id, sought, seen.copy()) for parent in item.parent_refs)

    def _authoritative_ancestors(
        self,
        snapshot: ContextScopeSnapshotV1,
        item: ContextLineageItemV1,
    ) -> tuple[ContextLineageItemV1, ...]:
        items = self._items(snapshot)
        found: dict[str, ContextLineageItemV1] = {}
        stack = [item]
        seen: set[str] = set()
        while stack:
            current = stack.pop()
            if current.context_item_id in seen:
                continue
            seen.add(current.context_item_id)
            if current.record_class is ContextRecordClass.AUTHORITATIVE_SOURCE_REFERENCE:
                found[current.context_item_id] = current
            else:
                for parent_ref in current.parent_refs:
                    parent = items.get(parent_ref.context_item_id)
                    if parent is None:
                        raise ContextLineageError(ContextLineageErrorCode.UNKNOWN_PARENT, parent_ref.context_item_id)
                    stack.append(parent)
        return tuple(found[key] for key in sorted(found))

    def _validate_current_source_ancestry(self, snapshot: ContextScopeSnapshotV1, item: ContextLineageItemV1) -> None:
        # Historical ancestor enumeration is also used for loss/basis records.
        # Current consumption additionally validates EVERY edge and intermediate
        # generation/state/expiry. It cannot wait for housekeeping to run.
        pending, seen, now = [item], set(), self._now()
        while pending:
            current = pending.pop()
            if current.context_item_id in seen:
                continue
            seen.add(current.context_item_id)
            self._sealed(current, current.context_item_id)
            if current.state is not ContextItemState.CURRENT:
                raise ContextLineageError(ContextLineageErrorCode.STALE_ITEM_GENERATION, current.context_item_id)
            if current.valid_at_ms > now or (current.expires_at_ms is not None and current.expires_at_ms < now):
                raise ContextLineageError(ContextLineageErrorCode.SOURCE_NOT_CURRENT, "derived_ancestry_time")
            for parent_ref in current.parent_refs:
                pending.append(self._validate_parent(snapshot, current, parent_ref))
        for source_item in self._authoritative_ancestors(snapshot, item):
            if self._tombstone(snapshot, source_item.source_id) is not None:
                raise ContextLineageError(ContextLineageErrorCode.NO_RESURRECTION, source_item.source_id)
            descriptor = self._resolve_source(
                source_item.owner_profile,
                source_item.project_scope,
                source_item.source_id,
                now_ms=self._now(),
            )
            if not self._source_item_matches(source_item, descriptor):
                raise ContextLineageError(ContextLineageErrorCode.SOURCE_TRUTH_MISMATCH, source_item.source_id)

    def create_derived_item(
        self,
        item: ContextLineageItemV1,
        *,
        fail_at: str | None = None,
    ) -> ContextLineageItemV1:
        """Create a lossless or declared-lossy descriptor without generating content."""
        with self._lock:
            self._sealed(item, item.context_item_id)
            if item.record_class not in (ContextRecordClass.LOSSLESS_DERIVED, ContextRecordClass.LOSSY_DERIVED):
                raise ContextLineageError(ContextLineageErrorCode.INTEGRITY_MISMATCH, "derived_record_class")
            snapshot = self._load(item.owner_profile, item.project_scope)
            items = self._items(snapshot)
            current = items.get(item.context_item_id)
            if current is not None:
                if current.integrity_digest == item.integrity_digest:
                    return current
                raise ContextLineageError(ContextLineageErrorCode.DUPLICATE_ITEM_CONFLICT, item.context_item_id)
            if len(item.parent_refs) > self._limits.max_parents_per_item:
                raise ContextLineageError(ContextLineageErrorCode.CAPACITY_EXHAUSTED, "parent_count")
            parents = tuple(self._validate_parent(snapshot, item, parent) for parent in item.parent_refs)
            if any(self._has_ancestor(items, parent.context_item_id, item.context_item_id) for parent in parents):
                raise ContextLineageError(ContextLineageErrorCode.LINEAGE_CYCLE, item.context_item_id)
            expected_depth = max(parent.lineage_depth for parent in parents) + 1
            if item.lineage_depth != expected_depth or expected_depth > self._limits.max_lineage_depth:
                raise ContextLineageError(ContextLineageErrorCode.CAPACITY_EXHAUSTED, "lineage_depth")
            for parent in parents:
                self._validate_current_source_ancestry(snapshot, parent)
            self._crash(fail_at, "BEFORE_DERIVED_CHILD_PERSISTENCE")
            candidate = replace(snapshot, lineage_items=snapshot.lineage_items + (item,))
            self._commit(candidate, fail_at=fail_at, after_boundary="AFTER_DERIVED_CHILD_PERSISTENCE_BEFORE_ACKNOWLEDGMENT")
            return item

    def create_derived_items(
        self,
        derived_items: tuple[ContextLineageItemV1, ...],
        *,
        fail_at: str | None = None,
    ) -> tuple[ContextLineageItemV1, ...]:
        """Atomically register independent derived descriptors against one current basis."""
        if not derived_items:
            return ()
        with self._lock:
            owner_profile = derived_items[0].owner_profile
            project_scope = derived_items[0].project_scope
            snapshot = self._load(owner_profile, project_scope)
            existing = self._items(snapshot)
            seen: set[str] = set()
            for item in derived_items:
                self._scope_matches(owner_profile, project_scope, item)
                self._sealed(item, item.context_item_id)
                if item.record_class not in (ContextRecordClass.LOSSLESS_DERIVED, ContextRecordClass.LOSSY_DERIVED):
                    raise ContextLineageError(ContextLineageErrorCode.INTEGRITY_MISMATCH, "derived_record_class")
                if item.context_item_id in existing or item.context_item_id in seen:
                    raise ContextLineageError(ContextLineageErrorCode.DUPLICATE_ITEM_CONFLICT, item.context_item_id)
                seen.add(item.context_item_id)
                if len(item.parent_refs) > self._limits.max_parents_per_item:
                    raise ContextLineageError(ContextLineageErrorCode.CAPACITY_EXHAUSTED, "parent_count")
                parents = tuple(self._validate_parent(snapshot, item, parent) for parent in item.parent_refs)
                expected_depth = max(parent.lineage_depth for parent in parents) + 1
                if item.lineage_depth != expected_depth or expected_depth > self._limits.max_lineage_depth:
                    raise ContextLineageError(ContextLineageErrorCode.CAPACITY_EXHAUSTED, "lineage_depth")
                for parent in parents:
                    self._validate_current_source_ancestry(snapshot, parent)
            self._crash(fail_at, "BEFORE_DERIVED_CHILD_PERSISTENCE")
            candidate = replace(snapshot, lineage_items=snapshot.lineage_items + derived_items)
            self._commit(candidate, fail_at=fail_at, after_boundary="AFTER_DERIVED_CHILD_PERSISTENCE_BEFORE_ACKNOWLEDGMENT")
            return derived_items

    @staticmethod
    def _anchor_item_binding(anchor_set: ContextAnchorSetV1, anchor_class: AnchorClass, item: ContextLineageItemV1) -> bool:
        if anchor_class in (
            AnchorClass.CURRENT_GOAL_IDENTITY,
            AnchorClass.ACCEPTANCE_CRITERIA,
            AnchorClass.MATERIAL_NON_GOALS,
        ):
            return item.used_by_goal_id == anchor_set.goal_id
        if anchor_class is AnchorClass.CURRENT_WORK_GRAPH:
            return item.used_by_work_graph_id == anchor_set.work_graph_id
        if anchor_class is AnchorClass.CURRENT_NODE:
            return item.used_by_node_id == anchor_set.node_id
        if anchor_class is AnchorClass.CURRENT_STEP_ATTEMPT:
            return item.used_by_step_attempt_id == anchor_set.step_attempt_id
        if anchor_class is AnchorClass.CANCELLATION_GENERATION:
            return item.observed_cancellation_generation == anchor_set.cancellation_generation
        if anchor_class is AnchorClass.INVALIDATION_EPOCH:
            return item.observed_invalidation_epoch == anchor_set.invalidation_epoch
        if anchor_class is AnchorClass.EXACT_RESUME_POINT:
            return item.reconstruction_pointer == anchor_set.exact_resume_reference
        return True

    def _validate_anchor_set_items(
        self,
        snapshot: ContextScopeSnapshotV1,
        anchor_set: ContextAnchorSetV1,
    ) -> dict[str, ContextLineageItemV1]:
        if len(anchor_set.anchors) > self._limits.max_anchors_per_set:
            raise ContextLineageError(ContextLineageErrorCode.CAPACITY_EXHAUSTED, "anchors_per_set")
        items = self._items(snapshot)
        bound: dict[str, ContextLineageItemV1] = {}
        for anchor in anchor_set.anchors:
            item = items.get(anchor.context_item_id)
            if item is None:
                raise ContextLineageError(ContextLineageErrorCode.UNKNOWN_ITEM, anchor.context_item_id)
            self._scope_matches(anchor_set.owner_profile, anchor_set.project_scope, item)
            if (
                item.item_generation != anchor.item_generation
                or item.integrity_digest != anchor.item_integrity_digest
                or item.source_hash != anchor.source_hash
                or item.pinned_anchor_class != anchor.anchor_class
                or item.logical_session_id != anchor_set.logical_conversation_session_id
                or item.session_generation != anchor_set.session_generation
                or not self._anchor_item_binding(anchor_set, anchor.anchor_class, item)
            ):
                raise ContextLineageError(ContextLineageErrorCode.ANCHOR_BINDING_MISMATCH, anchor.anchor_id)
            self._validate_current_source_ancestry(snapshot, item)
            bound[anchor.anchor_id] = item
        return bound

    def _authoritative_loss_authorizes_anchor_retirement(
        self,
        snapshot: ContextScopeSnapshotV1,
        old_anchor: object,
        record: ContextLossRecordV1,
    ) -> bool:
        if record.authority_basis is not ContextLossAuthorityBasis.AUTHORITATIVE_SOURCE_OBSERVATION:
            return False
        old_item_id = str(getattr(old_anchor, "context_item_id"))
        if old_item_id not in record.affected_item_ids:
            return False
        current = self._items(snapshot).get(old_item_id)
        if current is None or current.state is ContextItemState.CURRENT:
            return False
        return bool(record.source_id)

    def read_current_anchor_set(self, owner_profile: str, project_scope: str, anchor_set_id: str) -> ContextAnchorSetV1:
        """Read an issued anchor set after reobserving its canonical sources."""
        with self._lock:
            snapshot = self._load(owner_profile, project_scope)
            anchor_set = self._anchor_sets(snapshot).get(anchor_set_id)
            if anchor_set is None:
                raise ContextLineageError(ContextLineageErrorCode.RECONSTRUCTION_BLOCKED, "anchor_set_unavailable:" + anchor_set_id)
            self._sealed(anchor_set, anchor_set_id)
            self._validate_anchor_set_items(snapshot, anchor_set)
            return anchor_set

    def create_anchor_set(
        self,
        anchor_set: ContextAnchorSetV1,
        *,
        expected_anchor_set_generation: int,
        removed_anchor_loss_record_ids: tuple[str, ...] = (),
        fail_at: str | None = None,
    ) -> ContextAnchorSetV1:
        with self._lock:
            self._sealed(anchor_set, anchor_set.anchor_set_id)
            snapshot = self._load(anchor_set.owner_profile, anchor_set.project_scope)
            previous = self._anchor_sets(snapshot).get(anchor_set.anchor_set_id)
            actual = 0 if previous is None else previous.anchor_set_generation
            if actual != expected_anchor_set_generation or anchor_set.anchor_set_generation != actual + 1:
                raise ContextLineageError(ContextLineageErrorCode.STALE_ANCHOR_SET_GENERATION, anchor_set.anchor_set_id)
            self._validate_anchor_set_items(snapshot, anchor_set)
            if previous is not None:
                previous_ids = {anchor.anchor_id: anchor for anchor in previous.anchors}
                current_ids = {anchor.anchor_id: anchor for anchor in anchor_set.anchors}
                retired = {
                    anchor_id for anchor_id, old_anchor in previous_ids.items()
                    if anchor_id not in current_ids or current_ids[anchor_id] != old_anchor
                }
                losses = {record.loss_record_id: record for record in snapshot.loss_records}
                supplied = {value for value in removed_anchor_loss_record_ids}
                if retired and not supplied:
                    raise ContextLineageError(ContextLineageErrorCode.SILENT_LOSS_FORBIDDEN, "anchor_removed_without_loss")
                for anchor_id in retired:
                    matching = [
                        losses[value] for value in supplied
                        if value in losses and self._authoritative_loss_authorizes_anchor_retirement(
                            snapshot, previous_ids[anchor_id], losses[value]
                        )
                    ]
                    if not matching:
                        raise ContextLineageError(ContextLineageErrorCode.SILENT_LOSS_FORBIDDEN, anchor_id)
                    if any("GENERATION_OR_HASH_ADVANCED" in record.reason_reference for record in matching):
                        successor = current_ids.get(anchor_id)
                        if successor is None or successor.anchor_class is not previous_ids[anchor_id].anchor_class:
                            raise ContextLineageError(ContextLineageErrorCode.PINNED_ANCHOR_PROTECTED, anchor_id)
            self._crash(fail_at, "BEFORE_ANCHOR_SET_PERSISTENCE")
            candidate = replace(snapshot, anchor_sets=snapshot.anchor_sets + (anchor_set,))
            self._commit(candidate, fail_at=fail_at, after_boundary="AFTER_ANCHOR_SET_PERSISTENCE")
            return anchor_set

    def replace_pinned_anchor(
        self,
        replacement_record: ContextAnchorReplacementV1,
        successor_anchor_set: ContextAnchorSetV1,
        *,
        expected_anchor_set_generation: int,
        fail_at: str | None = None,
    ) -> tuple[ContextAnchorSetV1, ContextAnchorReplacementV1]:
        """Atomically bind a pinned anchor to an exact lossless lineage successor."""
        with self._lock:
            self._sealed(replacement_record, replacement_record.replacement_id)
            self._sealed(successor_anchor_set, successor_anchor_set.anchor_set_id)
            self._scope_matches(replacement_record.owner_profile, replacement_record.project_scope, successor_anchor_set)
            snapshot = self._load(replacement_record.owner_profile, replacement_record.project_scope)
            previous = self._anchor_sets(snapshot).get(replacement_record.anchor_set_id)
            if (
                previous is None
                or previous.anchor_set_generation != expected_anchor_set_generation
                or successor_anchor_set.anchor_set_id != previous.anchor_set_id
                or successor_anchor_set.anchor_set_generation != expected_anchor_set_generation + 1
            ):
                raise ContextLineageError(ContextLineageErrorCode.STALE_ANCHOR_SET_GENERATION, replacement_record.anchor_set_id)
            if (
                replacement_record.successor_anchor_set_generation != successor_anchor_set.anchor_set_generation
                or replacement_record.successor_anchor_set_integrity_digest != successor_anchor_set.integrity_digest
                or replacement_record.transition_generation != successor_anchor_set.anchor_set_generation
                or replacement_record.logical_session_id != previous.logical_conversation_session_id
                or replacement_record.session_generation != previous.session_generation
            ):
                raise ContextLineageError(ContextLineageErrorCode.INVALID_ANCHOR_REPLACEMENT, "transition_binding")
            old_by_id = {anchor.anchor_id: anchor for anchor in previous.anchors}
            new_by_id = {anchor.anchor_id: anchor for anchor in successor_anchor_set.anchors}
            old_anchor = old_by_id.get(replacement_record.old_anchor_id)
            new_anchor = new_by_id.get(replacement_record.new_anchor_id)
            if old_anchor is None or new_anchor is None:
                raise ContextLineageError(ContextLineageErrorCode.INVALID_ANCHOR_REPLACEMENT, "anchor_missing")
            if (
                old_anchor.context_item_id != replacement_record.old_context_item_id
                or old_anchor.item_generation != replacement_record.old_item_generation
                or old_anchor.item_integrity_digest != replacement_record.old_item_integrity_digest
                or old_anchor.anchor_class is not replacement_record.anchor_class
                or new_anchor.context_item_id != replacement_record.new_context_item_id
                or new_anchor.item_generation != replacement_record.new_item_generation
                or new_anchor.item_integrity_digest != replacement_record.new_item_integrity_digest
                or new_anchor.anchor_class is not replacement_record.anchor_class
            ):
                raise ContextLineageError(ContextLineageErrorCode.INVALID_ANCHOR_REPLACEMENT, "anchor_binding")
            expected_anchors = dict(old_by_id)
            expected_anchors.pop(replacement_record.old_anchor_id)
            expected_anchors[replacement_record.new_anchor_id] = new_anchor
            if expected_anchors != new_by_id:
                raise ContextLineageError(ContextLineageErrorCode.INVALID_ANCHOR_REPLACEMENT, "not_one_for_one")
            bound = self._validate_anchor_set_items(snapshot, successor_anchor_set)
            successor_item = bound[replacement_record.new_anchor_id]
            if (
                successor_item.record_class is not ContextRecordClass.LOSSLESS_DERIVED
                or successor_item.loss_class not in LOSSLESS_CLASSES
                or not any(
                    parent.context_item_id == old_anchor.context_item_id
                    and parent.item_generation == old_anchor.item_generation
                    and parent.item_integrity_digest == old_anchor.item_integrity_digest
                    for parent in successor_item.parent_refs
                )
            ):
                raise ContextLineageError(ContextLineageErrorCode.INVALID_ANCHOR_REPLACEMENT, "lossless_lineage")
            existing = next(
                (row for row in snapshot.anchor_replacements if row.replacement_id == replacement_record.replacement_id),
                None,
            )
            if existing is not None:
                if existing.integrity_digest == replacement_record.integrity_digest:
                    current = self._anchor_sets(snapshot).get(successor_anchor_set.anchor_set_id)
                    if current is not None and current.integrity_digest == successor_anchor_set.integrity_digest:
                        return current, existing
                raise ContextLineageError(ContextLineageErrorCode.INTEGRITY_MISMATCH, replacement_record.replacement_id)
            self._crash(fail_at, "DURING_ANCHOR_REPLACEMENT_CURRENTNESS_VALIDATION")
            self._crash(fail_at, "BETWEEN_REPLACEMENT_ITEM_AND_ANCHOR_SET_PERSISTENCE")
            candidate = replace(
                snapshot,
                anchor_sets=snapshot.anchor_sets + (successor_anchor_set,),
                anchor_replacements=snapshot.anchor_replacements + (replacement_record,),
            )
            self._commit(
                candidate,
                fail_at=fail_at,
                after_boundary="AFTER_ANCHOR_REPLACEMENT_PERSISTENCE_BEFORE_ACKNOWLEDGMENT",
            )
            return successor_anchor_set, replacement_record

    def create_anchor_sets(
        self,
        anchor_sets: tuple[ContextAnchorSetV1, ...],
        *,
        fail_at: str | None = None,
    ) -> tuple[ContextAnchorSetV1, ...]:
        """Atomically create a bounded batch of generation-one anchor sets."""
        if not anchor_sets:
            return ()
        with self._lock:
            owner_profile = anchor_sets[0].owner_profile
            project_scope = anchor_sets[0].project_scope
            snapshot = self._load(owner_profile, project_scope)
            existing = self._anchor_sets(snapshot)
            items = self._items(snapshot)
            seen: set[str] = set()
            for anchor_set in anchor_sets:
                self._scope_matches(owner_profile, project_scope, anchor_set)
                self._sealed(anchor_set, anchor_set.anchor_set_id)
                if anchor_set.anchor_set_id in existing or anchor_set.anchor_set_id in seen or anchor_set.anchor_set_generation != 1:
                    raise ContextLineageError(ContextLineageErrorCode.STALE_ANCHOR_SET_GENERATION, anchor_set.anchor_set_id)
                seen.add(anchor_set.anchor_set_id)
                if len(anchor_set.anchors) > self._limits.max_anchors_per_set:
                    raise ContextLineageError(ContextLineageErrorCode.CAPACITY_EXHAUSTED, "anchors_per_set")
                for anchor in anchor_set.anchors:
                    item = items.get(anchor.context_item_id)
                    if item is None:
                        raise ContextLineageError(ContextLineageErrorCode.UNKNOWN_ITEM, anchor.context_item_id)
                    if (
                        item.item_generation != anchor.item_generation
                        or item.integrity_digest != anchor.item_integrity_digest
                        or item.source_hash != anchor.source_hash
                        or item.pinned_anchor_class != anchor.anchor_class
                        or item.logical_session_id != anchor_set.logical_conversation_session_id
                        or item.session_generation != anchor_set.session_generation
                        or not self._anchor_item_binding(anchor_set, anchor.anchor_class, item)
                    ):
                        raise ContextLineageError(ContextLineageErrorCode.ANCHOR_BINDING_MISMATCH, anchor.anchor_id)
                    self._validate_current_source_ancestry(snapshot, item)
            self._crash(fail_at, "BEFORE_ANCHOR_SET_PERSISTENCE")
            candidate = replace(snapshot, anchor_sets=snapshot.anchor_sets + anchor_sets)
            self._commit(candidate, fail_at=fail_at, after_boundary="AFTER_ANCHOR_SET_PERSISTENCE")
            return anchor_sets

    def _pinned_item_ids(self, snapshot: ContextScopeSnapshotV1) -> set[str]:
        result: set[str] = set()
        for anchor_set in self._anchor_sets(snapshot).values():
            result.update(anchor.context_item_id for anchor in anchor_set.anchors)
        return result

    @staticmethod
    def _next_item_state(item: ContextLineageItemV1, loss: ContextLossRecordV1) -> ContextItemState:
        if loss.tombstone:
            return ContextItemState.DELETED
        if "EXPIRED" in loss.reason_reference.upper():
            return ContextItemState.EXPIRED
        return ContextItemState.INVALIDATED

    def record_loss(
        self,
        record: ContextLossRecordV1,
        *,
        fail_at: str | None = None,
    ) -> ContextLossRecordV1:
        with self._lock:
            self._sealed(record, record.loss_record_id)
            snapshot = self._load(record.owner_profile, record.project_scope)
            existing = next((row for row in snapshot.loss_records if row.loss_record_id == record.loss_record_id), None)
            if existing is not None:
                if existing.integrity_digest == record.integrity_digest:
                    return existing
                raise ContextLineageError(ContextLineageErrorCode.INTEGRITY_MISMATCH, record.loss_record_id)
            if record.authority_basis is not ContextLossAuthorityBasis.CALLER_DECLARED_DERIVED_CONTEXT:
                raise ContextLineageError(ContextLineageErrorCode.UNTRUSTED_LOSS_AUTHORITY, record.loss_record_id)
            items = self._items(snapshot)
            pinned = self._pinned_item_ids(snapshot)
            affected: list[ContextLineageItemV1] = []
            for item_id in record.affected_item_ids:
                item = items.get(item_id)
                if item is None:
                    raise ContextLineageError(ContextLineageErrorCode.UNKNOWN_ITEM, item_id)
                affected.append(item)
            actually_pinned = any(item.context_item_id in pinned or item.pinned_anchor_class is not None for item in affected)
            if record.pinned != actually_pinned:
                raise ContextLineageError(ContextLineageErrorCode.INTEGRITY_MISMATCH, "loss_pinned_flag")
            if any(item.record_class is ContextRecordClass.AUTHORITATIVE_SOURCE_REFERENCE for item in affected):
                raise ContextLineageError(ContextLineageErrorCode.UNTRUSTED_LOSS_AUTHORITY, "authoritative_source")
            if actually_pinned:
                raise ContextLineageError(ContextLineageErrorCode.PINNED_ANCHOR_PROTECTED, record.loss_record_id)
            if record.tombstone or record.deletion_generation:
                raise ContextLineageError(ContextLineageErrorCode.UNTRUSTED_LOSS_AUTHORITY, "caller_tombstone")
            revisions = tuple(
                seal_context_item(
                    replace(
                        item,
                        item_revision=item.item_revision + 1,
                        item_generation=item.item_generation + 1,
                        state=self._next_item_state(item, record),
                        deletion_generation=record.deletion_generation,
                    )
                )
                for item in affected
                if item.state is ContextItemState.CURRENT
            )
            self._crash(fail_at, "BEFORE_LOSS_RECORD_PERSISTENCE")
            candidate = replace(
                snapshot,
                lineage_items=snapshot.lineage_items + revisions,
                loss_records=snapshot.loss_records + (record,),
            )
            self._commit(candidate, fail_at=fail_at, after_boundary="AFTER_LOSS_RECORD_PERSISTENCE")
            return record

    def record_losses(
        self,
        records: tuple[ContextLossRecordV1, ...],
        *,
        fail_at: str | None = None,
    ) -> tuple[ContextLossRecordV1, ...]:
        """Atomically persist a bounded explicit-loss batch for deterministic campaigns."""
        if not records:
            return ()
        with self._lock:
            owner_profile = records[0].owner_profile
            project_scope = records[0].project_scope
            snapshot = self._load(owner_profile, project_scope)
            items = self._items(snapshot)
            pinned = self._pinned_item_ids(snapshot)
            existing_ids = {row.loss_record_id for row in snapshot.loss_records}
            revisions: list[ContextLineageItemV1] = []
            seen: set[str] = set()
            for record in records:
                self._scope_matches(owner_profile, project_scope, record)
                self._sealed(record, record.loss_record_id)
                if record.loss_record_id in existing_ids or record.loss_record_id in seen:
                    raise ContextLineageError(ContextLineageErrorCode.INTEGRITY_MISMATCH, record.loss_record_id)
                seen.add(record.loss_record_id)
                if record.authority_basis is not ContextLossAuthorityBasis.CALLER_DECLARED_DERIVED_CONTEXT:
                    raise ContextLineageError(ContextLineageErrorCode.UNTRUSTED_LOSS_AUTHORITY, record.loss_record_id)
                affected = []
                for item_id in record.affected_item_ids:
                    item = items.get(item_id)
                    if item is None:
                        raise ContextLineageError(ContextLineageErrorCode.UNKNOWN_ITEM, item_id)
                    affected.append(item)
                actually_pinned = any(item.context_item_id in pinned or item.pinned_anchor_class is not None for item in affected)
                if record.pinned != actually_pinned:
                    raise ContextLineageError(ContextLineageErrorCode.INTEGRITY_MISMATCH, "loss_pinned_flag")
                if any(item.record_class is ContextRecordClass.AUTHORITATIVE_SOURCE_REFERENCE for item in affected):
                    raise ContextLineageError(ContextLineageErrorCode.UNTRUSTED_LOSS_AUTHORITY, "authoritative_source")
                if actually_pinned:
                    raise ContextLineageError(ContextLineageErrorCode.PINNED_ANCHOR_PROTECTED, record.loss_record_id)
                if record.tombstone or record.deletion_generation:
                    raise ContextLineageError(ContextLineageErrorCode.UNTRUSTED_LOSS_AUTHORITY, "caller_tombstone")
                revisions.extend(
                    seal_context_item(replace(
                        item,
                        item_revision=item.item_revision + 1,
                        item_generation=item.item_generation + 1,
                        state=self._next_item_state(item, record),
                        deletion_generation=record.deletion_generation,
                    ))
                    for item in affected
                    if item.state is ContextItemState.CURRENT
                )
            self._crash(fail_at, "BEFORE_LOSS_RECORD_PERSISTENCE")
            candidate = replace(snapshot, lineage_items=snapshot.lineage_items + tuple(revisions), loss_records=snapshot.loss_records + records)
            self._commit(candidate, fail_at=fail_at, after_boundary="AFTER_LOSS_RECORD_PERSISTENCE")
            return records

    def _descendants_for_source(self, snapshot: ContextScopeSnapshotV1, source_id: str) -> tuple[ContextLineageItemV1, ...]:
        items = self._items(snapshot)
        selected: dict[str, ContextLineageItemV1] = {
            item.context_item_id: item for item in items.values() if item.source_id == source_id
        }
        changed = True
        while changed:
            changed = False
            for item in items.values():
                if item.context_item_id in selected:
                    continue
                if any(parent.context_item_id in selected for parent in item.parent_refs):
                    selected[item.context_item_id] = item
                    changed = True
        return tuple(selected[key] for key in sorted(selected))

    def synchronize_source(
        self,
        owner_profile: str,
        project_scope: str,
        source_id: str,
        *,
        expected_source_generation: int,
        fail_at: str | None = None,
    ) -> tuple[str, ...]:
        """Reflect source advance/expiry/delete and atomically invalidate descendants."""
        if self._live_vault:
            source_id = self._source_truth.context_source_id(source_id)
        with self._lock:
            snapshot = self._load(owner_profile, project_scope)
            affected = self._descendants_for_source(snapshot, source_id)
            roots = [item for item in affected if item.source_id == source_id]
            if not roots:
                raise ContextLineageError(ContextLineageErrorCode.UNKNOWN_ITEM, source_id)
            latest_source_generation = max(item.source_generation for item in roots)
            if latest_source_generation != expected_source_generation:
                raise ContextLineageError(ContextLineageErrorCode.STALE_ITEM_GENERATION, source_id)
            self._crash(fail_at, "BEFORE_SOURCE_DESCRIPTOR_CONSUMPTION")
            descriptor = self._source_truth.read_source(owner_profile, project_scope, source_id)
            now = self._now()
            if descriptor is not None:
                self._scope_matches(owner_profile, project_scope, descriptor)
            if descriptor is not None and descriptor.is_current_at(now) and descriptor.source_generation == latest_source_generation and all(
                root.source_hash == descriptor.content_hash and root.source_reference == descriptor.source_reference for root in roots
            ):
                return ()
            tombstone = descriptor is not None and descriptor.retention_state is SourceRetentionState.DELETED
            expired = descriptor is not None and (
                descriptor.retention_state is SourceRetentionState.EXPIRED
                or (descriptor.valid_until_ms is not None and descriptor.valid_until_ms < now)
            )
            if tombstone and self._tombstone(snapshot, source_id) is not None:
                return tuple(item.context_item_id for item in affected)
            if tombstone:
                self._crash(fail_at, "DURING_DELETION_PROPAGATION")
                self._crash(fail_at, "AFTER_TOMBSTONE_PERSISTENCE_BEFORE_DESCENDANT_INVALIDATION")
            elif descriptor is not None and descriptor.source_generation > latest_source_generation:
                self._crash(fail_at, "DURING_SOURCE_GENERATION_INVALIDATION")
            else:
                self._crash(fail_at, "DURING_DELETION_PROPAGATION" if descriptor and descriptor.deletion_tombstone else "DURING_SOURCE_GENERATION_INVALIDATION")
            if tombstone:
                state = ContextItemState.DELETED
                deletion_generation = descriptor.deletion_generation
                reason = "SOURCE_DELETED_TOMBSTONE_NO_RESURRECTION"
            elif expired:
                state = ContextItemState.EXPIRED
                deletion_generation = 0
                reason = "SOURCE_RETENTION_EXPIRED"
            elif descriptor is None or descriptor.retention_state in (SourceRetentionState.CORRUPT, SourceRetentionState.UNAVAILABLE):
                state = ContextItemState.INVALIDATED
                deletion_generation = 0
                reason = "SOURCE_CORRUPT_OR_UNAVAILABLE"
            else:
                state = ContextItemState.RECONSTRUCTION_REQUIRED
                deletion_generation = 0
                reason = "SOURCE_GENERATION_OR_HASH_ADVANCED"
            revisions = tuple(
                seal_context_item(
                    replace(
                        item,
                        item_revision=item.item_revision + 1,
                        item_generation=item.item_generation + 1,
                        state=state,
                        deletion_generation=deletion_generation,
                    )
                )
                for item in affected
                if item.state is ContextItemState.CURRENT
            )
            loss = seal_loss_record(
                ContextLossRecordV1(
                    loss_record_id=_stable_id("loss", source_id, latest_source_generation, reason, descriptor.source_generation if descriptor else "missing"),
                    owner_profile=owner_profile,
                    project_scope=project_scope,
                    affected_item_ids=tuple(item.context_item_id for item in affected),
                    source_id=source_id,
                    source_reference=roots[0].source_reference,
                    loss_class=ContextLossClass.CORRUPT_OR_UNAVAILABLE,
                    reason_reference=reason,
                    occurred_at_ms=now,
                    reconstructable=not tombstone and descriptor is not None and descriptor.retention_state is SourceRetentionState.CURRENT,
                    pinned=any(item.context_item_id in self._pinned_item_ids(snapshot) or item.pinned_anchor_class is not None for item in affected),
                    deletion_generation=deletion_generation,
                    tombstone=tombstone,
                    authority_basis=ContextLossAuthorityBasis.AUTHORITATIVE_SOURCE_OBSERVATION,
                )
            )
            tombstones = snapshot.source_tombstones
            if tombstone:
                source_tombstone = seal_source_tombstone(
                    ContextSourceTombstoneV1(
                        source_id=source_id,
                        owner_profile=owner_profile,
                        project_scope=project_scope,
                        deletion_generation=descriptor.deletion_generation,
                        last_source_generation=latest_source_generation,
                        last_source_hash=roots[0].source_hash,
                        recorded_at_ms=now,
                    )
                )
                tombstones += (source_tombstone,)
            candidate = replace(
                snapshot,
                lineage_items=snapshot.lineage_items + revisions,
                loss_records=snapshot.loss_records + (loss,),
                source_tombstones=tombstones,
            )
            self._commit(candidate, fail_at=fail_at, after_boundary="AFTER_SOURCE_INVALIDATION_PERSISTENCE")
            return tuple(item.context_item_id for item in affected)

    def expire_derived(
        self,
        owner_profile: str,
        project_scope: str,
        *,
        now_ms: int,
        fail_at: str | None = None,
    ) -> tuple[str, ...]:
        with self._lock:
            snapshot = self._load(owner_profile, project_scope)
            pinned = self._pinned_item_ids(snapshot)
            expired = tuple(
                item for item in self._items(snapshot).values()
                if item.record_class is not ContextRecordClass.AUTHORITATIVE_SOURCE_REFERENCE
                and item.state is ContextItemState.CURRENT
                and item.expires_at_ms is not None
                and item.expires_at_ms < now_ms
            )
            if any(item.context_item_id in pinned or item.pinned_anchor_class is not None for item in expired):
                raise ContextLineageError(ContextLineageErrorCode.PINNED_ANCHOR_PROTECTED, "derived_expiry")
            if not expired:
                return ()
            self._crash(fail_at, "DURING_RETENTION_DERIVED_GC")
            revisions: list[ContextLineageItemV1] = []
            losses: list[ContextLossRecordV1] = []
            for item in sorted(expired, key=lambda row: row.context_item_id):
                revisions.append(seal_context_item(replace(item, item_revision=item.item_revision + 1, item_generation=item.item_generation + 1, state=ContextItemState.EXPIRED)))
                losses.append(seal_loss_record(ContextLossRecordV1(
                    loss_record_id=_stable_id("loss", item.context_item_id, item.item_generation, "DERIVED_RETENTION_EXPIRED"),
                    owner_profile=owner_profile,
                    project_scope=project_scope,
                    affected_item_ids=(item.context_item_id,),
                    source_id="",
                    source_reference=item.reconstruction_pointer,
                    loss_class=ContextLossClass.OMITTED_BY_POLICY,
                    reason_reference="DERIVED_RETENTION_EXPIRED",
                    occurred_at_ms=now_ms,
                    reconstructable=True,
                    pinned=False,
                    deletion_generation=0,
                    tombstone=False,
                    authority_basis=ContextLossAuthorityBasis.DERIVED_CONTEXT_POLICY_OBSERVATION,
                )))
            candidate = replace(snapshot, lineage_items=snapshot.lineage_items + tuple(revisions), loss_records=snapshot.loss_records + tuple(losses))
            self._commit(candidate, fail_at=fail_at, after_boundary="AFTER_RETENTION_DERIVED_GC")
            return tuple(item.context_item_id for item in expired)

    def _valid_for_reconstruction(self, snapshot: ContextScopeSnapshotV1, item: ContextLineageItemV1) -> bool:
        try:
            self._validate_current_source_ancestry(snapshot, item)
            for parent_ref in item.parent_refs:
                self._validate_parent(snapshot, item, parent_ref)
            return True
        except ContextLineageError:
            return False

    @staticmethod
    def _manifest_ref(item: ContextLineageItemV1) -> ContextManifestItemRefV1:
        return ContextManifestItemRefV1(
            context_item_id=item.context_item_id,
            item_generation=item.item_generation,
            item_integrity_digest=item.integrity_digest,
            tier=item.tier,
            record_class=item.record_class,
            source_reference=item.source_reference,
            source_generation=item.source_generation,
            source_hash=item.source_hash,
            supplemental=item.record_class is not ContextRecordClass.AUTHORITATIVE_SOURCE_REFERENCE,
        )

    def _reconstruction_basis_digests(
        self,
        snapshot: ContextScopeSnapshotV1,
        anchor_set: ContextAnchorSetV1,
        manifest: ContextReconstructionManifestV1,
        *,
        require_complete_current: bool,
    ) -> tuple[str, str, str, str]:
        """Resolve a deterministic basis and, for COMPLETE truth, prove it is current."""
        latest_anchor_set = self._anchor_sets(snapshot).get(anchor_set.anchor_set_id)
        if (
            latest_anchor_set is None
            or latest_anchor_set.anchor_set_generation != anchor_set.anchor_set_generation
            or latest_anchor_set.integrity_digest != anchor_set.integrity_digest
            or not latest_anchor_set.integrity_valid()
        ):
            raise ContextLineageError(ContextLineageErrorCode.STALE_RECONSTRUCTION_BASIS, "anchor_set")
        if not manifest.integrity_valid():
            raise ContextLineageError(ContextLineageErrorCode.INTEGRITY_MISMATCH, "reconstruction_manifest")
        selected_ids = tuple(sorted(set(
            tuple(ref.context_item_id for ref in manifest.ordered_items)
            + manifest.missing_item_ids
            + manifest.invalid_item_ids
        )))
        items = self._items(snapshot)
        item_facts: list[object] = []
        source_items: dict[str, ContextLineageItemV1] = {}
        refs_by_item = {ref.context_item_id: ref for ref in manifest.ordered_items}
        for item_id in selected_ids:
            item = items.get(item_id)
            if item is None:
                item_facts.append((item_id, "MISSING"))
                continue
            item_facts.append((
                item.context_item_id,
                item.item_generation,
                item.integrity_digest,
                item.state.value,
                item.deletion_generation,
                tuple((parent.context_item_id, parent.item_generation, parent.item_integrity_digest) for parent in item.parent_refs),
            ))
            try:
                ancestors = self._authoritative_ancestors(snapshot, item)
            except ContextLineageError:
                ancestors = ()
            for source_item in ancestors:
                source_items[source_item.source_id] = source_item
            if require_complete_current:
                ref = refs_by_item.get(item_id)
                if (
                    ref is None
                    or item.item_generation != ref.item_generation
                    or item.integrity_digest != ref.item_integrity_digest
                    or item.tier is not ref.tier
                    or item.record_class is not ref.record_class
                    or item.source_reference != ref.source_reference
                    or item.source_generation != ref.source_generation
                    or item.source_hash != ref.source_hash
                ):
                    raise ContextLineageError(ContextLineageErrorCode.STALE_RECONSTRUCTION_BASIS, item_id)
                if not self._valid_for_reconstruction(snapshot, item):
                    raise ContextLineageError(ContextLineageErrorCode.STALE_RECONSTRUCTION_BASIS, item_id)
        descriptor_facts: list[object] = []
        source_bindings: set[str] = set()
        for source_id, source_item in sorted(source_items.items()):
            descriptor = self._source_truth.read_source(
                anchor_set.owner_profile,
                anchor_set.project_scope,
                source_id,
            )
            if descriptor is None:
                descriptor_facts.append((source_id, "MISSING"))
                if require_complete_current:
                    raise ContextLineageError(ContextLineageErrorCode.STALE_RECONSTRUCTION_BASIS, source_id)
                continue
            self._scope_matches(anchor_set.owner_profile, anchor_set.project_scope, descriptor)
            descriptor_facts.append((source_id, context_digest(descriptor)))
            if require_complete_current and (
                not descriptor.is_current_at(self._now())
                or not self._source_item_matches(source_item, descriptor)
                or self._tombstone(snapshot, source_id) is not None
            ):
                raise ContextLineageError(ContextLineageErrorCode.STALE_RECONSTRUCTION_BASIS, source_id)
            source_bindings.add(f"{source_item.source_id}:{source_item.source_generation}:{source_item.source_hash}")
        if require_complete_current:
            if manifest.completeness is not ReconstructionCompleteness.COMPLETE:
                raise ContextLineageError(ContextLineageErrorCode.STALE_RECONSTRUCTION_BASIS, "not_complete")
            bound = self._validate_anchor_set_items(snapshot, anchor_set)
            expected_anchor_ids = tuple(anchor.anchor_id for anchor in anchor_set.anchors)
            if manifest.pinned_anchor_ids != expected_anchor_ids:
                raise ContextLineageError(ContextLineageErrorCode.PINNED_ANCHOR_PROTECTED, "reconstruction_anchor_set")
            for anchor in anchor_set.anchors:
                item = bound[anchor.anchor_id]
                ref = refs_by_item.get(item.context_item_id)
                if ref is None or ref.item_generation != anchor.item_generation or ref.item_integrity_digest != anchor.item_integrity_digest:
                    raise ContextLineageError(ContextLineageErrorCode.STALE_RECONSTRUCTION_BASIS, anchor.anchor_id)
        related_losses = tuple(sorted(
            (
                record for record in snapshot.loss_records
                if set(record.affected_item_ids) & set(selected_ids)
            ),
            key=lambda record: record.loss_record_id,
        ))
        related_loss_ids = tuple(record.loss_record_id for record in related_losses)
        if require_complete_current and manifest.explicit_loss_record_ids != related_loss_ids:
            raise ContextLineageError(ContextLineageErrorCode.STALE_RECONSTRUCTION_BASIS, "loss_set")
        source_set_digest = context_digest(tuple(sorted(source_bindings)))
        lineage_set_digest = context_digest(tuple(ref.item_integrity_digest for ref in manifest.ordered_items))
        loss_set_digest = context_digest(tuple(record.integrity_digest for record in related_losses))
        tombstone_facts = tuple(sorted(
            (row.source_id, row.deletion_generation, row.integrity_digest)
            for row in snapshot.source_tombstones
            if row.source_id in source_items
        ))
        reconstruction_basis_digest = context_digest({
            "anchor_set_id": anchor_set.anchor_set_id,
            "anchor_set_generation": anchor_set.anchor_set_generation,
            "anchor_set_integrity_digest": anchor_set.integrity_digest,
            "owner_profile": anchor_set.owner_profile,
            "project_scope": anchor_set.project_scope,
            "logical_session_id": anchor_set.logical_conversation_session_id,
            "session_generation": anchor_set.session_generation,
            "exact_resume_reference": manifest.exact_resume_reference,
            "manifest_request_id": manifest.request_id,
            "manifest_completeness": manifest.completeness.value,
            "item_facts": tuple(item_facts),
            "descriptor_facts": tuple(descriptor_facts),
            "tombstone_facts": tombstone_facts,
            "source_set_digest": source_set_digest,
            "lineage_set_digest": lineage_set_digest,
            "loss_set_digest": loss_set_digest,
        })
        return source_set_digest, lineage_set_digest, loss_set_digest, reconstruction_basis_digest

    def _verify_reconstruction_receipt_current(
        self,
        snapshot: ContextScopeSnapshotV1,
        receipt: ContextReconstructionReceiptV1,
        manifest: ContextReconstructionManifestV1,
    ) -> ContextAnchorSetV1:
        """Prove that historical COMPLETE evidence still describes current truth."""
        if not receipt.integrity_valid() or not manifest.integrity_valid():
            raise ContextLineageError(ContextLineageErrorCode.INTEGRITY_MISMATCH, "receipt_or_manifest")
        anchor_set = self._anchor_sets(snapshot).get(receipt.anchor_set_id)
        if anchor_set is None:
            raise ContextLineageError(ContextLineageErrorCode.STALE_RECONSTRUCTION_BASIS, "anchor_set_missing")
        if (
            receipt.reconstruction_basis_digest == "0" * 64
            or receipt.manifest_id != manifest.manifest_id
            or receipt.request_id != manifest.request_id
            or receipt.anchor_set_id != manifest.anchor_set_id
            or receipt.anchor_set_generation != manifest.anchor_set_generation
            or receipt.anchor_set_generation != anchor_set.anchor_set_generation
            or receipt.receipt_generation != manifest.reconstruction_generation
            or receipt.completeness is not manifest.completeness
            or receipt.reconstructed_item_ids != tuple(sorted(ref.context_item_id for ref in manifest.ordered_items))
            or receipt.missing_item_ids != manifest.missing_item_ids
            or receipt.invalid_item_ids != manifest.invalid_item_ids
            or receipt.exact_resume_reference != manifest.exact_resume_reference
            or receipt.receipt_id != _stable_id("receipt", manifest.integrity_digest, receipt.receipt_generation)
            or receipt.owner_profile != anchor_set.owner_profile
            or receipt.project_scope != anchor_set.project_scope
            or receipt.logical_session_id != anchor_set.logical_conversation_session_id
            or receipt.session_generation != anchor_set.session_generation
            or receipt.goal_id != anchor_set.goal_id
            or receipt.work_graph_id != anchor_set.work_graph_id
            or receipt.exact_resume_reference != anchor_set.exact_resume_reference
        ):
            raise ContextLineageError(ContextLineageErrorCode.STALE_RECONSTRUCTION_BASIS, "receipt_binding")
        digests = self._reconstruction_basis_digests(
            snapshot,
            anchor_set,
            manifest,
            require_complete_current=receipt.completeness is ReconstructionCompleteness.COMPLETE,
        )
        if digests != (
            receipt.source_set_digest,
            receipt.lineage_set_digest,
            receipt.loss_set_digest,
            receipt.reconstruction_basis_digest,
        ):
            raise ContextLineageError(ContextLineageErrorCode.STALE_RECONSTRUCTION_BASIS, "basis_digest")
        return anchor_set

    def reconstruct(
        self,
        request: ContextReconstructionRequestV1,
        *,
        fail_at: str | None = None,
    ) -> tuple[ContextReconstructionManifestV1, ContextReconstructionReceiptV1]:
        """Build and persist a deterministic reference-only reconstruction proof."""
        with self._lock:
            snapshot = self._load(request.owner_profile, request.project_scope)
            if len(request.requested_item_ids) > self._limits.max_reconstruction_requested_items:
                raise ContextLineageError(ContextLineageErrorCode.CAPACITY_EXHAUSTED, "reconstruction_requested_items")
            if request.max_output_items > self._limits.max_reconstruction_output_items:
                raise ContextLineageError(ContextLineageErrorCode.CAPACITY_EXHAUSTED, "reconstruction_output_items")
            anchor_set = self._anchor_sets(snapshot).get(request.anchor_set_id)
            if anchor_set is None:
                raise ContextLineageError(ContextLineageErrorCode.RECONSTRUCTION_BLOCKED, "anchor_set_missing")
            self._scope_matches(request.owner_profile, request.project_scope, anchor_set)
            if anchor_set.anchor_set_generation != request.expected_anchor_set_generation:
                raise ContextLineageError(ContextLineageErrorCode.STALE_ANCHOR_SET_GENERATION, request.anchor_set_id)
            if anchor_set.exact_resume_reference != request.exact_resume_reference:
                raise ContextLineageError(ContextLineageErrorCode.ANCHOR_BINDING_MISMATCH, "exact_resume_reference")
            prior_receipt = next(
                (row for row in reversed(snapshot.reconstruction_receipts) if row.request_id == request.request_id),
                None,
            )
            if prior_receipt is not None and prior_receipt.receipt_generation == request.expected_reconstruction_generation + 1:
                prior_manifest = next(
                    (row for row in snapshot.reconstruction_manifests if row.manifest_id == prior_receipt.manifest_id),
                    None,
                )
                if (
                    prior_manifest is not None
                    and
                    prior_receipt.anchor_set_generation == request.expected_anchor_set_generation
                    and prior_receipt.budget_items == min(request.max_output_items, self._limits.max_reconstruction_output_items)
                    and prior_receipt.budget_bytes == min(request.max_metadata_bytes, self._limits.max_metadata_bytes)
                    and prior_receipt.exact_resume_reference == request.exact_resume_reference
                ):
                    self._crash(fail_at, "DURING_RECONSTRUCTION_REPLAY_CURRENTNESS_VALIDATION")
                    self._verify_reconstruction_receipt_current(snapshot, prior_receipt, prior_manifest)
                    return prior_manifest, prior_receipt
                raise ContextLineageError(ContextLineageErrorCode.INTEGRITY_MISMATCH, "request_id_conflicting_replay")
            if prior_receipt is not None:
                raise ContextLineageError(ContextLineageErrorCode.INTEGRITY_MISMATCH, "request_id_conflicting_replay")
            current_receipt_generation = max((row.receipt_generation for row in snapshot.reconstruction_receipts), default=0)
            if request.expected_reconstruction_generation != current_receipt_generation:
                raise ContextLineageError(ContextLineageErrorCode.STALE_RECONSTRUCTION_GENERATION, request.request_id)
            items = self._items(snapshot)
            anchor_item_ids = tuple(sorted({anchor.context_item_id for anchor in anchor_set.anchors}))
            selected_ids = set(anchor_item_ids) | set(request.requested_item_ids)
            missing: set[str] = set()
            invalid: set[str] = set()
            valid_items: list[ContextLineageItemV1] = []
            for item_id in selected_ids:
                item = items.get(item_id)
                if item is None:
                    missing.add(item_id)
                elif not self._valid_for_reconstruction(snapshot, item):
                    invalid.add(item_id)
                else:
                    valid_items.append(item)
            valid_items.sort(key=lambda item: (TIER_ORDER[item.tier], item.record_class.value, item.context_item_id, item.item_generation))
            required_failures = (missing | invalid) & set(anchor_item_ids)
            max_items = min(request.max_output_items, self._limits.max_reconstruction_output_items)
            max_bytes = min(request.max_metadata_bytes, self._limits.max_metadata_bytes)
            refs: list[ContextManifestItemRefV1] = []
            used_bytes = 0
            budget_omitted: list[ContextLineageItemV1] = []
            for item in valid_items:
                ref = self._manifest_ref(item)
                size = context_metadata_bytes(ref)
                required = item.context_item_id in anchor_item_ids
                if len(refs) >= max_items or used_bytes + size > max_bytes:
                    if required:
                        required_failures.add(item.context_item_id)
                    else:
                        budget_omitted.append(item)
                        invalid.add(item.context_item_id)
                    continue
                refs.append(ref)
                used_bytes += size
            new_losses: list[ContextLossRecordV1] = []
            budget_omitted_ids = {item.context_item_id for item in budget_omitted}
            for item_id in sorted(invalid - set(anchor_item_ids) - budget_omitted_ids):
                item = items[item_id]
                new_losses.append(seal_loss_record(ContextLossRecordV1(
                    loss_record_id=_stable_id("loss", request.request_id, item.context_item_id, "OPTIONAL_INVALID"),
                    owner_profile=request.owner_profile,
                    project_scope=request.project_scope,
                    affected_item_ids=(item.context_item_id,),
                    source_id=item.source_id,
                    source_reference=item.source_reference or item.reconstruction_pointer,
                    loss_class=ContextLossClass.CORRUPT_OR_UNAVAILABLE,
                    reason_reference="OPTIONAL_RECONSTRUCTION_SOURCE_INVALID_OR_UNAVAILABLE",
                    occurred_at_ms=request.requested_at_ms,
                    reconstructable=False,
                    pinned=False,
                    deletion_generation=0,
                    tombstone=False,
                    authority_basis=ContextLossAuthorityBasis.DERIVED_CONTEXT_POLICY_OBSERVATION,
                )))
            for item in budget_omitted:
                new_losses.append(seal_loss_record(ContextLossRecordV1(
                    loss_record_id=_stable_id("loss", request.request_id, item.context_item_id, "RECONSTRUCTION_BUDGET"),
                    owner_profile=request.owner_profile,
                    project_scope=request.project_scope,
                    affected_item_ids=(item.context_item_id,),
                    source_id="",
                    source_reference=item.reconstruction_pointer,
                    loss_class=ContextLossClass.EVICTED_BY_BUDGET,
                    reason_reference="RECONSTRUCTION_BUDGET_OMISSION",
                    occurred_at_ms=request.requested_at_ms,
                    reconstructable=True,
                    pinned=False,
                    deletion_generation=0,
                    tombstone=False,
                    authority_basis=ContextLossAuthorityBasis.DERIVED_CONTEXT_POLICY_OBSERVATION,
                )))
            loss_records = snapshot.loss_records + tuple(new_losses)
            related_losses = tuple(sorted(
                record.loss_record_id for record in loss_records
                if set(record.affected_item_ids) & selected_ids
            ))
            if required_failures:
                completeness = ReconstructionCompleteness.BLOCKED
            elif missing or invalid:
                completeness = ReconstructionCompleteness.INCOMPLETE
            else:
                completeness = ReconstructionCompleteness.COMPLETE
            generation = current_receipt_generation + 1
            manifest_id = _stable_id("reconstruction", request.request_id, anchor_set.integrity_digest, generation)
            manifest = seal_reconstruction_manifest(ContextReconstructionManifestV1(
                manifest_id=manifest_id,
                request_id=request.request_id,
                owner_profile=request.owner_profile,
                project_scope=request.project_scope,
                anchor_set_id=anchor_set.anchor_set_id,
                anchor_set_generation=anchor_set.anchor_set_generation,
                reconstruction_generation=generation,
                ordered_items=tuple(refs),
                pinned_anchor_ids=tuple(anchor.anchor_id for anchor in anchor_set.anchors),
                explicit_loss_record_ids=related_losses,
                missing_item_ids=tuple(sorted(missing)),
                invalid_item_ids=tuple(sorted(invalid | required_failures)),
                completeness=completeness,
                metadata_bytes=used_bytes,
                exact_resume_reference=request.exact_resume_reference,
            ))
            basis_snapshot = replace(snapshot, loss_records=loss_records)
            source_set_digest, lineage_set_digest, loss_set_digest, reconstruction_basis_digest = self._reconstruction_basis_digests(
                basis_snapshot,
                anchor_set,
                manifest,
                require_complete_current=completeness is ReconstructionCompleteness.COMPLETE,
            )
            receipt = seal_reconstruction_receipt(ContextReconstructionReceiptV1(
                receipt_id=_stable_id("receipt", manifest.integrity_digest, generation),
                request_id=request.request_id,
                manifest_id=manifest.manifest_id,
                anchor_set_id=anchor_set.anchor_set_id,
                anchor_set_generation=anchor_set.anchor_set_generation,
                owner_profile=request.owner_profile,
                project_scope=request.project_scope,
                logical_session_id=anchor_set.logical_conversation_session_id,
                session_generation=anchor_set.session_generation,
                goal_id=anchor_set.goal_id,
                work_graph_id=anchor_set.work_graph_id,
                source_set_digest=source_set_digest,
                lineage_set_digest=lineage_set_digest,
                loss_set_digest=loss_set_digest,
                reconstructed_item_ids=tuple(sorted(ref.context_item_id for ref in refs)),
                missing_item_ids=manifest.missing_item_ids,
                invalid_item_ids=manifest.invalid_item_ids,
                completeness=completeness,
                budget_items=max_items,
                budget_bytes=max_bytes,
                used_bytes=used_bytes,
                exact_resume_reference=request.exact_resume_reference,
                receipt_generation=generation,
                recorded_at_ms=request.requested_at_ms,
                reconstruction_basis_digest=reconstruction_basis_digest,
            ))
            self._crash(fail_at, "AFTER_RECONSTRUCTION_BASIS_SEAL_BEFORE_PERSISTENCE")
            self._crash(fail_at, "BEFORE_RECONSTRUCTION_MANIFEST_PERSISTENCE")
            manifests = (snapshot.reconstruction_manifests + (manifest,))[-self._limits.max_reconstruction_receipts :]
            receipts = (snapshot.reconstruction_receipts + (receipt,))[-self._limits.max_reconstruction_receipts :]
            candidate = replace(snapshot, loss_records=loss_records, reconstruction_manifests=manifests, reconstruction_receipts=receipts)
            self._commit(candidate, fail_at=fail_at, after_boundary="AFTER_RECONSTRUCTION_MANIFEST_PERSISTENCE_BEFORE_RECEIPT_ACKNOWLEDGMENT")
            return manifest, receipt

    def _project_continuation_manifest(self, snapshot, receipt_id, *, model_session_generation_reference, created_at_ms, fail_at=None):
        """Reobserve canonical reconstruction truth without promoting any state."""
        owner_profile, project_scope = snapshot.owner_profile, snapshot.project_scope
        receipt = next((row for row in snapshot.reconstruction_receipts if row.receipt_id == receipt_id), None)
        if receipt is None or not receipt.integrity_valid():
            raise ContextLineageError(ContextLineageErrorCode.RECONSTRUCTION_BLOCKED, "receipt_missing_or_forged")
        self._scope_matches(owner_profile, project_scope, receipt)
        if receipt.completeness is not ReconstructionCompleteness.COMPLETE:
            raise ContextLineageError(ContextLineageErrorCode.RECONSTRUCTION_BLOCKED, receipt.completeness.value)
        manifest = next((row for row in snapshot.reconstruction_manifests if row.manifest_id == receipt.manifest_id), None)
        if manifest is None:
            raise ContextLineageError(ContextLineageErrorCode.RECONSTRUCTION_BLOCKED, "manifest_or_anchor_missing")
        self._crash(fail_at, "DURING_CONTINUATION_CURRENTNESS_REVALIDATION")
        try:
            anchor_set = self._verify_reconstruction_receipt_current(snapshot, receipt, manifest)
        except ContextLineageError as exc:
            raise ContextLineageError(ContextLineageErrorCode.RECONSTRUCTION_BLOCKED, f"current_reconstruction_required:{exc.detail}") from exc
        expected_anchor_ids = tuple(anchor.anchor_id for anchor in anchor_set.anchors)
        if manifest.pinned_anchor_ids != expected_anchor_ids:
            raise ContextLineageError(ContextLineageErrorCode.PINNED_ANCHOR_PROTECTED, "continuation_anchor_drop")
        if len(manifest.ordered_items) > self._limits.max_continuation_manifest_references:
            raise ContextLineageError(ContextLineageErrorCode.CAPACITY_EXHAUSTED, "continuation_references")
        self._crash(fail_at, "DURING_CONTINUATION_MANIFEST_CONSTRUCTION")
        authoritative = tuple(sorted(ref.context_item_id for ref in manifest.ordered_items if not ref.supplemental))
        supplemental = tuple(sorted(ref.context_item_id for ref in manifest.ordered_items if ref.supplemental))
        result = seal_continuation_manifest(ContextContinuationManifestV1(
            continuation_manifest_id=_stable_id("continuation", receipt.integrity_digest, model_session_generation_reference),
            owner_profile=owner_profile,
            project_scope=project_scope,
            logical_session_id=anchor_set.logical_conversation_session_id,
            session_generation=anchor_set.session_generation,
            model_session_generation_reference=model_session_generation_reference,
            context_epoch_reference=anchor_set.context_epoch_reference,
            goal_id=anchor_set.goal_id,
            goal_revision=anchor_set.goal_revision,
            work_graph_id=anchor_set.work_graph_id,
            work_graph_generation=anchor_set.work_graph_generation,
            node_id=anchor_set.node_id,
            step_attempt_id=anchor_set.step_attempt_id,
            cancellation_generation=anchor_set.cancellation_generation,
            invalidation_epoch=anchor_set.invalidation_epoch,
            exact_resume_reference=anchor_set.exact_resume_reference,
            anchor_set_id=anchor_set.anchor_set_id,
            anchor_set_generation=anchor_set.anchor_set_generation,
            pinned_anchor_ids=expected_anchor_ids,
            authoritative_item_ids=authoritative,
            supplemental_item_ids=supplemental,
            explicit_loss_record_ids=manifest.explicit_loss_record_ids,
            reconstruction_receipt_id=receipt.receipt_id,
            reconstruction_receipt_digest=receipt.integrity_digest,
            created_at_ms=created_at_ms,
        ))
        return result

    def build_continuation_manifest(
        self,
        owner_profile: str,
        project_scope: str,
        receipt_id: str,
        *,
        model_session_generation_reference: str,
        created_at_ms: int,
        fail_at: str | None = None,
    ) -> ContextContinuationManifestV1:
        """Provide Task019's deterministic seam without implementing rollover."""
        with self._lock:
            snapshot = self._load(owner_profile, project_scope)
            result = self._project_continuation_manifest(snapshot, receipt_id,
                model_session_generation_reference=model_session_generation_reference,
                created_at_ms=created_at_ms, fail_at=fail_at)
            existing = next((row for row in snapshot.continuation_manifests if row.continuation_manifest_id == result.continuation_manifest_id), None)
            if existing is not None:
                if existing.integrity_digest == result.integrity_digest:
                    return existing
                raise ContextLineageError(ContextLineageErrorCode.INTEGRITY_MISMATCH, result.continuation_manifest_id)
            candidate = replace(snapshot, continuation_manifests=snapshot.continuation_manifests + (result,))
            self._commit(candidate, fail_at=fail_at, after_boundary="AFTER_CONTINUATION_MANIFEST_PERSISTENCE")
            return result

    def revalidate_continuation_manifest(self, manifest: ContextContinuationManifestV1) -> ContextContinuationManifestV1:
        """Read only an exact previously issued manifest whose sources remain current."""
        if type(manifest) is not ContextContinuationManifestV1:
            raise TypeError("ContextContinuationManifestV1_required")
        with self._lock:
            self._sealed(manifest, manifest.continuation_manifest_id)
            snapshot = self._load(manifest.owner_profile, manifest.project_scope)
            issued = next((row for row in snapshot.continuation_manifests
                           if row.continuation_manifest_id == manifest.continuation_manifest_id), None)
            if issued != manifest:
                raise ContextLineageError(ContextLineageErrorCode.RECONSTRUCTION_BLOCKED,
                                          "continuation_manifest_not_issued_or_mismatch")
            current = self._project_continuation_manifest(snapshot, manifest.reconstruction_receipt_id,
                model_session_generation_reference=manifest.model_session_generation_reference,
                created_at_ms=manifest.created_at_ms)
            if current != manifest:
                raise ContextLineageError(ContextLineageErrorCode.RECONSTRUCTION_BLOCKED,
                                          "continuation_manifest_current_binding_mismatch")
            return current

    def create_trajectory_episode(
        self,
        episode: ContextTrajectoryEpisodeV1,
        *,
        fail_at: str | None = None,
    ) -> ContextTrajectoryEpisodeV1:
        with self._lock:
            snapshot = self._load(episode.owner_profile, episode.project_scope)
            existing = next((row for row in snapshot.trajectory_episodes if row.episode_id == episode.episode_id), None)
            if existing is not None:
                if existing == episode and not existing.delete_tombstone:
                    return existing
                raise ContextLineageError(
                    ContextLineageErrorCode.NO_RESURRECTION if existing.delete_tombstone else ContextLineageErrorCode.TRAJECTORY_REJECTED,
                    episode.episode_id,
                )
            if episode.events or episode.episode_generation != 1 or episode.delete_tombstone:
                raise ContextLineageError(ContextLineageErrorCode.TRAJECTORY_REJECTED, "episode_initial_state")
            candidate = replace(snapshot, trajectory_episodes=snapshot.trajectory_episodes + (episode,))
            self._commit(candidate, fail_at=fail_at, after_boundary="AFTER_TRAJECTORY_EPISODE_PERSISTENCE")
            return episode

    def append_trajectory_event(
        self,
        owner_profile: str,
        project_scope: str,
        event: ContextTrajectoryEventV1,
        *,
        expected_episode_generation: int,
        fail_at: str | None = None,
    ) -> ContextTrajectoryEpisodeV1:
        with self._lock:
            snapshot = self._load(owner_profile, project_scope)
            episodes = list(snapshot.trajectory_episodes)
            index = next((i for i, row in enumerate(episodes) if row.episode_id == event.episode_id), None)
            if index is None:
                raise ContextLineageError(ContextLineageErrorCode.TRAJECTORY_REJECTED, "episode_missing")
            episode = episodes[index]
            self._scope_matches(owner_profile, project_scope, episode)
            if episode.delete_tombstone:
                raise ContextLineageError(ContextLineageErrorCode.NO_RESURRECTION, episode.episode_id)
            if episode.episode_generation != expected_episode_generation or event.event_generation != expected_episode_generation:
                raise ContextLineageError(ContextLineageErrorCode.STALE_TRAJECTORY_GENERATION, episode.episode_id)
            if any(row.event_id == event.event_id for row in episode.events):
                existing = next(row for row in episode.events if row.event_id == event.event_id)
                if existing == event:
                    return episode
                raise ContextLineageError(ContextLineageErrorCode.TRAJECTORY_REJECTED, "event_conflict")
            if len(episode.events) >= self._limits.max_trajectory_events_per_episode:
                raise ContextLineageError(ContextLineageErrorCode.CAPACITY_EXHAUSTED, "trajectory_events")
            if context_metadata_bytes(event) > self._limits.max_metadata_bytes:
                raise ContextLineageError(ContextLineageErrorCode.CAPACITY_EXHAUSTED, "trajectory_event_bytes")
            items = self._items(snapshot)
            for item_id in event.context_lineage_item_ids:
                item = items.get(item_id)
                if item is None:
                    raise ContextLineageError(ContextLineageErrorCode.UNKNOWN_ITEM, item_id)
                self._scope_matches(owner_profile, project_scope, item)
            self._crash(fail_at, "DURING_TRAJECTORY_EVENT_PERSISTENCE")
            updated = replace(episode, episode_generation=episode.episode_generation + 1, events=episode.events + (event,))
            episodes[index] = updated
            candidate = replace(snapshot, trajectory_episodes=tuple(episodes))
            self._commit(candidate, fail_at=fail_at, after_boundary="AFTER_TRAJECTORY_EVENT_PERSISTENCE")
            return updated

    def append_trajectory_events(
        self,
        owner_profile: str,
        project_scope: str,
        episode_id: str,
        events: tuple[ContextTrajectoryEventV1, ...],
        *,
        expected_episode_generation: int,
        fail_at: str | None = None,
    ) -> ContextTrajectoryEpisodeV1:
        """Atomically append a bounded ordered event batch with generation fencing."""
        if not events:
            raise ContextLineageError(ContextLineageErrorCode.TRAJECTORY_REJECTED, "empty_event_batch")
        with self._lock:
            snapshot = self._load(owner_profile, project_scope)
            episodes = list(snapshot.trajectory_episodes)
            index = next((i for i, row in enumerate(episodes) if row.episode_id == episode_id), None)
            if index is None:
                raise ContextLineageError(ContextLineageErrorCode.TRAJECTORY_REJECTED, "episode_missing")
            episode = episodes[index]
            self._scope_matches(owner_profile, project_scope, episode)
            if episode.delete_tombstone:
                raise ContextLineageError(ContextLineageErrorCode.NO_RESURRECTION, episode_id)
            if episode.episode_generation != expected_episode_generation:
                raise ContextLineageError(ContextLineageErrorCode.STALE_TRAJECTORY_GENERATION, episode_id)
            if len(episode.events) + len(events) > self._limits.max_trajectory_events_per_episode:
                raise ContextLineageError(ContextLineageErrorCode.CAPACITY_EXHAUSTED, "trajectory_events")
            expected = expected_episode_generation
            seen = {row.event_id for row in episode.events}
            items = self._items(snapshot)
            for event in events:
                if event.episode_id != episode_id or event.event_generation != expected or event.event_id in seen:
                    raise ContextLineageError(ContextLineageErrorCode.STALE_TRAJECTORY_GENERATION, event.event_id)
                seen.add(event.event_id)
                expected += 1
                for item_id in event.context_lineage_item_ids:
                    item = items.get(item_id)
                    if item is None:
                        raise ContextLineageError(ContextLineageErrorCode.UNKNOWN_ITEM, item_id)
                    self._scope_matches(owner_profile, project_scope, item)
            self._crash(fail_at, "DURING_TRAJECTORY_EVENT_PERSISTENCE")
            updated = replace(episode, episode_generation=expected_episode_generation + len(events), events=episode.events + events)
            episodes[index] = updated
            candidate = replace(snapshot, trajectory_episodes=tuple(episodes))
            self._commit(candidate, fail_at=fail_at, after_boundary="AFTER_TRAJECTORY_EVENT_PERSISTENCE")
            return updated

    def delete_trajectory_episode(
        self,
        owner_profile: str,
        project_scope: str,
        episode_id: str,
        *,
        expected_episode_generation: int,
        deletion_generation: int,
        fail_at: str | None = None,
    ) -> ContextTrajectoryEpisodeV1:
        with self._lock:
            snapshot = self._load(owner_profile, project_scope)
            episodes = list(snapshot.trajectory_episodes)
            index = next((i for i, row in enumerate(episodes) if row.episode_id == episode_id), None)
            if index is None:
                raise ContextLineageError(ContextLineageErrorCode.TRAJECTORY_REJECTED, "episode_missing")
            episode = episodes[index]
            if episode.episode_generation != expected_episode_generation or deletion_generation <= episode.deletion_generation:
                raise ContextLineageError(ContextLineageErrorCode.STALE_TRAJECTORY_GENERATION, episode_id)
            updated = replace(
                episode,
                episode_generation=episode.episode_generation + 1,
                ended_at_ms=episode.ended_at_ms or self._now(),
                deletion_generation=deletion_generation,
                delete_tombstone=True,
                events=(),
            )
            episodes[index] = updated
            candidate = replace(snapshot, trajectory_episodes=tuple(episodes))
            self._commit(candidate, fail_at=fail_at, after_boundary="AFTER_TRAJECTORY_TOMBSTONE_PERSISTENCE")
            return updated

    def expire_trajectory(
        self,
        owner_profile: str,
        project_scope: str,
        *,
        now_ms: int,
        fail_at: str | None = None,
    ) -> tuple[str, ...]:
        snapshot = self.snapshot(owner_profile, project_scope)
        expired = tuple(
            episode for episode in snapshot.trajectory_episodes
            if not episode.delete_tombstone and episode.expires_at_ms is not None and episode.expires_at_ms < now_ms
        )
        for episode in expired:
            self.delete_trajectory_episode(
                owner_profile,
                project_scope,
                episode.episode_id,
                expected_episode_generation=episode.episode_generation,
                deletion_generation=max(1, episode.deletion_generation + 1),
                fail_at=fail_at,
            )
        return tuple(episode.episode_id for episode in expired)

    def snapshot(self, owner_profile: str, project_scope: str, *, force: bool = False) -> ContextScopeSnapshotV1:
        with self._lock:
            return self._load(owner_profile, project_scope, force=force)

    def current_item(self, owner_profile: str, project_scope: str, item_id: str) -> ContextLineageItemV1:
        """Latest historical metadata, including stale/deleted states.

        Consumers requiring reusable derived context use observe_current_derived;
        historical inspection never promotes a record to current source truth.
        """
        item = self._items(self.snapshot(owner_profile, project_scope)).get(item_id)
        if item is None:
            raise ContextLineageError(ContextLineageErrorCode.UNKNOWN_ITEM, item_id)
        return item

    def observe_current_derived(self, owner_profile: str, project_scope: str, item_id: str,
            *, transformation_reference: str) -> ContextLineageItemV1:
        """Fresh source and full-ancestry check under this ORIGINAL owner.

        The product supplies its current transform/version reference. No vector,
        summary, checkpoint or cache record can substitute for a source read.
        Historical schema, item hashes and persistence format stay unchanged.
        """
        if (any(type(v) is not str or not 0 < len(v) <= 256 for v in
                (owner_profile, project_scope, item_id, transformation_reference))
                or not transformation_reference.startswith("derivation.v1:")):
            raise ContextLineageError(ContextLineageErrorCode.INTEGRITY_MISMATCH, "derived_observation_input")
        with self._lock:
            snapshot = self._load(owner_profile, project_scope)
            item = self._items(snapshot).get(item_id)
            if item is None:
                raise ContextLineageError(ContextLineageErrorCode.UNKNOWN_ITEM, item_id)
            if (item.record_class not in (ContextRecordClass.LOSSLESS_DERIVED, ContextRecordClass.LOSSY_DERIVED)
                    or item.transformation_kind != transformation_reference):
                raise ContextLineageError(ContextLineageErrorCode.SOURCE_TRUTH_MISMATCH, "derived_transform_version")
            self._validate_current_source_ancestry(snapshot, item)
            if self._load(owner_profile, project_scope) != snapshot:
                raise ContextLineageError(ContextLineageErrorCode.STALE_ITEM_GENERATION, "derived_snapshot_changed")
            # Reobserve source ancestors after the final persisted-snapshot read.
            self._validate_current_source_ancestry(snapshot, item)
            return item

    def metadata_bytes(self, owner_profile: str, project_scope: str) -> int:
        return context_metadata_bytes(self.snapshot(owner_profile, project_scope))

    @staticmethod
    def has_background_polling_model_or_network_activity() -> bool:
        return False


__all__ = [
    "ContextLineageAuthorityV1", "ContextLineageError", "ContextLineageErrorCode",
    "InjectedContextCrash",
]
