# SPDX-License-Identifier: MPL-2.0
"""Deterministic Task013 fixtures; no live Vault, model, provider, or product authority."""
from __future__ import annotations

from dataclasses import dataclass, replace
import hashlib
from threading import RLock

from core.context_lineage_authority import ContextLineageAuthorityV1
from ports.context_storage_port import (
    ContextStorageConflictError,
    ContextStorageCorruptionError,
    ContextStorageWriteReceiptV1,
    StoredContextScopeV1,
)
from schemas.context_lineage_schema import (
    AnchorClass,
    ContextAnchorReplacementV1,
    ContextAnchorSetV1,
    ContextItemState,
    ContextLineageItemV1,
    ContextLossAuthorityBasis,
    ContextLossClass,
    ContextLossRecordV1,
    ContextParentRefV1,
    ContextRecordClass,
    ContextReconstructionRequestV1,
    ContextSourceDescriptorV1,
    ContextTier,
    ContextTrajectoryEpisodeV1,
    ContextTrajectoryEventV1,
    DistillationEligibility,
    PinnedContextAnchorV1,
    RedactionClass,
    SourceRetentionState,
    TrajectoryCompletionClass,
    context_metadata_bytes,
    seal_anchor_set,
    seal_anchor_replacement,
    seal_context_item,
    seal_loss_record,
)


PROFILE = "profile:fixture"
PROJECT = "project:fixture"
SESSION = "session.fixture"
GOAL = "goal.fixture"
GRAPH = "graph.fixture"
NODE = "node.fixture"
ATTEMPT = "attempt.fixture"
RESUME = "resume-ref:fixture"
NOW_MS = 1_800_000_000_000


class FakeClockMsV1:
    def __init__(self, value: int = NOW_MS) -> None:
        self.value = value

    def __call__(self) -> int:
        return self.value

    def advance(self, milliseconds: int) -> None:
        self.value += milliseconds


class DeterministicContextStorageFixtureV1:
    TEST_ONLY = True
    NOT_PRODUCT_AUTHORITY = True
    NO_LIVE_TASK7_BINDING = True

    def __init__(self) -> None:
        self._records: dict[tuple[str, str], StoredContextScopeV1] = {}
        self._temporary: dict[tuple[str, str], bytes] = {}
        self._lock = RLock()

    def read_latest(self, owner_profile: str, project_scope: str) -> StoredContextScopeV1 | None:
        with self._lock:
            key = (owner_profile, project_scope)
            self._temporary.pop(key, None)
            return self._records.get(key)

    def write_snapshot(self, record: StoredContextScopeV1, *, expected_storage_generation: int, fail_at: str | None = None) -> ContextStorageWriteReceiptV1:
        with self._lock:
            key = (record.owner_profile, record.project_scope)
            current = self._records.get(key)
            actual = 0 if current is None else current.storage_generation
            if actual != expected_storage_generation or record.storage_generation != actual + 1:
                raise ContextStorageConflictError("expected_storage_generation_mismatch")
            self._temporary[key] = record.payload_utf8
            if fail_at == "AFTER_TEMP_CONTEXT_WRITE_BEFORE_ATOMIC_PROMOTION":
                raise ContextStorageCorruptionError("injected_partial_context_snapshot")
            self._records[key] = record
            self._temporary.pop(key, None)
            return ContextStorageWriteReceiptV1(
                owner_profile=record.owner_profile,
                project_scope=record.project_scope,
                storage_generation=record.storage_generation,
                payload_sha256=record.payload_sha256,
                atomically_promoted=True,
            )

    def tamper(self, owner_profile: str = PROFILE, project_scope: str = PROJECT, *, preserve_hash: bool = False) -> None:
        with self._lock:
            key = (owner_profile, project_scope)
            row = self._records[key]
            payload = row.payload_utf8.replace(b'"storage_generation":', b'"tampered_generation":', 1)
            digest = hashlib.sha256(payload).hexdigest() if preserve_hash else row.payload_sha256
            hostile = object.__new__(StoredContextScopeV1)
            for name, value in (
                ("owner_profile", row.owner_profile),
                ("project_scope", row.project_scope),
                ("storage_generation", row.storage_generation),
                ("payload_utf8", payload),
                ("payload_sha256", digest),
                ("port_version", row.port_version),
            ):
                object.__setattr__(hostile, name, value)
            self._records[key] = hostile

    @property
    def temporary_bytes(self) -> int:
        return sum(len(value) for value in self._temporary.values())

    @property
    def stored_bytes(self) -> int:
        return sum(len(value.payload_utf8) for value in self._records.values())


