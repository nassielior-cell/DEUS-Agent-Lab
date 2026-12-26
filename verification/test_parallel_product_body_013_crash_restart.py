# SPDX-License-Identifier: MPL-2.0
"""Task013 required 20-boundary crash/restart matrix."""
from __future__ import annotations

from dataclasses import replace

import pytest

from core.context_lineage_authority import ContextLineageAuthorityV1, ContextLineageError, ContextLineageErrorCode
from schemas.context_lineage_schema import AnchorClass, SourceRetentionState
from tests.parallel_product_body_013_fixtures import (
    NOW_MS,
    PROFILE,
    PROJECT,
    make_anchor,
    make_anchor_replacement,
    make_anchor_set,
    make_authoritative_item,
    make_derived_item,
    make_episode,
    make_event,
    make_harness,
    make_loss,
    make_request,
    make_source,
    register_goal_anchor,
)


REQUIRED_CRASH_BOUNDARIES = (
    "BEFORE_SOURCE_DESCRIPTOR_CONSUMPTION",
    "BEFORE_LINEAGE_ITEM_PERSISTENCE",
    "AFTER_LINEAGE_PERSISTENCE_BEFORE_ACKNOWLEDGMENT",
    "AFTER_TEMP_CONTEXT_WRITE_BEFORE_ATOMIC_PROMOTION",
    "BEFORE_CONTEXT_SNAPSHOT_PERSISTENCE",
    "BEFORE_DERIVED_CHILD_PERSISTENCE",
    "AFTER_DERIVED_CHILD_PERSISTENCE_BEFORE_ACKNOWLEDGMENT",
    "BEFORE_ANCHOR_SET_PERSISTENCE",
    "AFTER_ANCHOR_SET_PERSISTENCE",
    "BEFORE_LOSS_RECORD_PERSISTENCE",
    "AFTER_LOSS_RECORD_PERSISTENCE",
    "DURING_SOURCE_GENERATION_INVALIDATION",
    "DURING_DELETION_PROPAGATION",
    "AFTER_TOMBSTONE_PERSISTENCE_BEFORE_DESCENDANT_INVALIDATION",
    "BEFORE_RECONSTRUCTION_MANIFEST_PERSISTENCE",
    "AFTER_RECONSTRUCTION_MANIFEST_PERSISTENCE_BEFORE_RECEIPT_ACKNOWLEDGMENT",
    "DURING_TRAJECTORY_EVENT_PERSISTENCE",
    "DURING_RETENTION_DERIVED_GC",
    "DURING_CONTINUATION_MANIFEST_CONSTRUCTION",
    "AFTER_CONTINUATION_MANIFEST_PERSISTENCE",
)

REMEDIATION_CRASH_BOUNDARIES = (
    "DURING_ANCHOR_REPLACEMENT_CURRENTNESS_VALIDATION",
    "BETWEEN_REPLACEMENT_ITEM_AND_ANCHOR_SET_PERSISTENCE",
    "AFTER_ANCHOR_REPLACEMENT_PERSISTENCE_BEFORE_ACKNOWLEDGMENT",
    "AFTER_RECONSTRUCTION_BASIS_SEAL_BEFORE_PERSISTENCE",
    "DURING_RECONSTRUCTION_REPLAY_CURRENTNESS_VALIDATION",
    "DURING_CONTINUATION_CURRENTNESS_REVALIDATION",
    "AFTER_SOURCE_INVALIDATION_PERSISTENCE",
)

ALL_CRASH_BOUNDARIES = REQUIRED_CRASH_BOUNDARIES + REMEDIATION_CRASH_BOUNDARIES


def _root(h, *, pinned=False):
    source = h.source_truth.read_source(PROFILE, PROJECT, "source.goal")
    assert source is not None
    item = make_authoritative_item(source, anchor_class=None if not pinned else make_authoritative_item(source).pinned_anchor_class)
    h.authority.register_source_reference(item)
    return item


