# SPDX-License-Identifier: MPL-2.0
"""Task013 trajectory, retention, isolation, crash/restart, and privacy tests."""
from __future__ import annotations

from dataclasses import replace

import pytest

from core.context_lineage_authority import ContextLineageAuthorityV1, ContextLineageError, ContextLineageErrorCode, InjectedContextCrash
from schemas.context_lineage_schema import (
    ContextItemState,
    ContextLimitsV1,
    ContextTrajectoryEventV1,
    ContextValidationError,
    DistillationEligibility,
    SourceRetentionState,
    TrajectoryCompletionClass,
    canonical_context_json,
)
from tests.parallel_product_body_013_fixtures import (
    NOW_MS,
    PROFILE,
    PROJECT,
    make_authoritative_item,
    make_derived_item,
    make_episode,
    make_event,
    make_harness,
    make_source,
)


def registered_context(h):
    source = h.source_truth.read_source(PROFILE, PROJECT, "source.goal")
    assert source is not None
    root = make_authoritative_item(source, anchor_class=None)
    h.authority.register_source_reference(root)
    return root


def test_trajectory_episode_event_references_are_bounded_metadata_only_and_restart_safe():
    h = make_harness()
    root = registered_context(h)
    episode = make_episode()
    h.authority.create_trajectory_episode(episode)
    event = make_event(context_item_ids=(root.context_item_id,))
    updated = h.authority.append_trajectory_event(PROFILE, PROJECT, event, expected_episode_generation=1)
    assert updated.episode_generation == 2
    assert updated.events == (event,)
    assert updated.events[0].distillation_eligibility == (DistillationEligibility.PROCEDURE_CANDIDATE,)
    assert "synthetic content" not in canonical_context_json(updated)
    restarted = ContextLineageAuthorityV1(h.storage, h.source_truth, clock_ms=h.clock)
    assert restarted.snapshot(PROFILE, PROJECT).trajectory_episodes[-1] == updated


def test_trajectory_supports_action_retry_effect_output_verifier_resource_completion_and_failure_references():
    h = make_harness()
    h.authority.create_trajectory_episode(make_episode())
    event = make_event()
    completed = replace(
        event,
        completion_classification=TrajectoryCompletionClass.FAILED_REFERENCE,
        failure_classification_reference="failure-ref:synthetic",
        distillation_eligibility=(
            DistillationEligibility.FAILURE_PATTERN,
            DistillationEligibility.TOOL_GAP,
            DistillationEligibility.RESOURCE_PATTERN,
        ),
    )
    updated = h.authority.append_trajectory_event(PROFILE, PROJECT, completed, expected_episode_generation=1)
    row = updated.events[0]
    assert row.action_references and row.wait_retry_recovery_references
    assert row.authorization_effect_receipt_references and row.output_hashes
    assert row.verifier_result_references and row.resource_metric_references
    assert row.failure_classification_reference


def test_trajectory_generation_event_count_and_unknown_context_reference_fail_closed():
    limits = ContextLimitsV1(max_trajectory_events_per_episode=1)
    h = make_harness(limits=limits)
    h.authority.create_trajectory_episode(make_episode())
    with pytest.raises(ContextLineageError) as stale:
        h.authority.append_trajectory_event(PROFILE, PROJECT, make_event(generation=2), expected_episode_generation=1)
    assert stale.value.code is ContextLineageErrorCode.STALE_TRAJECTORY_GENERATION
    with pytest.raises(ContextLineageError) as unknown:
        h.authority.append_trajectory_event(PROFILE, PROJECT, make_event(context_item_ids=("item.unknown",)), expected_episode_generation=1)
    assert unknown.value.code is ContextLineageErrorCode.UNKNOWN_ITEM
    h.authority.append_trajectory_event(PROFILE, PROJECT, make_event(), expected_episode_generation=1)
    with pytest.raises(ContextLineageError) as bounded:
        h.authority.append_trajectory_event(PROFILE, PROJECT, make_event(generation=2, event_id="event.second"), expected_episode_generation=2)
    assert bounded.value.code is ContextLineageErrorCode.CAPACITY_EXHAUSTED




def test_trajectory_profile_project_isolation_and_no_active_work_mutation_surface():
    h = make_harness()
    h.authority.create_trajectory_episode(make_episode())
    with pytest.raises(ContextLineageError):
        h.authority.append_trajectory_event("profile:other", PROJECT, make_event(), expected_episode_generation=1)
    with pytest.raises(ContextLineageError):
        h.authority.append_trajectory_event(PROFILE, "project:other", make_event(), expected_episode_generation=1)
    assert not hasattr(h.authority, "mutate_work_graph")
    assert not hasattr(h.authority, "grant_permission")
    assert not hasattr(h.authority, "finalize_goal")
    assert not hasattr(h.authority, "create_model_session")


