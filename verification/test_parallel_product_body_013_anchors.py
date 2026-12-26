# SPDX-License-Identifier: MPL-2.0
"""Task013 protected pinned-anchor and anchor-set generation tests."""
from __future__ import annotations

from dataclasses import replace

import pytest

from core.context_lineage_authority import ContextLineageError, ContextLineageErrorCode
from schemas.context_lineage_schema import (
    AnchorClass,
    ContextLossClass,
    ContextValidationError,
    SourceRetentionState,
    seal_anchor_set,
    seal_context_item,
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
    make_harness,
    make_loss,
    make_source,
)


def build_anchor_harness(classes: tuple[AnchorClass, ...]):
    sources = tuple(make_source(f"source.anchor.{index}") for index in range(len(classes)))
    h = make_harness(sources=sources)
    items = []
    anchors = []
    for index, (source, anchor_class) in enumerate(zip(sources, classes, strict=True)):
        item = make_authoritative_item(
            source,
            item_id=f"item.anchor.{index}",
            anchor_class=anchor_class,
        )
        h.authority.register_source_reference(item)
        items.append(item)
        anchors.append(make_anchor(item, anchor_id=f"anchor.{index:02d}"))
    anchor_set = make_anchor_set(tuple(anchors))
    return h, tuple(items), anchor_set


def test_all_required_anchor_classes_are_structurally_supported_with_deterministic_order():
    classes = tuple(AnchorClass)
    h, items, anchor_set = build_anchor_harness(classes)
    created = h.authority.create_anchor_set(anchor_set, expected_anchor_set_generation=0)
    assert tuple(anchor.anchor_id for anchor in created.anchors) == tuple(sorted(anchor.anchor_id for anchor in created.anchors))
    assert len(items) == len(AnchorClass)
    assert created.integrity_valid()


@pytest.mark.parametrize(
    ("anchor_class", "change"),
    [
        (AnchorClass.CURRENT_GOAL_IDENTITY, {"goal_id": "goal.wrong"}),
        (AnchorClass.CURRENT_WORK_GRAPH, {"work_graph_id": "graph.wrong"}),
        (AnchorClass.CURRENT_NODE, {"node_id": "node.wrong"}),
        (AnchorClass.CURRENT_STEP_ATTEMPT, {"step_attempt_id": "attempt.wrong"}),
        (AnchorClass.CANCELLATION_GENERATION, {"cancellation_generation": 99}),
        (AnchorClass.INVALIDATION_EPOCH, {"invalidation_epoch": 99}),
        (AnchorClass.EXACT_RESUME_POINT, {"exact_resume_reference": "resume-ref:wrong"}),
    ],
)
def test_anchor_set_identity_bindings_reject_wrong_owner_truth(anchor_class, change):
    h, _items, anchor_set = build_anchor_harness((anchor_class,))
    wrong = seal_anchor_set(replace(anchor_set, **change))
    with pytest.raises(ContextLineageError) as exc:
        h.authority.create_anchor_set(wrong, expected_anchor_set_generation=0)
    assert exc.value.code is ContextLineageErrorCode.ANCHOR_BINDING_MISMATCH


def test_anchor_set_digest_tamper_is_rejected():
    h, _items, anchor_set = build_anchor_harness((AnchorClass.CURRENT_GOAL_IDENTITY,))
    tampered = replace(anchor_set, integrity_digest="f" * 64)
    with pytest.raises(ContextLineageError) as exc:
        h.authority.create_anchor_set(tampered, expected_anchor_set_generation=0)
    assert exc.value.code is ContextLineageErrorCode.INTEGRITY_MISMATCH


