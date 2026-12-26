# SPDX-License-Identifier: MPL-2.0
"""Task013 deterministic reconstruction and Task019 continuation-seam tests."""
from __future__ import annotations

from dataclasses import replace

import pytest

from core.context_lineage_authority import ContextLineageAuthorityV1, ContextLineageError, ContextLineageErrorCode
from schemas.context_lineage_schema import (
    ContextItemState,
    ContextLossClass,
    ContextRecordClass,
    ReconstructionCompleteness,
    SourceRetentionState,
    canonical_context_json,
)
from tests.parallel_product_body_013_fixtures import (
    ATTEMPT,
    GOAL,
    GRAPH,
    NODE,
    PROFILE,
    PROJECT,
    RESUME,
    make_anchor,
    make_anchor_set,
    make_authoritative_item,
    make_derived_item,
    make_harness,
    make_request,
    make_source,
    register_goal_anchor,
)


def complete_harness(*, with_summary: bool = False):
    h = make_harness()
    item, anchor_set = register_goal_anchor(h)
    summary = None
    if with_summary:
        summary = make_derived_item((item,), lossy=True, item_id="item.summary")
        h.authority.create_derived_item(summary)
    return h, item, anchor_set, summary


def test_all_anchors_present_reconstructs_complete_reference_only_manifest():
    h, item, _anchor_set, _summary = complete_harness()
    manifest, receipt = h.authority.reconstruct(make_request())
    assert manifest.completeness is ReconstructionCompleteness.COMPLETE
    assert receipt.completeness is ReconstructionCompleteness.COMPLETE
    assert receipt.reconstructed_item_ids == (item.context_item_id,)
    assert manifest.ordered_items[0].source_reference.startswith("vault-ref:")
    assert item.source_hash in canonical_context_json(manifest)
    assert "synthetic content" not in canonical_context_json(manifest)
    assert receipt.authority_claims_minted is False


def test_summary_is_supplemental_and_cannot_claim_authoritative_reconstruction_truth():
    h, item, _anchor_set, summary = complete_harness(with_summary=True)
    assert summary is not None
    manifest, receipt = h.authority.reconstruct(make_request(requested_item_ids=(summary.context_item_id,)))
    refs = {row.context_item_id: row for row in manifest.ordered_items}
    assert receipt.completeness is ReconstructionCompleteness.COMPLETE
    assert refs[item.context_item_id].supplemental is False
    assert refs[summary.context_item_id].supplemental is True
    assert refs[summary.context_item_id].record_class is ContextRecordClass.LOSSY_DERIVED
    assert not refs[summary.context_item_id].source_reference


def test_repeated_reconstruction_and_restart_are_byte_equivalent_and_idempotent():
    h, _item, _anchor_set, _summary = complete_harness(with_summary=True)
    request = make_request(requested_item_ids=("item.summary",))
    first = h.authority.reconstruct(request)
    second = h.authority.reconstruct(request)
    restarted = ContextLineageAuthorityV1(h.storage, h.source_truth, clock_ms=h.clock)
    third = restarted.reconstruct(request)
    assert canonical_context_json(first) == canonical_context_json(second) == canonical_context_json(third)


@pytest.mark.parametrize("condition", ["missing", "hash", "generation", "expired", "deleted"])
def test_required_source_missing_tampered_stale_expired_or_deleted_never_claims_complete(condition):
    h, item, _anchor_set, _summary = complete_harness()
    source = h.source_truth.read_source(PROFILE, PROJECT, item.source_id)
    assert source is not None
    if condition == "missing":
        h.source_truth.remove_source(PROFILE, PROJECT, item.source_id)
    elif condition == "hash":
        h.source_truth.set_source(replace(source, content_hash="f" * 64))
    elif condition == "generation":
        h.source_truth.set_source(make_source(generation=2))
    elif condition == "expired":
        h.source_truth.set_source(replace(source, retention_state=SourceRetentionState.EXPIRED))
    else:
        h.source_truth.set_source(replace(source, retention_state=SourceRetentionState.DELETED, deletion_tombstone=True, deletion_generation=1))
    manifest, receipt = h.authority.reconstruct(make_request())
    assert manifest.completeness is ReconstructionCompleteness.BLOCKED
    assert receipt.completeness is ReconstructionCompleteness.BLOCKED
    assert item.context_item_id in manifest.invalid_item_ids


def test_wrong_anchor_generation_resume_profile_and_project_fail_closed():
    h, _item, _anchor_set, _summary = complete_harness()
    requests = (
        make_request(anchor_generation=2),
        make_request(exact_resume_reference="resume-ref:wrong"),
        make_request(owner_profile="profile:other"),
        make_request(project_scope="project:other"),
    )
    for request in requests:
        with pytest.raises(ContextLineageError):
            h.authority.reconstruct(request)


def test_optional_unavailable_item_is_explicitly_accounted_not_silently_dropped():
    sources = (make_source("source.goal"), make_source("source.optional"))
    h = make_harness(sources=sources)
    goal = make_authoritative_item(sources[0])
    optional = make_authoritative_item(sources[1], item_id="item.optional", anchor_class=None)
    h.authority.register_source_reference(goal)
    h.authority.register_source_reference(optional)
    anchor_set = make_anchor_set((make_anchor(goal),))
    h.authority.create_anchor_set(anchor_set, expected_anchor_set_generation=0)
    h.source_truth.remove_source(PROFILE, PROJECT, optional.source_id)
    manifest, receipt = h.authority.reconstruct(make_request(requested_item_ids=(optional.context_item_id,)))
    assert receipt.completeness is ReconstructionCompleteness.INCOMPLETE
    assert optional.context_item_id in manifest.invalid_item_ids
    assert len(manifest.explicit_loss_record_ids) == 1
    loss = h.authority.snapshot(PROFILE, PROJECT).loss_records[-1]
    assert loss.loss_class is ContextLossClass.CORRUPT_OR_UNAVAILABLE