def _run(boundary: str, holder: dict[str, object]):
    h = make_harness()
    holder["h"] = h
    if boundary in {
        "BEFORE_SOURCE_DESCRIPTOR_CONSUMPTION", "BEFORE_LINEAGE_ITEM_PERSISTENCE",
        "AFTER_LINEAGE_PERSISTENCE_BEFORE_ACKNOWLEDGMENT", "AFTER_TEMP_CONTEXT_WRITE_BEFORE_ATOMIC_PROMOTION",
        "BEFORE_CONTEXT_SNAPSHOT_PERSISTENCE",
    }:
        source = h.source_truth.read_source(PROFILE, PROJECT, "source.goal")
        assert source is not None
        h.authority.register_source_reference(make_authoritative_item(source, anchor_class=None), fail_at=boundary)
    elif boundary in {"BEFORE_DERIVED_CHILD_PERSISTENCE", "AFTER_DERIVED_CHILD_PERSISTENCE_BEFORE_ACKNOWLEDGMENT"}:
        root = _root(h)
        h.authority.create_derived_item(make_derived_item((root,)), fail_at=boundary)
    elif boundary in {"BEFORE_ANCHOR_SET_PERSISTENCE", "AFTER_ANCHOR_SET_PERSISTENCE"}:
        item, _anchor_set = register_goal_anchor(h)
        second = make_anchor_set((make_anchor(item),), anchor_set_id="anchor-set.second")
        h.authority.create_anchor_set(second, expected_anchor_set_generation=0, fail_at=boundary)
    elif boundary in {"BEFORE_LOSS_RECORD_PERSISTENCE", "AFTER_LOSS_RECORD_PERSISTENCE"}:
        root = _root(h)
        child = make_derived_item((root,))
        h.authority.create_derived_item(child)
        h.authority.record_loss(make_loss(child), fail_at=boundary)
    elif boundary == "DURING_SOURCE_GENERATION_INVALIDATION":
        root = _root(h)
        h.source_truth.set_source(make_source(generation=2))
        h.authority.synchronize_source(PROFILE, PROJECT, root.source_id, expected_source_generation=1, fail_at=boundary)
    elif boundary in {"DURING_DELETION_PROPAGATION", "AFTER_TOMBSTONE_PERSISTENCE_BEFORE_DESCENDANT_INVALIDATION"}:
        root = _root(h)
        h.source_truth.set_source(replace(make_source(), retention_state=SourceRetentionState.DELETED, deletion_generation=1, deletion_tombstone=True))
        h.authority.synchronize_source(PROFILE, PROJECT, root.source_id, expected_source_generation=1, fail_at=boundary)
    elif boundary in {
        "BEFORE_RECONSTRUCTION_MANIFEST_PERSISTENCE",
        "AFTER_RECONSTRUCTION_MANIFEST_PERSISTENCE_BEFORE_RECEIPT_ACKNOWLEDGMENT",
        "AFTER_RECONSTRUCTION_BASIS_SEAL_BEFORE_PERSISTENCE",
    }:
        register_goal_anchor(h)
        h.authority.reconstruct(make_request(), fail_at=boundary)
    elif boundary == "DURING_RECONSTRUCTION_REPLAY_CURRENTNESS_VALIDATION":
        register_goal_anchor(h)
        request = make_request()
        h.authority.reconstruct(request)
        h.authority.reconstruct(request, fail_at=boundary)
    elif boundary in {
        "DURING_ANCHOR_REPLACEMENT_CURRENTNESS_VALIDATION",
        "BETWEEN_REPLACEMENT_ITEM_AND_ANCHOR_SET_PERSISTENCE",
        "AFTER_ANCHOR_REPLACEMENT_PERSISTENCE_BEFORE_ACKNOWLEDGMENT",
    }:
        item, anchor_set = register_goal_anchor(h)
        successor = make_derived_item(
            (item,),
            item_id="item.crash.lossless-successor",
            anchor_class=AnchorClass.CURRENT_GOAL_IDENTITY,
        )
        h.authority.create_derived_item(successor)
        new_anchor = make_anchor(successor, anchor_id=anchor_set.anchors[0].anchor_id)
        new_set = make_anchor_set((new_anchor,), generation=2)
        replacement = make_anchor_replacement(anchor_set.anchors[0], new_anchor, new_set)
        h.authority.replace_pinned_anchor(replacement, new_set, expected_anchor_set_generation=1, fail_at=boundary)
    elif boundary == "AFTER_SOURCE_INVALIDATION_PERSISTENCE":
        root = _root(h)
        h.source_truth.set_source(make_source(generation=2))
        h.authority.synchronize_source(PROFILE, PROJECT, root.source_id, expected_source_generation=1, fail_at=boundary)
    elif boundary == "DURING_TRAJECTORY_EVENT_PERSISTENCE":
        h.authority.create_trajectory_episode(make_episode())
        h.authority.append_trajectory_event(PROFILE, PROJECT, make_event(), expected_episode_generation=1, fail_at=boundary)
    elif boundary == "DURING_RETENTION_DERIVED_GC":
        root = _root(h)
        h.authority.create_derived_item(make_derived_item((root,), expires_at_ms=NOW_MS + 1))
        h.authority.expire_derived(PROFILE, PROJECT, now_ms=NOW_MS + 2, fail_at=boundary)
    else:
        register_goal_anchor(h)
        _manifest, receipt = h.authority.reconstruct(make_request())
        h.authority.build_continuation_manifest(
            PROFILE,
            PROJECT,
            receipt.receipt_id,
            model_session_generation_reference="model-session-generation-ref:crash",
            created_at_ms=NOW_MS + 100,
            fail_at=boundary,
        )
    return h