def test_anchor_set_generation_is_strict_cas_and_retry_never_last_writer_wins():
    h, _items, anchor_set = build_anchor_harness((AnchorClass.CURRENT_GOAL_IDENTITY,))
    h.authority.create_anchor_set(anchor_set, expected_anchor_set_generation=0)
    with pytest.raises(ContextLineageError) as stale:
        h.authority.create_anchor_set(anchor_set, expected_anchor_set_generation=0)
    assert stale.value.code is ContextLineageErrorCode.STALE_ANCHOR_SET_GENERATION
    generation_two = seal_anchor_set(replace(anchor_set, anchor_set_generation=2, updated_at_ms=anchor_set.updated_at_ms + 1))
    assert h.authority.create_anchor_set(generation_two, expected_anchor_set_generation=1).anchor_set_generation == 2


@pytest.mark.parametrize(
    "loss_class",
    [ContextLossClass.DECLARED_SUMMARY, ContextLossClass.OMITTED_BY_POLICY, ContextLossClass.EVICTED_BY_BUDGET],
)
def test_pinned_anchor_cannot_be_lossily_replaced_omitted_or_evicted(loss_class):
    h, (item,), anchor_set = build_anchor_harness((AnchorClass.CURRENT_GOAL_IDENTITY,))
    h.authority.create_anchor_set(anchor_set, expected_anchor_set_generation=0)
    with pytest.raises(ContextValidationError):
        make_loss(item, loss_class=loss_class, pinned=True)


def test_anchor_removal_requires_new_generation_and_authoritative_source_invalidation_record():
    h, items, anchor_set = build_anchor_harness((AnchorClass.CURRENT_GOAL_IDENTITY, AnchorClass.UNRESOLVED_QUESTION))
    h.authority.create_anchor_set(anchor_set, expected_anchor_set_generation=0)
    reduced = seal_anchor_set(replace(anchor_set, anchor_set_generation=2, anchors=(anchor_set.anchors[0],), updated_at_ms=anchor_set.updated_at_ms + 1))
    with pytest.raises(ContextLineageError) as silent:
        h.authority.create_anchor_set(reduced, expected_anchor_set_generation=1)
    assert silent.value.code is ContextLineageErrorCode.SILENT_LOSS_FORBIDDEN

    descriptor = h.source_truth.read_source(PROFILE, PROJECT, items[1].source_id)
    assert descriptor is not None
    h.source_truth.set_source(replace(descriptor, retention_state=SourceRetentionState.UNAVAILABLE))
    h.authority.synchronize_source(PROFILE, PROJECT, items[1].source_id, expected_source_generation=1)
    loss = h.authority.snapshot(PROFILE, PROJECT).loss_records[-1]
    assert h.authority.create_anchor_set(
        reduced,
        expected_anchor_set_generation=1,
        removed_anchor_loss_record_ids=(loss.loss_record_id,),
    ).anchor_set_generation == 2


def test_summary_may_accompany_but_never_replace_a_pinned_source_reference():
    from tests.parallel_product_body_013_fixtures import make_derived_item

    h, (item,), anchor_set = build_anchor_harness((AnchorClass.CURRENT_GOAL_IDENTITY,))
    h.authority.create_anchor_set(anchor_set, expected_anchor_set_generation=0)
    summary = make_derived_item((item,), lossy=True, item_id="item.summary")
    h.authority.create_derived_item(summary)
    snapshot = h.authority.snapshot(PROFILE, PROJECT)
    assert snapshot.anchor_sets[-1].anchors[0].context_item_id == item.context_item_id
    assert h.authority.current_item(PROFILE, PROJECT, summary.context_item_id).pinned_anchor_class is None


def test_anchor_item_integrity_generation_source_hash_and_class_are_exact():
    h, (item,), anchor_set = build_anchor_harness((AnchorClass.CURRENT_GOAL_IDENTITY,))
    anchor = anchor_set.anchors[0]
    variants = (
        replace(anchor, item_generation=2),
        replace(anchor, item_integrity_digest="f" * 64),
        replace(anchor, source_hash="e" * 64),
        replace(anchor, anchor_class=AnchorClass.ACCEPTANCE_CRITERIA),
    )
    for variant in variants:
        candidate = seal_anchor_set(replace(anchor_set, anchors=(variant,)))
        with pytest.raises(ContextLineageError):
            h.authority.create_anchor_set(candidate, expected_anchor_set_generation=0)
