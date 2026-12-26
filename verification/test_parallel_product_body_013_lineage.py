# SPDX-License-Identifier: MPL-2.0
"""Task013 source truth, lineage DAG, classification, and loss-accounting tests."""
from __future__ import annotations

from dataclasses import replace

import pytest

from core.context_lineage_authority import ContextLineageError, ContextLineageErrorCode
from schemas.context_lineage_schema import (
    AnchorClass,
    ContextItemState,
    ContextLimitsV1,
    ContextLossClass,
    ContextRecordClass,
    ContextTier,
    ContextValidationError,
    RedactionClass,
    SourceRetentionState,
    seal_context_item,
)
from tests.parallel_product_body_013_fixtures import (
    PROFILE,
    PROJECT,
    make_authoritative_item,
    make_derived_item,
    make_harness,
    make_loss,
    make_source,
)


def register(harness, descriptor=None, **kwargs):
    descriptor = descriptor or make_source()
    harness.source_truth.set_source(descriptor)
    item = make_authoritative_item(descriptor, **kwargs)
    harness.authority.register_source_reference(item)
    return item


def test_context_tiers_and_loss_classes_are_exact_permanent_policy_sets():
    assert {item.value for item in ContextTier} == {
        "GOAL_AND_ACCEPTANCE", "SAFETY_PERMISSION_AND_EFFECT", "ACTIVE_WORK_GRAPH",
        "USER_PROJECT_CONTEXT", "RETRIEVED_SOURCES", "DURABLE_MEMORY",
        "SKILLS_AND_WORKFLOWS", "TOOL_SCHEMAS", "CONVERSATION_TRANSCRIPT",
        "EPHEMERAL_SCRATCH",
    }
    assert {item.value for item in ContextLossClass} == {
        "LOSSLESS_REFERENCE", "LOSSLESS_CANONICALIZATION", "DECLARED_SUMMARY",
        "OMITTED_BY_POLICY", "EVICTED_BY_BUDGET", "CORRUPT_OR_UNAVAILABLE",
    }


def test_authoritative_reference_requires_independent_exact_source_truth():
    source = make_source()
    h = make_harness(sources=(source,))
    item = make_authoritative_item(source)
    assert h.authority.register_source_reference(item) == item
    assert h.authority.current_item(PROFILE, PROJECT, item.context_item_id).integrity_valid()


@pytest.mark.parametrize(
    "mutation",
    [
        lambda item: replace(item, source_reference="vault-ref:swapped"),
        lambda item: replace(item, source_generation=2),
        lambda item: replace(item, source_hash="f" * 64),
        lambda item: replace(item, source_class="FORGED_CLASS"),
        lambda item: replace(item, retention_reference="retention-ref:forged"),
        lambda item: replace(item, redaction_class=RedactionClass.PUBLIC_REFERENCE),
    ],
)
def test_source_reference_generation_hash_class_retention_and_redaction_tamper_fail_closed(mutation):
    source = make_source()
    h = make_harness(sources=(source,))
    item = seal_context_item(mutation(make_authoritative_item(source)))
    with pytest.raises(ContextLineageError) as exc:
        h.authority.register_source_reference(item)
    assert exc.value.code is ContextLineageErrorCode.SOURCE_TRUTH_MISMATCH


def test_missing_deleted_expired_and_cross_scope_sources_cannot_be_claimed_current():
    source = make_source()
    h = make_harness(sources=())
    with pytest.raises(ContextLineageError) as missing:
        h.authority.register_source_reference(make_authoritative_item(source))
    assert missing.value.code is ContextLineageErrorCode.SOURCE_UNAVAILABLE

    for state, deletion_generation in ((SourceRetentionState.DELETED, 1), (SourceRetentionState.EXPIRED, 0)):
        descriptor = make_source(retention_state=state, deletion_generation=deletion_generation)
        h = make_harness(sources=(descriptor,))
        with pytest.raises(ContextLineageError) as rejected:
            h.authority.register_source_reference(make_authoritative_item(descriptor))
        assert rejected.value.code is ContextLineageErrorCode.SOURCE_NOT_CURRENT


def test_lossless_and_multi_parent_lineage_is_deterministic():
    sources = (make_source("source.a"), make_source("source.b"))
    h = make_harness(sources=sources)
    a = register(h, sources[0], item_id="item.a", anchor_class=None)
    b = register(h, sources[1], item_id="item.b", anchor_class=None)
    child = make_derived_item((b, a), item_id="item.multi")
    h.authority.create_derived_item(child)
    assert tuple(ref.context_item_id for ref in child.parent_refs) == ("item.a", "item.b")
    assert child.lineage_depth == 1


def test_declared_summary_is_supplemental_and_cannot_claim_authority():
    h = make_harness()
    parent = register(h, anchor_class=None)
    summary = make_derived_item((parent,), lossy=True, item_id="item.summary")
    assert summary.record_class is ContextRecordClass.LOSSY_DERIVED
    assert summary.loss_class is ContextLossClass.DECLARED_SUMMARY
    assert not summary.source_reference
    assert summary.parent_refs[0].context_item_id == parent.context_item_id
    h.authority.create_derived_item(summary)


def test_derived_record_cannot_silently_promote_to_authoritative_truth():
    h = make_harness()
    parent = register(h, anchor_class=None)
    child = make_derived_item((parent,))
    with pytest.raises(ContextValidationError):
        replace(
            child,
            record_class=ContextRecordClass.AUTHORITATIVE_SOURCE_REFERENCE,
            source_id=parent.source_id,
            source_reference=parent.source_reference,
            source_generation=parent.source_generation,
            source_hash=parent.source_hash,
            source_class=parent.source_class,
        )