@pytest.mark.parametrize("boundary", ALL_CRASH_BOUNDARIES)
def test_required_crash_boundary_has_deterministic_restart_truth(boundary):
    holder: dict[str, object] = {}
    with pytest.raises(ContextLineageError) as failure:
        _run(boundary, holder)
    assert "injected" in str(failure.value)
    h = holder["h"]
    assert hasattr(h, "storage") and hasattr(h, "source_truth") and hasattr(h, "clock")
    restarted = ContextLineageAuthorityV1(h.storage, h.source_truth, clock_ms=h.clock)  # type: ignore[attr-defined]
    snapshot = restarted.snapshot(PROFILE, PROJECT)
    assert snapshot.owner_profile == PROFILE and snapshot.project_scope == PROJECT
    assert h.storage.temporary_bytes == 0  # type: ignore[attr-defined]


def test_crash_boundary_inventory_is_exact_and_has_twenty_transaction_points():
    assert len(REQUIRED_CRASH_BOUNDARIES) == 20
    assert len(set(REQUIRED_CRASH_BOUNDARIES)) == 20
    assert len(REMEDIATION_CRASH_BOUNDARIES) == 7
    assert len(ALL_CRASH_BOUNDARIES) == 27
    assert len(set(ALL_CRASH_BOUNDARIES)) == 27


def test_restart_rejects_old_complete_replay_after_unsynchronized_source_change() -> None:
    h = make_harness()
    item, _anchor_set = register_goal_anchor(h)
    request = make_request()
    h.authority.reconstruct(request)
    h.source_truth.set_source(make_source(generation=2))
    with pytest.raises(ContextLineageError):
        h.authority.synchronize_source(
            PROFILE,
            PROJECT,
            item.source_id,
            expected_source_generation=1,
            fail_at="BEFORE_SOURCE_DESCRIPTOR_CONSUMPTION",
        )
    restarted = ContextLineageAuthorityV1(h.storage, h.source_truth, clock_ms=h.clock)
    with pytest.raises(ContextLineageError) as stale:
        restarted.reconstruct(request)
    assert stale.value.code is ContextLineageErrorCode.STALE_RECONSTRUCTION_BASIS


def test_restart_rejects_old_complete_replay_and_continuation_after_persisted_invalidation() -> None:
    h = make_harness()
    item, _anchor_set = register_goal_anchor(h)
    request = make_request()
    _manifest, receipt = h.authority.reconstruct(request)
    h.source_truth.set_source(make_source(generation=2))
    with pytest.raises(ContextLineageError):
        h.authority.synchronize_source(
            PROFILE,
            PROJECT,
            item.source_id,
            expected_source_generation=1,
            fail_at="AFTER_SOURCE_INVALIDATION_PERSISTENCE",
        )
    restarted = ContextLineageAuthorityV1(h.storage, h.source_truth, clock_ms=h.clock)
    with pytest.raises(ContextLineageError):
        restarted.reconstruct(request)
    with pytest.raises(ContextLineageError) as blocked:
        restarted.build_continuation_manifest(
            PROFILE,
            PROJECT,
            receipt.receipt_id,
            model_session_generation_reference="model-session-ref:restart-stale",
            created_at_ms=NOW_MS + 200,
        )
    assert blocked.value.code is ContextLineageErrorCode.RECONSTRUCTION_BLOCKED


def test_crash_between_successor_item_and_anchor_transition_keeps_old_anchor() -> None:
    h = make_harness()
    item, anchor_set = register_goal_anchor(h)
    successor = make_derived_item(
        (item,),
        item_id="item.persisted-successor-before-crash",
        anchor_class=AnchorClass.CURRENT_GOAL_IDENTITY,
    )
    h.authority.create_derived_item(successor)
    new_anchor = make_anchor(successor, anchor_id=anchor_set.anchors[0].anchor_id)
    new_set = make_anchor_set((new_anchor,), generation=2)
    replacement = make_anchor_replacement(anchor_set.anchors[0], new_anchor, new_set)
    with pytest.raises(ContextLineageError):
        h.authority.replace_pinned_anchor(
            replacement,
            new_set,
            expected_anchor_set_generation=1,
            fail_at="BETWEEN_REPLACEMENT_ITEM_AND_ANCHOR_SET_PERSISTENCE",
        )
    restarted = ContextLineageAuthorityV1(h.storage, h.source_truth, clock_ms=h.clock)
    snapshot = restarted.snapshot(PROFILE, PROJECT)
    assert restarted._anchor_sets(snapshot)[anchor_set.anchor_set_id].integrity_digest == anchor_set.integrity_digest
    assert snapshot.anchor_replacements == ()
