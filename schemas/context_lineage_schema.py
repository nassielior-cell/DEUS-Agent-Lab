# SPDX-License-Identifier: MPL-2.0
"""Typed deterministic context-lineage contracts for Task013.

The contracts carry references, hashes, generations, loss truth, and bounded
trajectory metadata.  They never infer semantic importance or mint goal,
permission, effect, cancellation, WorkGraph, session, or completion authority.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, fields, is_dataclass, replace
from enum import Enum
import hashlib
import json
import re
from typing import Any, Mapping


CONTEXT_LINEAGE_SCHEMA_VERSION = "context-lineage/v1"
CONTEXT_ANCHOR_SCHEMA_VERSION = "context-anchor-set/v1"
CONTEXT_RECONSTRUCTION_SCHEMA_VERSION = "context-reconstruction/v1"
CONTEXT_TRAJECTORY_SCHEMA_VERSION = "context-trajectory/v1"
CONTEXT_CONTINUATION_SCHEMA_VERSION = "context-continuation-manifest/v1"
CONTEXT_ANCHOR_REPLACEMENT_SCHEMA_VERSION = "context-anchor-replacement/v1"
CONTEXT_SCOPE_SNAPSHOT_VERSION = "context-scope-snapshot/v1"
ZERO_DIGEST = "0" * 64
_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_CARD = re.compile(r"(?<!\d)\d{13,19}(?!\d)")
_RAW_SECRET = re.compile(
    r"(?i)(?:authorization\s*:\s*bearer\s+|password\s*[=:]|api[_-]?key\s*[=:]|"
    r"access[_-]?token\s*[=:]|refresh[_-]?token\s*[=:]|client[_-]?secret\s*[=:]|"
    r"otp\s*[=:]|set-cookie\s*:|cookie\s*:|private[_-]?message[_-]?body\s*[=:])"
)


class ContextValidationError(ValueError):
    """Raised when a typed context contract is structurally invalid."""


class ContextTier(str, Enum):
    GOAL_AND_ACCEPTANCE = "GOAL_AND_ACCEPTANCE"
    SAFETY_PERMISSION_AND_EFFECT = "SAFETY_PERMISSION_AND_EFFECT"
    ACTIVE_WORK_GRAPH = "ACTIVE_WORK_GRAPH"
    USER_PROJECT_CONTEXT = "USER_PROJECT_CONTEXT"
    RETRIEVED_SOURCES = "RETRIEVED_SOURCES"
    DURABLE_MEMORY = "DURABLE_MEMORY"
    SKILLS_AND_WORKFLOWS = "SKILLS_AND_WORKFLOWS"
    TOOL_SCHEMAS = "TOOL_SCHEMAS"
    CONVERSATION_TRANSCRIPT = "CONVERSATION_TRANSCRIPT"
    EPHEMERAL_SCRATCH = "EPHEMERAL_SCRATCH"


TIER_ORDER = {tier: index for index, tier in enumerate(ContextTier)}


class ContextRecordClass(str, Enum):
    AUTHORITATIVE_SOURCE_REFERENCE = "AUTHORITATIVE_SOURCE_REFERENCE"
    LOSSLESS_DERIVED = "LOSSLESS_DERIVED"
    LOSSY_DERIVED = "LOSSY_DERIVED"
    LOSS_EVENT = "LOSS_EVENT"
    TRAJECTORY_METADATA = "TRAJECTORY_METADATA"


class ContextLossClass(str, Enum):
    LOSSLESS_REFERENCE = "LOSSLESS_REFERENCE"
    LOSSLESS_CANONICALIZATION = "LOSSLESS_CANONICALIZATION"
    DECLARED_SUMMARY = "DECLARED_SUMMARY"
    OMITTED_BY_POLICY = "OMITTED_BY_POLICY"
    EVICTED_BY_BUDGET = "EVICTED_BY_BUDGET"
    CORRUPT_OR_UNAVAILABLE = "CORRUPT_OR_UNAVAILABLE"


class ContextLossAuthorityBasis(str, Enum):
    """States who established loss truth; caller declarations are never source truth."""

    LEGACY_UNATTESTED_CALLER_DECLARATION = "LEGACY_UNATTESTED_CALLER_DECLARATION"
    CALLER_DECLARED_DERIVED_CONTEXT = "CALLER_DECLARED_DERIVED_CONTEXT"
    DERIVED_CONTEXT_POLICY_OBSERVATION = "DERIVED_CONTEXT_POLICY_OBSERVATION"
    AUTHORITATIVE_SOURCE_OBSERVATION = "AUTHORITATIVE_SOURCE_OBSERVATION"


LOSSLESS_CLASSES = frozenset(
    {ContextLossClass.LOSSLESS_REFERENCE, ContextLossClass.LOSSLESS_CANONICALIZATION}
)
PINNED_FORBIDDEN_LOSS_CLASSES = frozenset(
    {
        ContextLossClass.DECLARED_SUMMARY,
        ContextLossClass.OMITTED_BY_POLICY,
        ContextLossClass.EVICTED_BY_BUDGET,
    }
)


class ContextItemState(str, Enum):
    CURRENT = "CURRENT"
    STALE = "STALE"
    INVALIDATED = "INVALIDATED"
    RECONSTRUCTION_REQUIRED = "RECONSTRUCTION_REQUIRED"
    EXPIRED = "EXPIRED"
    DELETED = "DELETED"


class SourceRetentionState(str, Enum):
    CURRENT = "CURRENT"
    EXPIRED = "EXPIRED"
    DELETED = "DELETED"
    CORRUPT = "CORRUPT"
    UNAVAILABLE = "UNAVAILABLE"


class RedactionClass(str, Enum):
    PUBLIC_REFERENCE = "PUBLIC_REFERENCE"
    INTERNAL_REFERENCE = "INTERNAL_REFERENCE"
    SENSITIVE_REFERENCE = "SENSITIVE_REFERENCE"
    SECRET_REFERENCE_ONLY = "SECRET_REFERENCE_ONLY"
    REDACTED_REFERENCE = "REDACTED_REFERENCE"


class AnchorClass(str, Enum):
    CURRENT_GOAL_IDENTITY = "CURRENT_GOAL_IDENTITY"
    ACCEPTANCE_CRITERIA = "ACCEPTANCE_CRITERIA"
    MATERIAL_NON_GOALS = "MATERIAL_NON_GOALS"
    PROMOTED_USER_CORRECTION = "PROMOTED_USER_CORRECTION"
    UNRESOLVED_QUESTION = "UNRESOLVED_QUESTION"
    PENDING_HUMAN_BOUNDARY = "PENDING_HUMAN_BOUNDARY"
    CURRENT_PLAN_REVISION = "CURRENT_PLAN_REVISION"
    CURRENT_WORK_GRAPH = "CURRENT_WORK_GRAPH"
    CURRENT_NODE = "CURRENT_NODE"
    CURRENT_STEP_ATTEMPT = "CURRENT_STEP_ATTEMPT"
    CANCELLATION_GENERATION = "CANCELLATION_GENERATION"
    INVALIDATION_EPOCH = "INVALIDATION_EPOCH"
    PERMISSION_AUTHORIZATION_REFERENCE = "PERMISSION_AUTHORIZATION_REFERENCE"
    PROTECTED_EFFECT_RECEIPT = "PROTECTED_EFFECT_RECEIPT"
    UNRESOLVED_FAILURE_RECOVERY = "UNRESOLVED_FAILURE_RECOVERY"
    OUTPUT_ARTIFACT_DESTINATION = "OUTPUT_ARTIFACT_DESTINATION"
    VERIFIER_CONTRACT = "VERIFIER_CONTRACT"
    EXACT_RESUME_POINT = "EXACT_RESUME_POINT"
    ACTIVE_DECISION_SOURCE = "ACTIVE_DECISION_SOURCE"
    CONTINUITY_CRITICAL_TECHNICAL_REFERENCE = "CONTINUITY_CRITICAL_TECHNICAL_REFERENCE"
    TEACHING_OR_CODING_RESUME_REFERENCE = "TEACHING_OR_CODING_RESUME_REFERENCE"


class DerivedTransformKind(str, Enum):
    LOSSLESS_SLICE = "LOSSLESS_SLICE"
    DECLARED_SUMMARY = "DECLARED_SUMMARY"
    RETRIEVAL_INDEX = "RETRIEVAL_INDEX"
    CHECKPOINT_PROJECTION = "CHECKPOINT_PROJECTION"
    EMBEDDING_REFERENCE = "EMBEDDING_REFERENCE"


class ReconstructionCompleteness(str, Enum):
    COMPLETE = "COMPLETE"
    INCOMPLETE = "INCOMPLETE"
    BLOCKED = "BLOCKED"


class TrajectoryCompletionClass(str, Enum):
    ACTIVE = "ACTIVE"
    VERIFIED_COMPLETE_REFERENCE = "VERIFIED_COMPLETE_REFERENCE"
    FAILED_REFERENCE = "FAILED_REFERENCE"
    CANCELLED_REFERENCE = "CANCELLED_REFERENCE"
    HUMAN_BOUNDARY_REFERENCE = "HUMAN_BOUNDARY_REFERENCE"


class DistillationEligibility(str, Enum):
    FACT_CANDIDATE = "FACT_CANDIDATE"
    PROCEDURE_CANDIDATE = "PROCEDURE_CANDIDATE"
    WORKFLOW_CANDIDATE = "WORKFLOW_CANDIDATE"
    TOOL_GAP = "TOOL_GAP"
    FAILURE_PATTERN = "FAILURE_PATTERN"
    MODEL_LIMIT = "MODEL_LIMIT"
    RESOURCE_PATTERN = "RESOURCE_PATTERN"
    USER_PREFERENCE = "USER_PREFERENCE"


def _integer(value: Any, name: str, *, minimum: int = 0, maximum: int = 9_223_372_036_854_775_807) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ContextValidationError(f"{name}_invalid")
    return value


def _text(value: Any, name: str, *, allow_empty: bool = False, maximum_bytes: int = 4096) -> str:
    if not isinstance(value, str) or (not allow_empty and not value) or "\x00" in value:
        raise ContextValidationError(f"{name}_invalid")
    if len(value.encode("utf-8")) > maximum_bytes:
        raise ContextValidationError(f"{name}_too_large")
    return value


def _identifier(value: Any, name: str) -> str:
    value = _text(value, name, maximum_bytes=256)
    if any(ch.isspace() for ch in value):
        raise ContextValidationError(f"{name}_invalid")
    return value


def _reference(value: Any, name: str, *, allow_empty: bool = False, maximum_bytes: int = 4096) -> str:
    value = _text(value, name, allow_empty=allow_empty, maximum_bytes=maximum_bytes)
    if value and ("\r" in value or "\n" in value):
        raise ContextValidationError(f"{name}_multiline_raw_content_forbidden")
    if value and _RAW_SECRET.search(value) and "secret-ref:" not in value.lower():
        raise ContextValidationError(f"{name}_raw_secret_forbidden")
    if value and _CARD.search(value):
        raise ContextValidationError(f"{name}_raw_payment_data_forbidden")
    return value


def _digest(value: Any, name: str, *, allow_empty: bool = False) -> str:
    if allow_empty and value == "":
        return value
    if not isinstance(value, str) or not _DIGEST.fullmatch(value):
        raise ContextValidationError(f"{name}_invalid")
    return value


def _refs(values: Any, name: str, *, maximum: int, allow_empty: bool = True) -> tuple[str, ...]:
    if not isinstance(values, tuple) or len(values) > maximum or (not allow_empty and not values):
        raise ContextValidationError(f"{name}_invalid")
    normalized = tuple(_reference(value, name) for value in values)
    if len(set(normalized)) != len(normalized):
        raise ContextValidationError(f"{name}_duplicate")
    return normalized


@dataclass(frozen=True, slots=True)
class ContextLimitsV1:
    max_context_items: int = 4096
    max_anchors_per_set: int = 256
    max_parents_per_item: int = 16
    max_lineage_depth: int = 32
    max_lineage_records: int = 8192
    max_loss_records: int = 4096
    max_reconstruction_requested_items: int = 1024
    max_reconstruction_output_items: int = 1024
    max_trajectory_episodes: int = 128
    max_trajectory_events_per_episode: int = 1024
    max_metadata_bytes: int = 16 * 1024 * 1024
    max_reference_bytes: int = 4096
    max_retention_history: int = 8
    max_tombstones: int = 1024
    max_reconstruction_receipts: int = 256
    max_continuation_manifest_references: int = 512

    def __post_init__(self) -> None:
        for field in fields(self):
            _integer(getattr(self, field.name), field.name, minimum=1, maximum=100_000_000)


@dataclass(frozen=True, slots=True)
class ContextSourceDescriptorV1:
    source_id: str
    source_reference: str
    owner_profile: str
    project_scope: str
    source_generation: int
    content_hash: str
    source_class: str
    created_at_ms: int
    updated_at_ms: int
    valid_from_ms: int
    valid_until_ms: int | None
    retention_reference: str
    retention_state: SourceRetentionState
    deletion_generation: int
    deletion_tombstone: bool
    redaction_class: RedactionClass
    privacy_classification_reference: str
    descriptor_version: str = "context-source-descriptor/v1"

    def __post_init__(self) -> None:
        for name in ("source_id", "owner_profile", "project_scope", "source_class"):
            _identifier(getattr(self, name), name)
        for name in (
            "source_reference", "retention_reference", "privacy_classification_reference"
        ):
            _reference(getattr(self, name), name)
        _integer(self.source_generation, "source_generation", minimum=1)
        _digest(self.content_hash, "content_hash")
        for name in ("created_at_ms", "updated_at_ms", "valid_from_ms", "deletion_generation"):
            _integer(getattr(self, name), name)
        if self.valid_until_ms is not None:
            _integer(self.valid_until_ms, "valid_until_ms")
            if self.valid_until_ms < self.valid_from_ms:
                raise ContextValidationError("source_validity_window_invalid")
        object.__setattr__(self, "retention_state", SourceRetentionState(self.retention_state))
        object.__setattr__(self, "redaction_class", RedactionClass(self.redaction_class))
        if self.deletion_tombstone != (self.retention_state is SourceRetentionState.DELETED):
            raise ContextValidationError("source_tombstone_state_mismatch")
        if self.deletion_tombstone and self.deletion_generation < 1:
            raise ContextValidationError("source_deletion_generation_invalid")
        if self.descriptor_version != "context-source-descriptor/v1":
            raise ContextValidationError("source_descriptor_version_invalid")

    def is_current_at(self, now_ms: int) -> bool:
        return (
            self.retention_state is SourceRetentionState.CURRENT
            and not self.deletion_tombstone
            and self.valid_from_ms <= now_ms
            and (self.valid_until_ms is None or now_ms <= self.valid_until_ms)
        )


@dataclass(frozen=True, slots=True)
class ContextParentRefV1:
    context_item_id: str
    item_generation: int
    item_integrity_digest: str
    source_generation: int
    source_hash: str

    def __post_init__(self) -> None:
        _identifier(self.context_item_id, "parent_context_item_id")
        _integer(self.item_generation, "parent_item_generation", minimum=1)
        _digest(self.item_integrity_digest, "parent_item_integrity_digest")
        _integer(self.source_generation, "parent_source_generation")
        _digest(self.source_hash, "parent_source_hash", allow_empty=True)
        if self.source_generation == 0 and self.source_hash:
            raise ContextValidationError("parent_source_binding_invalid")


@dataclass(frozen=True, slots=True)
class ContextLineageItemV1:
    context_item_id: str
    item_revision: int
    item_generation: int
    owner_profile: str
    project_scope: str
    logical_session_id: str
    session_generation: int
    tier: ContextTier
    record_class: ContextRecordClass
    source_id: str
    source_reference: str
    source_generation: int
    source_hash: str
    source_class: str
    created_at_ms: int
    valid_at_ms: int
    expires_at_ms: int | None
    retention_reference: str
    redaction_class: RedactionClass
    transformation_kind: str
    parent_refs: tuple[ContextParentRefV1, ...]
    loss_class: ContextLossClass | None
    compression_reference: str
    retrieval_query_reference: str
    rank_reference: str
    used_by_goal_id: str
    used_by_work_graph_id: str
    used_by_node_id: str
    used_by_step_attempt_id: str
    observed_cancellation_generation: int
    observed_invalidation_epoch: int
    reconstruction_pointer: str
    pinned_anchor_class: AnchorClass | None
    state: ContextItemState
    deletion_generation: int
    limitations: tuple[str, ...]
    lineage_depth: int
    integrity_digest: str = ZERO_DIGEST
    schema_version: str = CONTEXT_LINEAGE_SCHEMA_VERSION

    def __post_init__(self) -> None:
        for name in ("context_item_id", "owner_profile", "project_scope", "logical_session_id"):
            _identifier(getattr(self, name), name)
        for name in ("item_revision", "item_generation"):
            _integer(getattr(self, name), name, minimum=1)
        _integer(self.session_generation, "session_generation")
        object.__setattr__(self, "tier", ContextTier(self.tier))
        object.__setattr__(self, "record_class", ContextRecordClass(self.record_class))
        object.__setattr__(self, "redaction_class", RedactionClass(self.redaction_class))
        object.__setattr__(self, "state", ContextItemState(self.state))
        if self.loss_class is not None:
            object.__setattr__(self, "loss_class", ContextLossClass(self.loss_class))
        if self.pinned_anchor_class is not None:
            object.__setattr__(self, "pinned_anchor_class", AnchorClass(self.pinned_anchor_class))
        for name in (
            "source_reference", "retention_reference", "transformation_kind",
            "compression_reference", "retrieval_query_reference", "rank_reference",
            "used_by_goal_id", "used_by_work_graph_id", "used_by_node_id",
            "used_by_step_attempt_id", "reconstruction_pointer",
        ):
            _reference(getattr(self, name), name, allow_empty=True)
        _reference(self.source_id, "source_id", allow_empty=True, maximum_bytes=256)
        _reference(self.source_class, "source_class", allow_empty=True, maximum_bytes=256)
        _integer(self.source_generation, "source_generation")
        _digest(self.source_hash, "source_hash", allow_empty=True)
        for name in (
            "created_at_ms", "valid_at_ms", "deletion_generation", "lineage_depth",
            "observed_cancellation_generation", "observed_invalidation_epoch",
        ):
            _integer(getattr(self, name), name)
        if self.expires_at_ms is not None:
            _integer(self.expires_at_ms, "expires_at_ms")
        if not isinstance(self.parent_refs, tuple) or len(self.parent_refs) > 16:
            raise ContextValidationError("parent_refs_invalid")
        parent_ids = tuple(parent.context_item_id for parent in self.parent_refs)
        if len(set(parent_ids)) != len(parent_ids) or parent_ids != tuple(sorted(parent_ids)):
            raise ContextValidationError("parent_refs_must_be_unique_and_sorted")
        _refs(self.limitations, "limitations", maximum=64)
        if self.record_class is ContextRecordClass.AUTHORITATIVE_SOURCE_REFERENCE:
            if not self.source_id or not self.source_reference or self.source_generation < 1 or not self.source_hash or not self.source_class or self.parent_refs:
                raise ContextValidationError("authoritative_source_binding_invalid")
            if self.loss_class is not None or self.lineage_depth != 0:
                raise ContextValidationError("authoritative_lineage_shape_invalid")
        else:
            if self.record_class in (ContextRecordClass.LOSSLESS_DERIVED, ContextRecordClass.LOSSY_DERIVED) and not self.parent_refs:
                raise ContextValidationError("derived_item_orphan")
            if self.source_id or self.source_reference or self.source_generation or self.source_hash or self.source_class:
                raise ContextValidationError("derived_item_cannot_claim_authoritative_source")
        if self.record_class is ContextRecordClass.LOSSLESS_DERIVED and self.loss_class not in LOSSLESS_CLASSES:
            raise ContextValidationError("lossless_derived_loss_class_invalid")
        if self.record_class is ContextRecordClass.LOSSY_DERIVED:
            if self.loss_class is not ContextLossClass.DECLARED_SUMMARY or not self.compression_reference:
                raise ContextValidationError("declared_summary_binding_invalid")
            if self.pinned_anchor_class is not None:
                raise ContextValidationError("lossy_item_cannot_be_pinned_anchor")
        if self.record_class is ContextRecordClass.LOSS_EVENT and self.loss_class is None:
            raise ContextValidationError("loss_event_class_required")
        if self.pinned_anchor_class is not None and self.loss_class in PINNED_FORBIDDEN_LOSS_CLASSES:
            raise ContextValidationError("pinned_anchor_lossy_replacement_forbidden")
        if self.deletion_generation > 0 and self.state is not ContextItemState.DELETED:
            raise ContextValidationError("item_deletion_state_invalid")
        if self.schema_version != CONTEXT_LINEAGE_SCHEMA_VERSION:
            raise ContextValidationError("context_lineage_schema_version_invalid")
        _digest(self.integrity_digest, "integrity_digest")

    def computed_digest(self) -> str:
        return context_digest(replace(self, integrity_digest=ZERO_DIGEST))

    def integrity_valid(self) -> bool:
        return self.integrity_digest != ZERO_DIGEST and self.integrity_digest == self.computed_digest()


@dataclass(frozen=True, slots=True)
class PinnedContextAnchorV1:
    anchor_id: str
    anchor_class: AnchorClass
    context_item_id: str
    item_generation: int
    item_integrity_digest: str
    source_hash: str

    def __post_init__(self) -> None:
        _identifier(self.anchor_id, "anchor_id")
        object.__setattr__(self, "anchor_class", AnchorClass(self.anchor_class))
        _identifier(self.context_item_id, "anchor_context_item_id")
        _integer(self.item_generation, "anchor_item_generation", minimum=1)
        _digest(self.item_integrity_digest, "anchor_item_integrity_digest")
        _digest(self.source_hash, "anchor_source_hash", allow_empty=True)


@dataclass(frozen=True, slots=True)
class ContextAnchorSetV1:
    anchor_set_id: str
    anchor_set_generation: int
    owner_profile: str
    project_scope: str
    logical_conversation_session_id: str
    session_generation: int
    goal_id: str
    goal_revision: int
    work_graph_id: str
    work_graph_generation: int
    node_id: str
    step_attempt_id: str
    cancellation_generation: int
    invalidation_epoch: int
    context_epoch_reference: str
    exact_resume_reference: str
    anchors: tuple[PinnedContextAnchorV1, ...]
    created_at_ms: int
    updated_at_ms: int
    integrity_digest: str = ZERO_DIGEST
    schema_version: str = CONTEXT_ANCHOR_SCHEMA_VERSION

    def __post_init__(self) -> None:
        for name in (
            "anchor_set_id", "owner_profile", "project_scope", "logical_conversation_session_id",
            "goal_id", "work_graph_id", "node_id", "step_attempt_id",
        ):
            _identifier(getattr(self, name), name)
        for name in (
            "anchor_set_generation", "goal_revision", "cancellation_generation",
            "invalidation_epoch", "created_at_ms", "updated_at_ms",
        ):
            _integer(getattr(self, name), name, minimum=1 if name in ("anchor_set_generation", "goal_revision") else 0)
        _integer(self.session_generation, "session_generation")
        _integer(self.work_graph_generation, "work_graph_generation")
        _reference(self.context_epoch_reference, "context_epoch_reference")
        _reference(self.exact_resume_reference, "exact_resume_reference")
        if not isinstance(self.anchors, tuple) or not self.anchors or len(self.anchors) > 256:
            raise ContextValidationError("anchors_invalid")
        anchor_ids = tuple(anchor.anchor_id for anchor in self.anchors)
        if anchor_ids != tuple(sorted(anchor_ids)) or len(set(anchor_ids)) != len(anchor_ids):
            raise ContextValidationError("anchors_must_be_unique_and_sorted")
        if self.schema_version != CONTEXT_ANCHOR_SCHEMA_VERSION:
            raise ContextValidationError("context_anchor_schema_version_invalid")
        _digest(self.integrity_digest, "anchor_set_integrity_digest")

    def computed_digest(self) -> str:
        return context_digest(replace(self, integrity_digest=ZERO_DIGEST))

    def integrity_valid(self) -> bool:
        return self.integrity_digest != ZERO_DIGEST and self.integrity_digest == self.computed_digest()


@dataclass(frozen=True, slots=True)
class ContextAnchorReplacementV1:
    """Sealed one-for-one lossless successor binding for a pinned anchor."""

    replacement_id: str
    anchor_set_id: str
    old_anchor_id: str
    old_context_item_id: str
    old_item_generation: int
    old_item_integrity_digest: str
    anchor_class: AnchorClass
    new_anchor_id: str
    new_context_item_id: str
    new_item_generation: int
    new_item_integrity_digest: str
    owner_profile: str
    project_scope: str
    logical_session_id: str
    session_generation: int
    transition_generation: int
    successor_anchor_set_generation: int
    successor_anchor_set_integrity_digest: str
    integrity_digest: str = ZERO_DIGEST
    schema_version: str = CONTEXT_ANCHOR_REPLACEMENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        for name in (
            "replacement_id", "anchor_set_id", "old_anchor_id", "old_context_item_id",
            "new_anchor_id", "new_context_item_id", "owner_profile", "project_scope",
            "logical_session_id",
        ):
            _identifier(getattr(self, name), name)
        for name in (
            "old_item_generation", "new_item_generation", "transition_generation",
            "successor_anchor_set_generation",
        ):
            _integer(getattr(self, name), name, minimum=1)
        _integer(self.session_generation, "replacement_session_generation")
        object.__setattr__(self, "anchor_class", AnchorClass(self.anchor_class))
        for name in (
            "old_item_integrity_digest", "new_item_integrity_digest",
            "successor_anchor_set_integrity_digest", "integrity_digest",
        ):
            _digest(getattr(self, name), name)
        if self.schema_version != CONTEXT_ANCHOR_REPLACEMENT_SCHEMA_VERSION:
            raise ContextValidationError("anchor_replacement_schema_invalid")

    def computed_digest(self) -> str:
        return context_digest(replace(self, integrity_digest=ZERO_DIGEST))

    def integrity_valid(self) -> bool:
        return self.integrity_digest != ZERO_DIGEST and self.integrity_digest == self.computed_digest()


@dataclass(frozen=True, slots=True)
class ContextLossRecordV1:
    loss_record_id: str
    owner_profile: str
    project_scope: str
    affected_item_ids: tuple[str, ...]
    source_id: str
    source_reference: str
    loss_class: ContextLossClass
    reason_reference: str
    occurred_at_ms: int
    reconstructable: bool
    pinned: bool
    deletion_generation: int
    tombstone: bool
    authority_basis: ContextLossAuthorityBasis = ContextLossAuthorityBasis.LEGACY_UNATTESTED_CALLER_DECLARATION
    integrity_digest: str = ZERO_DIGEST

    def __post_init__(self) -> None:
        for name in ("loss_record_id", "owner_profile", "project_scope"):
            _identifier(getattr(self, name), name)
        _refs(self.affected_item_ids, "affected_item_ids", maximum=4096, allow_empty=False)
        if self.affected_item_ids != tuple(sorted(self.affected_item_ids)):
            raise ContextValidationError("affected_item_ids_not_sorted")
        _reference(self.source_id, "loss_source_id", allow_empty=True, maximum_bytes=256)
        _reference(self.source_reference, "loss_source_reference", allow_empty=True)
        object.__setattr__(self, "loss_class", ContextLossClass(self.loss_class))
        object.__setattr__(self, "authority_basis", ContextLossAuthorityBasis(self.authority_basis))
        _reference(self.reason_reference, "reason_reference")
        _integer(self.occurred_at_ms, "occurred_at_ms")
        _integer(self.deletion_generation, "loss_deletion_generation")
        if self.tombstone != (self.deletion_generation > 0):
            raise ContextValidationError("loss_tombstone_generation_mismatch")
        if self.pinned and self.loss_class in PINNED_FORBIDDEN_LOSS_CLASSES:
            raise ContextValidationError("pinned_anchor_loss_forbidden")
        if self.authority_basis is ContextLossAuthorityBasis.AUTHORITATIVE_SOURCE_OBSERVATION:
            if self.loss_class is not ContextLossClass.CORRUPT_OR_UNAVAILABLE or not self.source_id:
                raise ContextValidationError("authoritative_source_loss_shape_invalid")
        _digest(self.integrity_digest, "loss_integrity_digest")

    def computed_digest(self) -> str:
        if self.authority_basis is ContextLossAuthorityBasis.LEGACY_UNATTESTED_CALLER_DECLARATION:
            legacy = {
                field.name: (ZERO_DIGEST if field.name == "integrity_digest" else getattr(self, field.name))
                for field in fields(self)
                if field.name != "authority_basis"
            }
            return context_digest(legacy)
        return context_digest(replace(self, integrity_digest=ZERO_DIGEST))

    def integrity_valid(self) -> bool:
        return self.integrity_digest != ZERO_DIGEST and self.integrity_digest == self.computed_digest()


@dataclass(frozen=True, slots=True)
class ContextSourceTombstoneV1:
    source_id: str
    owner_profile: str
    project_scope: str
    deletion_generation: int
    last_source_generation: int
    last_source_hash: str
    recorded_at_ms: int
    integrity_digest: str = ZERO_DIGEST

    def __post_init__(self) -> None:
        for name in ("source_id", "owner_profile", "project_scope"):
            _identifier(getattr(self, name), name)
        _integer(self.deletion_generation, "deletion_generation", minimum=1)
        _integer(self.last_source_generation, "last_source_generation", minimum=1)
        _digest(self.last_source_hash, "last_source_hash")
        _integer(self.recorded_at_ms, "recorded_at_ms")
        _digest(self.integrity_digest, "tombstone_integrity_digest")

    def computed_digest(self) -> str:
        return context_digest(replace(self, integrity_digest=ZERO_DIGEST))

    def integrity_valid(self) -> bool:
        return self.integrity_digest != ZERO_DIGEST and self.integrity_digest == self.computed_digest()


@dataclass(frozen=True, slots=True)
class ContextReconstructionRequestV1:
    request_id: str
    owner_profile: str
    project_scope: str
    anchor_set_id: str
    expected_anchor_set_generation: int
    requested_item_ids: tuple[str, ...]
    max_output_items: int
    max_metadata_bytes: int
    expected_reconstruction_generation: int
    exact_resume_reference: str
    requested_at_ms: int
    schema_version: str = CONTEXT_RECONSTRUCTION_SCHEMA_VERSION

    def __post_init__(self) -> None:
        for name in ("request_id", "owner_profile", "project_scope", "anchor_set_id"):
            _identifier(getattr(self, name), name)
        _integer(self.expected_anchor_set_generation, "expected_anchor_set_generation", minimum=1)
        _refs(self.requested_item_ids, "requested_item_ids", maximum=1024)
        if self.requested_item_ids != tuple(sorted(self.requested_item_ids)):
            raise ContextValidationError("requested_item_ids_not_sorted")
        _integer(self.max_output_items, "max_output_items", minimum=1)
        _integer(self.max_metadata_bytes, "max_metadata_bytes", minimum=1)
        _integer(self.expected_reconstruction_generation, "expected_reconstruction_generation")
        _reference(self.exact_resume_reference, "reconstruction_exact_resume_reference")
        _integer(self.requested_at_ms, "requested_at_ms")
        if self.schema_version != CONTEXT_RECONSTRUCTION_SCHEMA_VERSION:
            raise ContextValidationError("reconstruction_request_schema_invalid")


@dataclass(frozen=True, slots=True)
class ContextManifestItemRefV1:
    context_item_id: str
    item_generation: int
    item_integrity_digest: str
    tier: ContextTier
    record_class: ContextRecordClass
    source_reference: str
    source_generation: int
    source_hash: str
    supplemental: bool

    def __post_init__(self) -> None:
        _identifier(self.context_item_id, "manifest_context_item_id")
        _integer(self.item_generation, "manifest_item_generation", minimum=1)
        _digest(self.item_integrity_digest, "manifest_item_integrity_digest")
        object.__setattr__(self, "tier", ContextTier(self.tier))
        object.__setattr__(self, "record_class", ContextRecordClass(self.record_class))
        _reference(self.source_reference, "manifest_source_reference", allow_empty=True)
        _integer(self.source_generation, "manifest_source_generation")
        _digest(self.source_hash, "manifest_source_hash", allow_empty=True)
        if self.record_class is ContextRecordClass.AUTHORITATIVE_SOURCE_REFERENCE and not self.source_reference:
            raise ContextValidationError("authoritative_manifest_reference_missing")
        if self.supplemental and self.record_class is ContextRecordClass.AUTHORITATIVE_SOURCE_REFERENCE:
            raise ContextValidationError("authoritative_manifest_item_cannot_be_supplemental")


@dataclass(frozen=True, slots=True)
class ContextReconstructionManifestV1:
    manifest_id: str
    request_id: str
    owner_profile: str
    project_scope: str
    anchor_set_id: str
    anchor_set_generation: int
    reconstruction_generation: int
    ordered_items: tuple[ContextManifestItemRefV1, ...]
    pinned_anchor_ids: tuple[str, ...]
    explicit_loss_record_ids: tuple[str, ...]
    missing_item_ids: tuple[str, ...]
    invalid_item_ids: tuple[str, ...]
    completeness: ReconstructionCompleteness
    metadata_bytes: int
    exact_resume_reference: str
    integrity_digest: str = ZERO_DIGEST
    schema_version: str = CONTEXT_RECONSTRUCTION_SCHEMA_VERSION

    def __post_init__(self) -> None:
        for name in ("manifest_id", "request_id", "owner_profile", "project_scope", "anchor_set_id"):
            _identifier(getattr(self, name), name)
        for name in ("anchor_set_generation", "reconstruction_generation"):
            _integer(getattr(self, name), name, minimum=1)
        if not isinstance(self.ordered_items, tuple):
            raise ContextValidationError("ordered_items_invalid")
        for name in ("pinned_anchor_ids", "explicit_loss_record_ids", "missing_item_ids", "invalid_item_ids"):
            values = getattr(self, name)
            _refs(values, name, maximum=4096)
            if values != tuple(sorted(values)):
                raise ContextValidationError(f"{name}_not_sorted")
        object.__setattr__(self, "completeness", ReconstructionCompleteness(self.completeness))
        _integer(self.metadata_bytes, "manifest_metadata_bytes")
        _reference(self.exact_resume_reference, "manifest_exact_resume_reference")
        if self.schema_version != CONTEXT_RECONSTRUCTION_SCHEMA_VERSION:
            raise ContextValidationError("reconstruction_manifest_schema_invalid")
        _digest(self.integrity_digest, "manifest_integrity_digest")

    def computed_digest(self) -> str:
        return context_digest(replace(self, integrity_digest=ZERO_DIGEST))

    def integrity_valid(self) -> bool:
        return self.integrity_digest != ZERO_DIGEST and self.integrity_digest == self.computed_digest()


@dataclass(frozen=True, slots=True)
class ContextReconstructionReceiptV1:
    receipt_id: str
    request_id: str
    manifest_id: str
    anchor_set_id: str
    anchor_set_generation: int
    owner_profile: str
    project_scope: str
    logical_session_id: str
    session_generation: int
    goal_id: str
    work_graph_id: str
    source_set_digest: str
    lineage_set_digest: str
    loss_set_digest: str
    reconstructed_item_ids: tuple[str, ...]
    missing_item_ids: tuple[str, ...]
    invalid_item_ids: tuple[str, ...]
    completeness: ReconstructionCompleteness
    budget_items: int
    budget_bytes: int
    used_bytes: int
    exact_resume_reference: str
    receipt_generation: int
    recorded_at_ms: int
    authority_claims_minted: bool = False
    reconstruction_basis_digest: str = ZERO_DIGEST
    integrity_digest: str = ZERO_DIGEST
    schema_version: str = CONTEXT_RECONSTRUCTION_SCHEMA_VERSION

    def __post_init__(self) -> None:
        for name in (
            "receipt_id", "request_id", "manifest_id", "anchor_set_id", "owner_profile",
            "project_scope", "logical_session_id", "goal_id", "work_graph_id",
        ):
            _identifier(getattr(self, name), name)
        for name in ("anchor_set_generation", "receipt_generation"):
            _integer(getattr(self, name), name, minimum=1)
        _integer(self.session_generation, "receipt_session_generation")
        for name in ("source_set_digest", "lineage_set_digest", "loss_set_digest"):
            _digest(getattr(self, name), name)
        for name in ("reconstructed_item_ids", "missing_item_ids", "invalid_item_ids"):
            values = getattr(self, name)
            _refs(values, name, maximum=4096)
            if values != tuple(sorted(values)):
                raise ContextValidationError(f"{name}_not_sorted")
        object.__setattr__(self, "completeness", ReconstructionCompleteness(self.completeness))
        for name in ("budget_items", "budget_bytes", "used_bytes", "recorded_at_ms"):
            _integer(getattr(self, name), name)
        _reference(self.exact_resume_reference, "receipt_exact_resume_reference")
        if self.authority_claims_minted:
            raise ContextValidationError("reconstruction_receipt_cannot_mint_authority")
        _digest(self.reconstruction_basis_digest, "reconstruction_basis_digest")
        if self.schema_version != CONTEXT_RECONSTRUCTION_SCHEMA_VERSION:
            raise ContextValidationError("reconstruction_receipt_schema_invalid")
        _digest(self.integrity_digest, "receipt_integrity_digest")

    def computed_digest(self) -> str:
        if self.reconstruction_basis_digest == ZERO_DIGEST:
            legacy = {
                field.name: (ZERO_DIGEST if field.name == "integrity_digest" else getattr(self, field.name))
                for field in fields(self)
                if field.name != "reconstruction_basis_digest"
            }
            return context_digest(legacy)
        return context_digest(replace(self, integrity_digest=ZERO_DIGEST))

    def integrity_valid(self) -> bool:
        return self.integrity_digest != ZERO_DIGEST and self.integrity_digest == self.computed_digest()


@dataclass(frozen=True, slots=True)
class ContextContinuationManifestV1:
    continuation_manifest_id: str
    owner_profile: str
    project_scope: str
    logical_session_id: str
    session_generation: int
    model_session_generation_reference: str
    context_epoch_reference: str
    goal_id: str
    goal_revision: int
    work_graph_id: str
    work_graph_generation: int
    node_id: str
    step_attempt_id: str
    cancellation_generation: int
    invalidation_epoch: int
    exact_resume_reference: str
    anchor_set_id: str
    anchor_set_generation: int
    pinned_anchor_ids: tuple[str, ...]
    authoritative_item_ids: tuple[str, ...]
    supplemental_item_ids: tuple[str, ...]
    explicit_loss_record_ids: tuple[str, ...]
    reconstruction_receipt_id: str
    reconstruction_receipt_digest: str
    created_at_ms: int
    authority_claims_minted: bool = False
    raw_transcript_copied: bool = False
    integrity_digest: str = ZERO_DIGEST
    schema_version: str = CONTEXT_CONTINUATION_SCHEMA_VERSION

    def __post_init__(self) -> None:
        for name in (
            "continuation_manifest_id", "owner_profile", "project_scope", "logical_session_id",
            "goal_id", "work_graph_id", "node_id", "step_attempt_id", "anchor_set_id",
            "reconstruction_receipt_id",
        ):
            _identifier(getattr(self, name), name)
        for name in ("model_session_generation_reference", "context_epoch_reference", "exact_resume_reference"):
            _reference(getattr(self, name), name)
        for name in (
            "session_generation", "work_graph_generation", "cancellation_generation",
            "invalidation_epoch", "created_at_ms",
        ):
            _integer(getattr(self, name), name)
        for name in ("goal_revision", "anchor_set_generation"):
            _integer(getattr(self, name), name, minimum=1)
        for name in (
            "pinned_anchor_ids", "authoritative_item_ids", "supplemental_item_ids",
            "explicit_loss_record_ids",
        ):
            values = getattr(self, name)
            _refs(values, name, maximum=4096, allow_empty=name != "pinned_anchor_ids")
            if values != tuple(sorted(values)):
                raise ContextValidationError(f"{name}_not_sorted")
        _digest(self.reconstruction_receipt_digest, "reconstruction_receipt_digest")
        if self.authority_claims_minted or self.raw_transcript_copied:
            raise ContextValidationError("continuation_manifest_authority_or_raw_copy_forbidden")
        if self.schema_version != CONTEXT_CONTINUATION_SCHEMA_VERSION:
            raise ContextValidationError("continuation_manifest_schema_invalid")
        _digest(self.integrity_digest, "continuation_manifest_integrity_digest")

    def computed_digest(self) -> str:
        return context_digest(replace(self, integrity_digest=ZERO_DIGEST))

    def integrity_valid(self) -> bool:
        return self.integrity_digest != ZERO_DIGEST and self.integrity_digest == self.computed_digest()


@dataclass(frozen=True, slots=True)
class ContextTrajectoryEventV1:
    event_id: str
    episode_id: str
    event_generation: int
    occurred_at_ms: int
    redacted_observation_references: tuple[str, ...]
    action_references: tuple[str, ...]
    wait_retry_recovery_references: tuple[str, ...]
    authorization_effect_receipt_references: tuple[str, ...]
    output_hashes: tuple[str, ...]
    verifier_result_references: tuple[str, ...]
    resource_metric_references: tuple[str, ...]
    context_lineage_item_ids: tuple[str, ...]
    completion_classification: TrajectoryCompletionClass
    failure_classification_reference: str
    distillation_eligibility: tuple[DistillationEligibility, ...]
    metadata_bytes: int
    schema_version: str = CONTEXT_TRAJECTORY_SCHEMA_VERSION

    def __post_init__(self) -> None:
        _identifier(self.event_id, "trajectory_event_id")
        _identifier(self.episode_id, "trajectory_episode_id")
        _integer(self.event_generation, "trajectory_event_generation", minimum=1)
        _integer(self.occurred_at_ms, "trajectory_occurred_at_ms")
        for name in (
            "redacted_observation_references", "action_references",
            "wait_retry_recovery_references", "authorization_effect_receipt_references",
            "verifier_result_references", "resource_metric_references", "context_lineage_item_ids",
        ):
            _refs(getattr(self, name), name, maximum=256)
        if any(not value.startswith("observation-ref:redacted") for value in self.redacted_observation_references):
            raise ContextValidationError("trajectory_raw_observation_forbidden")
        if not isinstance(self.output_hashes, tuple) or len(self.output_hashes) > 256:
            raise ContextValidationError("trajectory_output_hashes_invalid")
        for value in self.output_hashes:
            _digest(value, "trajectory_output_hash")
        object.__setattr__(self, "completion_classification", TrajectoryCompletionClass(self.completion_classification))
        _reference(self.failure_classification_reference, "failure_classification_reference", allow_empty=True)
        if not isinstance(self.distillation_eligibility, tuple) or len(self.distillation_eligibility) > 16:
            raise ContextValidationError("distillation_eligibility_invalid")
        labels = tuple(DistillationEligibility(value) for value in self.distillation_eligibility)
        if len(set(labels)) != len(labels):
            raise ContextValidationError("distillation_eligibility_duplicate")
        object.__setattr__(self, "distillation_eligibility", labels)
        _integer(self.metadata_bytes, "trajectory_metadata_bytes", minimum=1)
        if self.schema_version != CONTEXT_TRAJECTORY_SCHEMA_VERSION:
            raise ContextValidationError("trajectory_event_schema_invalid")


@dataclass(frozen=True, slots=True)
class ContextTrajectoryEpisodeV1:
    episode_id: str
    episode_generation: int
    owner_profile: str
    project_scope: str
    goal_id: str
    work_graph_id: str
    logical_session_id: str
    started_at_ms: int
    ended_at_ms: int | None
    environment_reference: str
    model_version_reference: str
    tool_version_references: tuple[str, ...]
    extension_version_references: tuple[str, ...]
    retention_reference: str
    expires_at_ms: int | None
    deletion_generation: int
    delete_tombstone: bool
    events: tuple[ContextTrajectoryEventV1, ...]
    schema_version: str = CONTEXT_TRAJECTORY_SCHEMA_VERSION

    def __post_init__(self) -> None:
        for name in ("episode_id", "owner_profile", "project_scope", "goal_id", "work_graph_id", "logical_session_id"):
            _identifier(getattr(self, name), name)
        _integer(self.episode_generation, "episode_generation", minimum=1)
        _integer(self.started_at_ms, "episode_started_at_ms")
        if self.ended_at_ms is not None:
            _integer(self.ended_at_ms, "episode_ended_at_ms")
            if self.ended_at_ms < self.started_at_ms:
                raise ContextValidationError("trajectory_episode_time_invalid")
        for name in ("environment_reference", "model_version_reference", "retention_reference"):
            _reference(getattr(self, name), name, allow_empty=name == "model_version_reference")
        _refs(self.tool_version_references, "tool_version_references", maximum=128)
        _refs(self.extension_version_references, "extension_version_references", maximum=128)
        if self.expires_at_ms is not None:
            _integer(self.expires_at_ms, "episode_expires_at_ms")
        _integer(self.deletion_generation, "episode_deletion_generation")
        if self.delete_tombstone != (self.deletion_generation > 0):
            raise ContextValidationError("episode_tombstone_generation_mismatch")
        if not isinstance(self.events, tuple) or len(self.events) > 1024:
            raise ContextValidationError("trajectory_events_invalid")
        event_ids = tuple(event.event_id for event in self.events)
        if len(set(event_ids)) != len(event_ids):
            raise ContextValidationError("trajectory_event_duplicate")
        if any(event.episode_id != self.episode_id for event in self.events):
            raise ContextValidationError("trajectory_event_episode_mismatch")
        if self.schema_version != CONTEXT_TRAJECTORY_SCHEMA_VERSION:
            raise ContextValidationError("trajectory_episode_schema_invalid")


@dataclass(frozen=True, slots=True)
class ContextScopeSnapshotV1:
    owner_profile: str
    project_scope: str
    storage_generation: int
    lineage_items: tuple[ContextLineageItemV1, ...]
    anchor_sets: tuple[ContextAnchorSetV1, ...]
    loss_records: tuple[ContextLossRecordV1, ...]
    source_tombstones: tuple[ContextSourceTombstoneV1, ...]
    reconstruction_manifests: tuple[ContextReconstructionManifestV1, ...]
    reconstruction_receipts: tuple[ContextReconstructionReceiptV1, ...]
    continuation_manifests: tuple[ContextContinuationManifestV1, ...]
    trajectory_episodes: tuple[ContextTrajectoryEpisodeV1, ...]
    anchor_replacements: tuple[ContextAnchorReplacementV1, ...] = ()
    snapshot_version: str = CONTEXT_SCOPE_SNAPSHOT_VERSION

    def __post_init__(self) -> None:
        _identifier(self.owner_profile, "snapshot_owner_profile")
        _identifier(self.project_scope, "snapshot_project_scope")
        _integer(self.storage_generation, "snapshot_storage_generation")
        for name in (
            "lineage_items", "anchor_sets", "loss_records", "source_tombstones",
            "reconstruction_manifests", "reconstruction_receipts", "continuation_manifests",
            "trajectory_episodes", "anchor_replacements",
        ):
            if not isinstance(getattr(self, name), tuple):
                raise ContextValidationError(f"snapshot_{name}_invalid")
        if self.snapshot_version != CONTEXT_SCOPE_SNAPSHOT_VERSION:
            raise ContextValidationError("context_scope_snapshot_version_invalid")


def _primitive(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value):
        return {key: _primitive(item) for key, item in asdict(value).items()}
    if isinstance(value, Mapping):
        return {str(key): _primitive(item) for key, item in sorted(value.items(), key=lambda row: str(row[0]))}
    if isinstance(value, (tuple, list)):
        return [_primitive(item) for item in value]
    return value


def canonical_context_json(value: Any) -> str:
    return json.dumps(_primitive(value), sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def context_digest(value: Any) -> str:
    return hashlib.sha256(canonical_context_json(value).encode("utf-8")).hexdigest()


def seal_context_item(item: ContextLineageItemV1) -> ContextLineageItemV1:
    return replace(item, integrity_digest=item.computed_digest())


def seal_anchor_set(anchor_set: ContextAnchorSetV1) -> ContextAnchorSetV1:
    return replace(anchor_set, integrity_digest=anchor_set.computed_digest())


def seal_anchor_replacement(replacement_record: ContextAnchorReplacementV1) -> ContextAnchorReplacementV1:
    return replace(replacement_record, integrity_digest=replacement_record.computed_digest())


def seal_loss_record(record: ContextLossRecordV1) -> ContextLossRecordV1:
    return replace(record, integrity_digest=record.computed_digest())


def seal_source_tombstone(record: ContextSourceTombstoneV1) -> ContextSourceTombstoneV1:
    return replace(record, integrity_digest=record.computed_digest())


def seal_reconstruction_manifest(record: ContextReconstructionManifestV1) -> ContextReconstructionManifestV1:
    return replace(record, integrity_digest=record.computed_digest())


def seal_reconstruction_receipt(record: ContextReconstructionReceiptV1) -> ContextReconstructionReceiptV1:
    return replace(record, integrity_digest=record.computed_digest())


def seal_continuation_manifest(record: ContextContinuationManifestV1) -> ContextContinuationManifestV1:
    return replace(record, integrity_digest=record.computed_digest())


def _parents(rows: list[Mapping[str, Any]]) -> tuple[ContextParentRefV1, ...]:
    return tuple(ContextParentRefV1(**row) for row in rows)


def _item(row: Mapping[str, Any]) -> ContextLineageItemV1:
    data = dict(row)
    data["parent_refs"] = _parents(data.get("parent_refs", []))
    data["limitations"] = tuple(data.get("limitations", []))
    return ContextLineageItemV1(**data)


def _anchor_set(row: Mapping[str, Any]) -> ContextAnchorSetV1:
    data = dict(row)
    data["anchors"] = tuple(PinnedContextAnchorV1(**item) for item in data.get("anchors", []))
    return ContextAnchorSetV1(**data)


def _anchor_replacement(row: Mapping[str, Any]) -> ContextAnchorReplacementV1:
    return ContextAnchorReplacementV1(**dict(row))


def _loss(row: Mapping[str, Any]) -> ContextLossRecordV1:
    data = dict(row)
    data["affected_item_ids"] = tuple(data.get("affected_item_ids", []))
    return ContextLossRecordV1(**data)


def _manifest(row: Mapping[str, Any]) -> ContextReconstructionManifestV1:
    data = dict(row)
    data["ordered_items"] = tuple(ContextManifestItemRefV1(**item) for item in data.get("ordered_items", []))
    for name in ("pinned_anchor_ids", "explicit_loss_record_ids", "missing_item_ids", "invalid_item_ids"):
        data[name] = tuple(data.get(name, []))
    return ContextReconstructionManifestV1(**data)


def _receipt(row: Mapping[str, Any]) -> ContextReconstructionReceiptV1:
    data = dict(row)
    for name in ("reconstructed_item_ids", "missing_item_ids", "invalid_item_ids"):
        data[name] = tuple(data.get(name, []))
    return ContextReconstructionReceiptV1(**data)


def _continuation(row: Mapping[str, Any]) -> ContextContinuationManifestV1:
    data = dict(row)
    for name in ("pinned_anchor_ids", "authoritative_item_ids", "supplemental_item_ids", "explicit_loss_record_ids"):
        data[name] = tuple(data.get(name, []))
    return ContextContinuationManifestV1(**data)


def _event(row: Mapping[str, Any]) -> ContextTrajectoryEventV1:
    data = dict(row)
    for name in (
        "redacted_observation_references", "action_references", "wait_retry_recovery_references",
        "authorization_effect_receipt_references", "output_hashes", "verifier_result_references",
        "resource_metric_references", "context_lineage_item_ids", "distillation_eligibility",
    ):
        data[name] = tuple(data.get(name, []))
    return ContextTrajectoryEventV1(**data)


def _episode(row: Mapping[str, Any]) -> ContextTrajectoryEpisodeV1:
    data = dict(row)
    data["tool_version_references"] = tuple(data.get("tool_version_references", []))
    data["extension_version_references"] = tuple(data.get("extension_version_references", []))
    data["events"] = tuple(_event(item) for item in data.get("events", []))
    return ContextTrajectoryEpisodeV1(**data)


def context_snapshot_to_json(snapshot: ContextScopeSnapshotV1) -> str:
    return canonical_context_json(snapshot)


def context_snapshot_from_json(payload: str, *, maximum_bytes: int = 32 * 1024 * 1024) -> ContextScopeSnapshotV1:
    if not isinstance(payload, str) or len(payload.encode("utf-8")) > maximum_bytes:
        raise ContextValidationError("context_snapshot_payload_invalid")
    try:
        row = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise ContextValidationError("context_snapshot_json_invalid") from exc
    if not isinstance(row, dict):
        raise ContextValidationError("context_snapshot_root_invalid")
    return ContextScopeSnapshotV1(
        owner_profile=row["owner_profile"],
        project_scope=row["project_scope"],
        storage_generation=row["storage_generation"],
        lineage_items=tuple(_item(item) for item in row.get("lineage_items", [])),
        anchor_sets=tuple(_anchor_set(item) for item in row.get("anchor_sets", [])),
        loss_records=tuple(_loss(item) for item in row.get("loss_records", [])),
        source_tombstones=tuple(ContextSourceTombstoneV1(**item) for item in row.get("source_tombstones", [])),
        reconstruction_manifests=tuple(_manifest(item) for item in row.get("reconstruction_manifests", [])),
        reconstruction_receipts=tuple(_receipt(item) for item in row.get("reconstruction_receipts", [])),
        continuation_manifests=tuple(_continuation(item) for item in row.get("continuation_manifests", [])),
        trajectory_episodes=tuple(_episode(item) for item in row.get("trajectory_episodes", [])),
        anchor_replacements=tuple(_anchor_replacement(item) for item in row.get("anchor_replacements", [])),
        snapshot_version=row.get("snapshot_version", ""),
    )


def context_metadata_bytes(value: Any) -> int:
    return len(canonical_context_json(value).encode("utf-8"))


__all__ = [name for name in globals() if name.startswith("Context") or name.startswith("CONTEXT_")]
__all__ += [
    "AnchorClass", "ContextLossAuthorityBasis", "DistillationEligibility", "LOSSLESS_CLASSES", "PINNED_FORBIDDEN_LOSS_CLASSES",
    "PinnedContextAnchorV1", "ReconstructionCompleteness", "RedactionClass", "SourceRetentionState",
    "TIER_ORDER", "TrajectoryCompletionClass", "ZERO_DIGEST", "canonical_context_json",
    "context_digest", "context_metadata_bytes", "context_snapshot_from_json", "context_snapshot_to_json",
    "seal_anchor_replacement", "seal_anchor_set", "seal_context_item", "seal_continuation_manifest", "seal_loss_record",
    "seal_reconstruction_manifest", "seal_reconstruction_receipt", "seal_source_tombstone",
]