def test_unknown_self_stale_and_tampered_parents_are_rejected():
    h = make_harness()
    parent = register(h, anchor_class=None)
    child = make_derived_item((parent,))
    variants = [
        replace(child, parent_refs=(replace(child.parent_refs[0], context_item_id="item.unknown"),)),
        replace(child, parent_refs=(replace(child.parent_refs[0], context_item_id=child.context_item_id),)),
        replace(child, parent_refs=(replace(child.parent_refs[0], item_generation=2),)),
        replace(child, parent_refs=(replace(child.parent_refs[0], item_integrity_digest="f" * 64),)),
        replace(child, parent_refs=(replace(child.parent_refs[0], source_hash="e" * 64),)),
    ]
    for variant in variants:
        with pytest.raises(ContextLineageError):
            h.authority.create_derived_item(seal_context_item(variant))


def test_duplicate_item_id_conflicting_content_is_rejected_but_retry_is_idempotent():
    h = make_harness()
    parent = register(h, anchor_class=None)
    assert h.authority.register_source_reference(parent) == parent
    conflicting = seal_context_item(replace(parent, used_by_goal_id="goal.conflict"))
    with pytest.raises(ContextLineageError) as exc:
        h.authority.register_source_reference(conflicting)
    assert exc.value.code is ContextLineageErrorCode.DUPLICATE_ITEM_CONFLICT


def test_lineage_depth_and_parent_count_are_bounded():
    limits = ContextLimitsV1(max_lineage_depth=2, max_parents_per_item=2)
    h = make_harness(limits=limits)
    root = register(h, anchor_class=None)
    one = make_derived_item((root,), item_id="item.one")
    two = make_derived_item((one,), item_id="item.two")
    h.authority.create_derived_item(one)
    h.authority.create_derived_item(two)
    too_deep = make_derived_item((two,), item_id="item.three")
    with pytest.raises(ContextLineageError) as depth:
        h.authority.create_derived_item(too_deep)
    assert depth.value.code is ContextLineageErrorCode.CAPACITY_EXHAUSTED

    sources = tuple(make_source(f"source.{i}") for i in range(3))
    h2 = make_harness(sources=sources, limits=limits)
    roots = tuple(register(h2, source, item_id=f"item.{i}", anchor_class=None) for i, source in enumerate(sources))
    with pytest.raises(ContextLineageError) as count:
        h2.authority.create_derived_item(make_derived_item(roots, item_id="item.too-many"))
    assert count.value.code is ContextLineageErrorCode.CAPACITY_EXHAUSTED


def test_explicit_eviction_records_loss_and_invalidates_unpinned_item():
    h = make_harness()
    parent = register(h, anchor_class=None)
    child = make_derived_item((parent,))
    h.authority.create_derived_item(child)
    loss = make_loss(child)
    h.authority.record_loss(loss)
    current = h.authority.current_item(PROFILE, PROJECT, child.context_item_id)
    assert current.state is ContextItemState.INVALIDATED
    snapshot = h.authority.snapshot(PROFILE, PROJECT)
    assert snapshot.loss_records[-1] == loss


def test_unknown_loss_class_and_raw_secret_references_are_rejected_at_schema_boundary():
    h = make_harness()
    parent = register(h, anchor_class=None)
    child = make_derived_item((parent,))
    with pytest.raises(ValueError):
        replace(make_loss(child), loss_class="UNKNOWN_LOSS")
    with pytest.raises(ContextValidationError):
        replace(child, reconstruction_pointer="password=super-secret")


def test_cross_profile_and_cross_project_source_substitution_fail_closed():
    source = make_source()
    h = make_harness(sources=(source,))
    for item in (
        make_authoritative_item(source, owner_profile="profile:other"),
        make_authoritative_item(source, project_scope="project:other"),
    ):
        with pytest.raises(ContextLineageError):
            h.authority.register_source_reference(item)


def test_source_generation_advance_invalidates_entire_descendant_dag_without_rewriting_history():
    h = make_harness()
    root = register(h, anchor_class=None)
    child = make_derived_item((root,), item_id="item.child")
    grandchild = make_derived_item((child,), item_id="item.grandchild")
    h.authority.create_derived_item(child)
    h.authority.create_derived_item(grandchild)
    advanced = make_source(generation=2)
    h.source_truth.set_source(advanced)
    affected = h.authority.synchronize_source(PROFILE, PROJECT, root.source_id, expected_source_generation=1)
    assert affected == ("item.child", "item.goal", "item.grandchild")
    snapshot = h.authority.snapshot(PROFILE, PROJECT)
    assert len(snapshot.lineage_items) == 6
    assert all(h.authority.current_item(PROFILE, PROJECT, item_id).state is ContextItemState.RECONSTRUCTION_REQUIRED for item_id in affected)
    assert snapshot.loss_records[-1].reason_reference == "SOURCE_GENERATION_OR_HASH_ADVANCED"


def test_metadata_owner_has_no_polling_model_network_or_other_authority_activity():
    h = make_harness()
    assert h.authority.has_background_polling_model_or_network_activity() is False
    assert h.authority.MODEL_OR_SEMANTIC_ACTIVITY == "NONE"
    assert h.authority.MINTED_AUTHORITY == "NONE"