def test_budget_cannot_drop_pinned_anchor_and_optional_budget_loss_is_explicit():
    h, item, _anchor_set, _summary = complete_harness(with_summary=True)
    blocked, receipt = h.authority.reconstruct(make_request(max_output_items=1, max_metadata_bytes=1))
    assert blocked.completeness is ReconstructionCompleteness.BLOCKED
    assert item.context_item_id in blocked.invalid_item_ids
    assert receipt.completeness is ReconstructionCompleteness.BLOCKED

    h2, _item2, _anchor2, summary2 = complete_harness(with_summary=True)
    assert summary2 is not None
    manifest, _receipt = h2.authority.reconstruct(make_request(requested_item_ids=(summary2.context_item_id,), max_output_items=1))
    assert manifest.completeness is ReconstructionCompleteness.INCOMPLETE
    assert summary2.context_item_id in manifest.invalid_item_ids
    loss = h2.authority.snapshot(PROFILE, PROJECT).loss_records[-1]
    assert loss.loss_class is ContextLossClass.EVICTED_BY_BUDGET
    assert loss.pinned is False


def test_stale_child_after_source_update_is_blocked_and_historical_lineage_is_retained():
    h, item, _anchor_set, _summary = complete_harness(with_summary=True)
    h.source_truth.set_source(make_source(generation=2))
    h.authority.synchronize_source(PROFILE, PROJECT, item.source_id, expected_source_generation=1)
    manifest, receipt = h.authority.reconstruct(make_request(requested_item_ids=("item.summary",)))
    assert receipt.completeness is ReconstructionCompleteness.BLOCKED
    assert set(manifest.invalid_item_ids) == {"item.goal", "item.summary"}
    assert len(h.authority.snapshot(PROFILE, PROJECT).lineage_items) == 4


def test_delete_tombstone_propagates_and_survives_restart_without_resurrection():
    h, item, _anchor_set, _summary = complete_harness(with_summary=True)
    deleted = replace(
        make_source(),
        retention_state=SourceRetentionState.DELETED,
        deletion_tombstone=True,
        deletion_generation=7,
    )
    h.source_truth.set_source(deleted)
    affected = h.authority.synchronize_source(PROFILE, PROJECT, item.source_id, expected_source_generation=1)
    assert affected == ("item.goal", "item.summary")
    restarted = ContextLineageAuthorityV1(h.storage, h.source_truth, clock_ms=h.clock)
    assert restarted.current_item(PROFILE, PROJECT, "item.goal").state is ContextItemState.DELETED
    assert restarted.snapshot(PROFILE, PROJECT).source_tombstones[-1].deletion_generation == 7
    current_claim = make_source(generation=2)
    h.source_truth.set_source(current_claim)
    with pytest.raises(ContextLineageError) as resurrection:
        restarted.register_source_reference(make_authoritative_item(current_claim, item_id="item.resurrect", anchor_class=None))
    assert resurrection.value.code is ContextLineageErrorCode.NO_RESURRECTION


def test_continuation_manifest_preserves_all_task019_identity_and_anchor_references_without_rollover():
    h, item, _anchor_set, summary = complete_harness(with_summary=True)
    assert summary is not None
    _manifest, receipt = h.authority.reconstruct(make_request(requested_item_ids=(summary.context_item_id,)))
    continuation = h.authority.build_continuation_manifest(
        PROFILE,
        PROJECT,
        receipt.receipt_id,
        model_session_generation_reference="model-session-generation-ref:8",
        created_at_ms=receipt.recorded_at_ms + 1,
    )
    assert continuation.goal_id == GOAL
    assert continuation.work_graph_id == GRAPH
    assert continuation.node_id == NODE
    assert continuation.step_attempt_id == ATTEMPT
    assert continuation.cancellation_generation == 3
    assert continuation.invalidation_epoch == 5
    assert continuation.exact_resume_reference == RESUME
    assert continuation.authoritative_item_ids == (item.context_item_id,)
    assert continuation.supplemental_item_ids == (summary.context_item_id,)
    assert continuation.pinned_anchor_ids == ("anchor.goal",)
    assert continuation.authority_claims_minted is False
    assert continuation.raw_transcript_copied is False
    assert continuation.integrity_valid()


def test_incomplete_reconstruction_cannot_enter_task019_continuation_manifest():
    h, item, _anchor_set, _summary = complete_harness()
    h.source_truth.remove_source(PROFILE, PROJECT, item.source_id)
    _manifest, receipt = h.authority.reconstruct(make_request())
    with pytest.raises(ContextLineageError) as exc:
        h.authority.build_continuation_manifest(
            PROFILE,
            PROJECT,
            receipt.receipt_id,
            model_session_generation_reference="model-session-generation-ref:9",
            created_at_ms=receipt.recorded_at_ms + 1,
        )
    assert exc.value.code is ContextLineageErrorCode.RECONSTRUCTION_BLOCKED


def test_stale_reconstruction_generation_and_conflicting_request_replay_are_rejected():
    h, _item, _anchor_set, _summary = complete_harness()
    request = make_request()
    h.authority.reconstruct(request)
    with pytest.raises(ContextLineageError) as stale:
        h.authority.reconstruct(make_request(request_id="reconstruct.new", reconstruction_generation=0))
    assert stale.value.code is ContextLineageErrorCode.STALE_RECONSTRUCTION_GENERATION
    with pytest.raises(ContextLineageError) as conflict:
        h.authority.reconstruct(replace(request, max_output_items=2))
    assert conflict.value.code is ContextLineageErrorCode.INTEGRITY_MISMATCH