def test_trajectory_retention_delete_tombstone_and_no_resurrection():
    h = make_harness()
    h.authority.create_trajectory_episode(make_episode(expires_at_ms=NOW_MS + 5))
    h.clock.advance(10)
    assert h.authority.expire_trajectory(PROFILE, PROJECT, now_ms=h.clock()) == ("episode.fixture",)
    episode = h.authority.snapshot(PROFILE, PROJECT).trajectory_episodes[-1]
    assert episode.delete_tombstone and episode.events == ()
    restarted = ContextLineageAuthorityV1(h.storage, h.source_truth, clock_ms=h.clock)
    with pytest.raises(ContextLineageError) as resurrection:
        restarted.create_trajectory_episode(make_episode())
    assert resurrection.value.code is ContextLineageErrorCode.NO_RESURRECTION


def test_derived_retention_expiry_records_loss_and_never_deletes_authoritative_source():
    h = make_harness()
    root = registered_context(h)
    child = make_derived_item((root,), expires_at_ms=NOW_MS + 5)
    h.authority.create_derived_item(child)
    assert h.authority.expire_derived(PROFILE, PROJECT, now_ms=NOW_MS + 10) == (child.context_item_id,)
    assert h.authority.current_item(PROFILE, PROJECT, child.context_item_id).state is ContextItemState.EXPIRED
    assert h.authority.current_item(PROFILE, PROJECT, root.context_item_id).state is ContextItemState.CURRENT
    assert h.source_truth.read_source(PROFILE, PROJECT, root.source_id) is not None
    assert h.authority.snapshot(PROFILE, PROJECT).loss_records[-1].reason_reference == "DERIVED_RETENTION_EXPIRED"


def test_storage_payload_tamper_and_cross_profile_payload_substitution_fail_closed_on_restart():
    h = make_harness()
    registered_context(h)
    h.storage.tamper()
    restarted = ContextLineageAuthorityV1(h.storage, h.source_truth, clock_ms=h.clock)
    with pytest.raises(ContextLineageError) as digest:
        restarted.snapshot(PROFILE, PROJECT)
    assert digest.value.code is ContextLineageErrorCode.STORAGE_CORRUPTION

    h2 = make_harness()
    registered_context(h2)
    h2.storage.tamper(preserve_hash=True)
    restarted2 = ContextLineageAuthorityV1(h2.storage, h2.source_truth, clock_ms=h2.clock)
    with pytest.raises(ContextLineageError) as structure:
        restarted2.snapshot(PROFILE, PROJECT)
    assert structure.value.code is ContextLineageErrorCode.STORAGE_CORRUPTION


@pytest.mark.parametrize(
    "boundary,operation",
    [
        ("BEFORE_SOURCE_DESCRIPTOR_CONSUMPTION", "register"),
        ("BEFORE_LINEAGE_ITEM_PERSISTENCE", "register"),
        ("AFTER_LINEAGE_PERSISTENCE_BEFORE_ACKNOWLEDGMENT", "register"),
        ("AFTER_TEMP_CONTEXT_WRITE_BEFORE_ATOMIC_PROMOTION", "register"),
        ("BEFORE_DERIVED_CHILD_PERSISTENCE", "derived"),
        ("AFTER_DERIVED_CHILD_PERSISTENCE_BEFORE_ACKNOWLEDGMENT", "derived"),
        ("DURING_TRAJECTORY_EVENT_PERSISTENCE", "trajectory"),
        ("AFTER_TRAJECTORY_EVENT_PERSISTENCE", "trajectory"),
    ],
)
def test_crash_restart_boundaries_are_atomic_idempotent_and_leave_zero_temporary_bytes(boundary, operation):
    h = make_harness()
    source = h.source_truth.read_source(PROFILE, PROJECT, "source.goal")
    assert source is not None
    root = make_authoritative_item(source, anchor_class=None)
    if operation != "register":
        h.authority.register_source_reference(root)
    if operation == "trajectory":
        h.authority.create_trajectory_episode(make_episode())
    with pytest.raises((InjectedContextCrash, ContextLineageError)):
        if operation == "register":
            h.authority.register_source_reference(root, fail_at=boundary)
        elif operation == "derived":
            h.authority.create_derived_item(make_derived_item((root,)), fail_at=boundary)
        else:
            h.authority.append_trajectory_event(PROFILE, PROJECT, make_event(), expected_episode_generation=1, fail_at=boundary)
    restarted = ContextLineageAuthorityV1(h.storage, h.source_truth, clock_ms=h.clock)
    snapshot = restarted.snapshot(PROFILE, PROJECT)
    assert h.storage.temporary_bytes == 0
    if boundary.startswith("AFTER_") and "TEMP" not in boundary:
        assert snapshot.storage_generation >= 1


def test_distillation_labels_are_declarative_only_and_cannot_activate_or_rewrite_work():
    h = make_harness()
    h.authority.create_trajectory_episode(make_episode())
    labels = tuple(DistillationEligibility)
    event = replace(make_event(), distillation_eligibility=labels)
    updated = h.authority.append_trajectory_event(PROFILE, PROJECT, event, expected_episode_generation=1)
    assert updated.events[0].distillation_eligibility == labels
    assert h.authority.MINTED_AUTHORITY == "NONE"