class DeterministicContextSourceTruthFixtureV1:
    TEST_ONLY = True
    NOT_PRODUCT_AUTHORITY = True
    NO_LIVE_TASK7_BINDING = True

    def __init__(self, descriptors: tuple[ContextSourceDescriptorV1, ...] = ()) -> None:
        self._descriptors = {
            (row.owner_profile, row.project_scope, row.source_id): row for row in descriptors
        }

    def read_source(self, owner_profile: str, project_scope: str, source_id: str) -> ContextSourceDescriptorV1 | None:
        return self._descriptors.get((owner_profile, project_scope, source_id))

    def set_source(self, descriptor: ContextSourceDescriptorV1) -> None:
        self._descriptors[(descriptor.owner_profile, descriptor.project_scope, descriptor.source_id)] = descriptor

    def remove_source(self, owner_profile: str, project_scope: str, source_id: str) -> None:
        self._descriptors.pop((owner_profile, project_scope, source_id), None)


@dataclass
class Task013HarnessV1:
    authority: ContextLineageAuthorityV1
    storage: DeterministicContextStorageFixtureV1
    source_truth: DeterministicContextSourceTruthFixtureV1
    clock: FakeClockMsV1


def digest_for(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def make_source(
    source_id: str = "source.goal",
    *,
    owner_profile: str = PROFILE,
    project_scope: str = PROJECT,
    generation: int = 1,
    content_hash: str | None = None,
    retention_state: SourceRetentionState = SourceRetentionState.CURRENT,
    deletion_generation: int = 0,
    redaction_class: RedactionClass = RedactionClass.SENSITIVE_REFERENCE,
    valid_until_ms: int | None = None,
) -> ContextSourceDescriptorV1:
    return ContextSourceDescriptorV1(
        source_id=source_id,
        source_reference=f"vault-ref:{source_id}:{generation}",
        owner_profile=owner_profile,
        project_scope=project_scope,
        source_generation=generation,
        content_hash=content_hash or digest_for(f"{source_id}:{generation}"),
        source_class="SYNTHETIC_TASK7_SOURCE",
        created_at_ms=NOW_MS - 100,
        updated_at_ms=NOW_MS,
        valid_from_ms=NOW_MS - 100,
        valid_until_ms=valid_until_ms,
        retention_reference="retention-ref:user-managed",
        retention_state=retention_state,
        deletion_generation=deletion_generation,
        deletion_tombstone=retention_state is SourceRetentionState.DELETED,
        redaction_class=redaction_class,
        privacy_classification_reference="privacy-ref:synthetic-sensitive",
    )


def make_harness(*, sources: tuple[ContextSourceDescriptorV1, ...] | None = None, limits=None) -> Task013HarnessV1:
    source_rows = sources if sources is not None else (make_source(),)
    storage = DeterministicContextStorageFixtureV1()
    source_truth = DeterministicContextSourceTruthFixtureV1(source_rows)
    clock = FakeClockMsV1()
    authority = ContextLineageAuthorityV1(storage, source_truth, limits=limits, clock_ms=clock)
    return Task013HarnessV1(authority, storage, source_truth, clock)


def make_authoritative_item(
    descriptor: ContextSourceDescriptorV1,
    *,
    item_id: str = "item.goal",
    tier: ContextTier = ContextTier.GOAL_AND_ACCEPTANCE,
    anchor_class: AnchorClass | None = AnchorClass.CURRENT_GOAL_IDENTITY,
    goal_id: str = GOAL,
    work_graph_id: str = GRAPH,
    node_id: str = NODE,
    step_attempt_id: str = ATTEMPT,
    cancellation_generation: int = 3,
    invalidation_epoch: int = 5,
    reconstruction_pointer: str = RESUME,
    owner_profile: str | None = None,
    project_scope: str | None = None,
) -> ContextLineageItemV1:
    return seal_context_item(ContextLineageItemV1(
        context_item_id=item_id,
        item_revision=1,
        item_generation=1,
        owner_profile=owner_profile or descriptor.owner_profile,
        project_scope=project_scope or descriptor.project_scope,
        logical_session_id=SESSION,
        session_generation=2,
        tier=tier,
        record_class=ContextRecordClass.AUTHORITATIVE_SOURCE_REFERENCE,
        source_id=descriptor.source_id,
        source_reference=descriptor.source_reference,
        source_generation=descriptor.source_generation,
        source_hash=descriptor.content_hash,
        source_class=descriptor.source_class,
        created_at_ms=NOW_MS,
        valid_at_ms=NOW_MS,
        expires_at_ms=descriptor.valid_until_ms,
        retention_reference=descriptor.retention_reference,
        redaction_class=descriptor.redaction_class,
        transformation_kind="AUTHORITATIVE_REFERENCE_ONLY",
        parent_refs=(),
        loss_class=None,
        compression_reference="",
        retrieval_query_reference="",
        rank_reference="",
        used_by_goal_id=goal_id,
        used_by_work_graph_id=work_graph_id,
        used_by_node_id=node_id,
        used_by_step_attempt_id=step_attempt_id,
        observed_cancellation_generation=cancellation_generation,
        observed_invalidation_epoch=invalidation_epoch,
        reconstruction_pointer=reconstruction_pointer,
        pinned_anchor_class=anchor_class,
        state=ContextItemState.CURRENT,
        deletion_generation=0,
        limitations=("REFERENCE_NOT_PROOF_SOURCE_TRUTH_PORT_REQUIRED",),
        lineage_depth=0,
    ))


def make_derived_item(
    parent_items: tuple[ContextLineageItemV1, ...],
    *,
    item_id: str = "item.derived",
    lossy: bool = False,
    tier: ContextTier = ContextTier.USER_PROJECT_CONTEXT,
    expires_at_ms: int | None = None,
    owner_profile: str = PROFILE,
    project_scope: str = PROJECT,
    anchor_class: AnchorClass | None = None,
) -> ContextLineageItemV1:
    return seal_context_item(ContextLineageItemV1(
        context_item_id=item_id,
        item_revision=1,
        item_generation=1,
        owner_profile=owner_profile,
        project_scope=project_scope,
        logical_session_id=SESSION,
        session_generation=2,
        tier=tier,
        record_class=ContextRecordClass.LOSSY_DERIVED if lossy else ContextRecordClass.LOSSLESS_DERIVED,
        source_id="",
        source_reference="",
        source_generation=0,
        source_hash="",
        source_class="",
        created_at_ms=NOW_MS,
        valid_at_ms=NOW_MS,
        expires_at_ms=expires_at_ms,
        retention_reference="retention-ref:bounded-derived",
        redaction_class=RedactionClass.REDACTED_REFERENCE,
        transformation_kind="CALLER_DECLARED_SUMMARY" if lossy else "LOSSLESS_CANONICALIZATION",
        parent_refs=tuple(sorted((ContextLineageAuthorityV1.parent_ref(parent) for parent in parent_items), key=lambda row: row.context_item_id)),
        loss_class=ContextLossClass.DECLARED_SUMMARY if lossy else ContextLossClass.LOSSLESS_CANONICALIZATION,
        compression_reference="summary-ref:synthetic" if lossy else "canonical-ref:synthetic",
        retrieval_query_reference="",
        rank_reference="",
        used_by_goal_id=GOAL,
        used_by_work_graph_id=GRAPH,
        used_by_node_id=NODE,
        used_by_step_attempt_id=ATTEMPT,
        observed_cancellation_generation=3,
        observed_invalidation_epoch=5,
        reconstruction_pointer="derived-ref:synthetic",
        pinned_anchor_class=anchor_class,
        state=ContextItemState.CURRENT,
        deletion_generation=0,
        limitations=("SUPPLEMENTAL_ONLY_NO_AUTHORITY",),
        lineage_depth=max(parent.lineage_depth for parent in parent_items) + 1,
    ))


def make_anchor(item: ContextLineageItemV1, *, anchor_id: str = "anchor.goal") -> PinnedContextAnchorV1:
    if item.pinned_anchor_class is None:
        raise ValueError("item must carry explicit anchor class")
    return PinnedContextAnchorV1(
        anchor_id=anchor_id,
        anchor_class=item.pinned_anchor_class,
        context_item_id=item.context_item_id,
        item_generation=item.item_generation,
        item_integrity_digest=item.integrity_digest,
        source_hash=item.source_hash,
    )


def make_anchor_set(
    anchors: tuple[PinnedContextAnchorV1, ...],
    *,
    generation: int = 1,
    anchor_set_id: str = "anchor-set.fixture",
    owner_profile: str = PROFILE,
    project_scope: str = PROJECT,
    goal_id: str = GOAL,
    work_graph_id: str = GRAPH,
    node_id: str = NODE,
    step_attempt_id: str = ATTEMPT,
    cancellation_generation: int = 3,
    invalidation_epoch: int = 5,
    exact_resume_reference: str = RESUME,
) -> ContextAnchorSetV1:
    return seal_anchor_set(ContextAnchorSetV1(
        anchor_set_id=anchor_set_id,
        anchor_set_generation=generation,
        owner_profile=owner_profile,
        project_scope=project_scope,
        logical_conversation_session_id=SESSION,
        session_generation=2,
        goal_id=goal_id,
        goal_revision=4,
        work_graph_id=work_graph_id,
        work_graph_generation=6,
        node_id=node_id,
        step_attempt_id=step_attempt_id,
        cancellation_generation=cancellation_generation,
        invalidation_epoch=invalidation_epoch,
        context_epoch_reference="context-epoch-ref:7",
        exact_resume_reference=exact_resume_reference,
        anchors=tuple(sorted(anchors, key=lambda row: row.anchor_id)),
        created_at_ms=NOW_MS,
        updated_at_ms=NOW_MS + generation - 1,
    ))


def make_anchor_replacement(
    old_anchor: PinnedContextAnchorV1,
    new_anchor: PinnedContextAnchorV1,
    successor_anchor_set: ContextAnchorSetV1,
    *,
    replacement_id: str = "anchor-replacement.fixture",
    owner_profile: str = PROFILE,
    project_scope: str = PROJECT,
) -> ContextAnchorReplacementV1:
    return seal_anchor_replacement(ContextAnchorReplacementV1(
        replacement_id=replacement_id,
        anchor_set_id=successor_anchor_set.anchor_set_id,
        old_anchor_id=old_anchor.anchor_id,
        old_context_item_id=old_anchor.context_item_id,
        old_item_generation=old_anchor.item_generation,
        old_item_integrity_digest=old_anchor.item_integrity_digest,
        anchor_class=old_anchor.anchor_class,
        new_anchor_id=new_anchor.anchor_id,
        new_context_item_id=new_anchor.context_item_id,
        new_item_generation=new_anchor.item_generation,
        new_item_integrity_digest=new_anchor.item_integrity_digest,
        owner_profile=owner_profile,
        project_scope=project_scope,
        logical_session_id=SESSION,
        session_generation=2,
        transition_generation=successor_anchor_set.anchor_set_generation,
        successor_anchor_set_generation=successor_anchor_set.anchor_set_generation,
        successor_anchor_set_integrity_digest=successor_anchor_set.integrity_digest,
    ))


def make_loss(
    item: ContextLineageItemV1,
    *,
    loss_id: str = "loss.fixture",
    loss_class: ContextLossClass = ContextLossClass.EVICTED_BY_BUDGET,
    reason: str = "EXPLICIT_TEST_EVICTION",
    pinned: bool = False,
    deletion_generation: int = 0,
    authority_basis: ContextLossAuthorityBasis = ContextLossAuthorityBasis.CALLER_DECLARED_DERIVED_CONTEXT,
) -> ContextLossRecordV1:
    return seal_loss_record(ContextLossRecordV1(
        loss_record_id=loss_id,
        owner_profile=item.owner_profile,
        project_scope=item.project_scope,
        affected_item_ids=(item.context_item_id,),
        source_id=item.source_id,
        source_reference=item.source_reference or item.reconstruction_pointer,
        loss_class=loss_class,
        reason_reference=reason,
        occurred_at_ms=NOW_MS + 10,
        reconstructable=loss_class is not ContextLossClass.CORRUPT_OR_UNAVAILABLE,
        pinned=pinned,
        deletion_generation=deletion_generation,
        tombstone=deletion_generation > 0,
        authority_basis=authority_basis,
    ))


def make_request(
    *,
    requested_item_ids: tuple[str, ...] = (),
    owner_profile: str = PROFILE,
    project_scope: str = PROJECT,
    anchor_set_id: str = "anchor-set.fixture",
    anchor_generation: int = 1,
    reconstruction_generation: int = 0,
    max_output_items: int = 64,
    max_metadata_bytes: int = 128 * 1024,
    request_id: str = "reconstruct.fixture",
    exact_resume_reference: str = RESUME,
) -> ContextReconstructionRequestV1:
    return ContextReconstructionRequestV1(
        request_id=request_id,
        owner_profile=owner_profile,
        project_scope=project_scope,
        anchor_set_id=anchor_set_id,
        expected_anchor_set_generation=anchor_generation,
        requested_item_ids=tuple(sorted(requested_item_ids)),
        max_output_items=max_output_items,
        max_metadata_bytes=max_metadata_bytes,
        expected_reconstruction_generation=reconstruction_generation,
        exact_resume_reference=exact_resume_reference,
        requested_at_ms=NOW_MS + 20 + reconstruction_generation,
    )


def make_episode(*, episode_id: str = "episode.fixture", owner_profile: str = PROFILE, project_scope: str = PROJECT, expires_at_ms: int | None = None) -> ContextTrajectoryEpisodeV1:
    return ContextTrajectoryEpisodeV1(
        episode_id=episode_id,
        episode_generation=1,
        owner_profile=owner_profile,
        project_scope=project_scope,
        goal_id=GOAL,
        work_graph_id=GRAPH,
        logical_session_id=SESSION,
        started_at_ms=NOW_MS,
        ended_at_ms=None,
        environment_reference="environment-ref:synthetic",
        model_version_reference="model-version-ref:not-connected",
        tool_version_references=("tool-version-ref:fixture",),
        extension_version_references=(),
        retention_reference="retention-ref:bounded-trajectory",
        expires_at_ms=expires_at_ms,
        deletion_generation=0,
        delete_tombstone=False,
        events=(),
    )


def make_event(*, generation: int = 1, event_id: str = "trajectory-event.fixture", episode_id: str = "episode.fixture", context_item_ids: tuple[str, ...] = ()) -> ContextTrajectoryEventV1:
    event = ContextTrajectoryEventV1(
        event_id=event_id,
        episode_id=episode_id,
        event_generation=generation,
        occurred_at_ms=NOW_MS + generation,
        redacted_observation_references=("observation-ref:redacted",),
        action_references=("action-ref:synthetic",),
        wait_retry_recovery_references=("retry-ref:none",),
        authorization_effect_receipt_references=("effect-receipt-ref:synthetic",),
        output_hashes=(digest_for(f"output:{event_id}"),),
        verifier_result_references=("verifier-result-ref:synthetic",),
        resource_metric_references=("resource-metric-ref:synthetic",),
        context_lineage_item_ids=tuple(sorted(context_item_ids)),
        completion_classification=TrajectoryCompletionClass.ACTIVE,
        failure_classification_reference="",
        distillation_eligibility=(DistillationEligibility.PROCEDURE_CANDIDATE,),
        metadata_bytes=1,
    )
    return replace(event, metadata_bytes=context_metadata_bytes(event))


def register_goal_anchor(harness: Task013HarnessV1):
    source = harness.source_truth.read_source(PROFILE, PROJECT, "source.goal")
    assert source is not None
    item = make_authoritative_item(source)
    harness.authority.register_source_reference(item)
    anchor_set = make_anchor_set((make_anchor(item),))
    harness.authority.create_anchor_set(anchor_set, expected_anchor_set_generation=0)
    return item, anchor_set


__all__ = [name for name in globals() if name.startswith("make_") or name.endswith("V1")]
__all__ += ["ATTEMPT", "GOAL", "GRAPH", "NODE", "NOW_MS", "PROFILE", "PROJECT", "RESUME", "SESSION", "digest_for", "register_goal_anchor"]
