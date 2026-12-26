# SPDX-License-Identifier: MPL-2.0
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
from threading import Barrier, Thread

import pytest

from core.cancellation_reporting import (
    CancellationReportingBridge,
    CancellationReportingError,
)
from core.interruption_cancellation_coordinator import InterruptionCancellationCoordinator
from core.manager_runtime_feedback import ManagerRuntimeFeedbackAdapter
from core.runtime_event_bus import RuntimeEventBus
from schemas.cancellation_contract import (
    CancellationAction,
    CancellationCapability,
    CancellationDiagnosticCode,
    CancellationRequest,
    CancellationRequestReasonCode,
    CancellationResult,
    CancellationResultReasonCode,
    CancellationScope,
    CancellationSource,
    CancellationState,
    CancellationTarget,
    CancellationTargetSelector,
    CancellationTargetState,
)
from schemas.runtime_event_schema import (
    CANCELLATION_EVENT_PAYLOAD_FIELDS,
    RuntimeEvent,
    RuntimeEventType,
)
from schemas.ui_runtime_state_schema import UiCancellationStatus, UiRuntimeStateSnapshot


NOW = datetime(2026, 7, 15, 8, 0, tzinfo=timezone.utc)


def result(
    state: CancellationState = CancellationState.CANCELLED,
    *,
    action: CancellationAction = CancellationAction.CANCEL,
    scope: CancellationScope = CancellationScope.TASK,
    request_id: str = "internal_request_123",
    public_reference: str = "cancel_public_123",
    target_count: int = 1,
    signal: bool | None = None,
    acknowledged: bool | None = None,
    effect: bool | None = None,
) -> CancellationResult:
    defaults = {
        CancellationState.REQUESTED: (False, False, False, CancellationTargetState.ACTIVE, CancellationResultReasonCode.REQUEST_RECORDED),
        CancellationState.RESOLVING_TARGET: (False, False, False, CancellationTargetState.ACTIVE, CancellationResultReasonCode.TARGET_RESOLVED),
        CancellationState.ACCEPTED: (True, False, False, CancellationTargetState.CANCELLATION_REQUESTED, CancellationResultReasonCode.SIGNAL_ACCEPTED),
        CancellationState.CANCELLING: (True, False, False, CancellationTargetState.CANCELLATION_REQUESTED, CancellationResultReasonCode.SIGNAL_ACCEPTED),
        CancellationState.PAUSING: (True, False, False, CancellationTargetState.PAUSE_REQUESTED, CancellationResultReasonCode.SIGNAL_ACCEPTED),
        CancellationState.RESUMING: (True, False, False, CancellationTargetState.RESUME_REQUESTED, CancellationResultReasonCode.SIGNAL_ACCEPTED),
        CancellationState.PAUSED: (True, True, True, CancellationTargetState.PAUSED, CancellationResultReasonCode.EFFECT_OBSERVED),
        CancellationState.CANCELLED: (True, True, True, CancellationTargetState.CANCELLED, CancellationResultReasonCode.EFFECT_OBSERVED),
        CancellationState.COMPLETED_BEFORE_CANCEL: (False, False, False, CancellationTargetState.COMPLETED, CancellationResultReasonCode.ALREADY_COMPLETED),
        CancellationState.UNSUPPORTED: (False, False, False, CancellationTargetState.UNSUPPORTED, CancellationResultReasonCode.CAPABILITY_UNSUPPORTED),
        CancellationState.REJECTED: (False, False, False, CancellationTargetState.REJECTED, CancellationResultReasonCode.OWNERSHIP_UNVERIFIED),
        CancellationState.TIMED_OUT: (True, False, False, CancellationTargetState.TIMED_OUT, CancellationResultReasonCode.DEADLINE_EXPIRED),
        CancellationState.FAILED: (True, False, False, CancellationTargetState.FAILED, CancellationResultReasonCode.ADAPTER_FAILED),
    }
    default_signal, default_ack, default_effect, target_state, reason = defaults[state]
    signal = default_signal if signal is None else signal
    acknowledged = default_ack if acknowledged is None else acknowledged
    effect = default_effect if effect is None else effect
    accepted_at = NOW + timedelta(seconds=1) if state in {
        CancellationState.ACCEPTED,
        CancellationState.CANCELLING,
        CancellationState.PAUSING,
        CancellationState.PAUSED,
        CancellationState.RESUMING,
        CancellationState.CANCELLED,
        CancellationState.TIMED_OUT,
        CancellationState.FAILED,
    } else None
    acknowledged_at = NOW + timedelta(seconds=2) if acknowledged else None
    finished_at = NOW + timedelta(seconds=3) if state in {
        CancellationState.PAUSED,
        CancellationState.CANCELLED,
        CancellationState.COMPLETED_BEFORE_CANCEL,
        CancellationState.UNSUPPORTED,
        CancellationState.REJECTED,
        CancellationState.TIMED_OUT,
        CancellationState.FAILED,
    } else None
    return CancellationResult(
        cancellation_request_id=request_id,
        public_reference=public_reference,
        action=action,
        scope=scope,
        resolved_operation_ids=tuple(f"private_operation_{index}" for index in range(target_count)),
        state=state,
        target_state=target_state,
        signal_delivered=signal,
        target_acknowledged=acknowledged,
        effect_observed=effect,
        requested_at=NOW,
        accepted_at=accepted_at,
        acknowledged_at=acknowledged_at,
        finished_at=finished_at,
        reason_code=reason,
        unsupported_capability=(
            CancellationCapability.CANCEL if state is CancellationState.UNSUPPORTED else None
        ),
        diagnostic_codes=(
            CancellationDiagnosticCode.EFFECT_OBSERVED
            if effect
            else CancellationDiagnosticCode.SIGNAL_DELIVERED
            if signal
            else CancellationDiagnosticCode.SIGNAL_NOT_DELIVERED,
        ),
    )


def event_types(outcome) -> list[str]:
    return [event.event_type for event in outcome.events]




def test_exact_event_enum_values_and_bounded_payload() -> None:
    expected = {
        "cancellation_requested", "cancellation_accepted", "cancellation_signal_delivered",
        "cancellation_acknowledged", "cancellation_effect_observed", "cancellation_completed",
        "cancellation_unsupported", "cancellation_rejected", "cancellation_timed_out",
        "cancellation_failed", "cancellation_late_acknowledgement",
    }
    assert {item.value for item in RuntimeEventType if item.name.startswith("CANCELLATION_")} == expected
    outcome = CancellationReportingBridge(event_bus=RuntimeEventBus(deduplication_window=0)).report_result(result())
    assert event_types(outcome) == [
        "cancellation_requested", "cancellation_accepted", "cancellation_signal_delivered",
        "cancellation_acknowledged", "cancellation_effect_observed", "cancellation_completed",
    ]
    assert [event.payload["transition_sequence"] for event in outcome.events] == list(range(1, 7))
    assert all(set(event.payload) == CANCELLATION_EVENT_PAYLOAD_FIELDS for event in outcome.events)


def test_payload_status_ui_and_audit_exclude_forbidden_data() -> None:
    raw = result(request_id="secret_request_id", target_count=2)
    outcome = CancellationReportingBridge().report_result(raw)
    encoded = json.dumps({
        "status": outcome.status.to_dict(),
        "ui": outcome.ui_projection.to_dict(),
        "audits": [item.to_dict() for item in outcome.audit_records],
        "events": [item.to_dict() for item in outcome.events],
    }).lower()
    for forbidden in (
        "secret_request_id", "private_operation_0", "operation_id", "request_id", "execution_id",
        "c:\\", "https://", "pid", "transcript", "prompt", "screenshot", "ocr", "exception",
        "traceback", "callback", "resource_handle", "metadata",
    ):
        assert forbidden not in encoded


@pytest.mark.parametrize(
    ("state", "terminal_event"),
    [
        (CancellationState.UNSUPPORTED, "cancellation_unsupported"),
        (CancellationState.REJECTED, "cancellation_rejected"),
        (CancellationState.TIMED_OUT, "cancellation_timed_out"),
        (CancellationState.FAILED, "cancellation_failed"),
    ],
)
def test_truthful_terminal_events_without_fabricated_transitions(state, terminal_event) -> None:
    outcome = CancellationReportingBridge().report_result(result(state))
    assert event_types(outcome)[-1] == terminal_event
    if state in {CancellationState.UNSUPPORTED, CancellationState.REJECTED}:
        assert event_types(outcome) == ["cancellation_requested", terminal_event]
        assert not any(event.payload["signal_delivered"] for event in outcome.events)
    assert "cancellation_effect_observed" not in event_types(outcome)


def test_duplicate_suppression_and_terminal_to_nonterminal_rejection() -> None:
    bridge = CancellationReportingBridge(event_bus=RuntimeEventBus(deduplication_window=0))
    first = bridge.report_result(result())
    duplicate = bridge.report_result(result())
    assert len(first.events) == 6 and duplicate.events == ()
    with pytest.raises(CancellationReportingError, match="terminal_transition_rejected"):
        bridge.report_result(result(CancellationState.CANCELLING))


def test_progressive_results_publish_only_new_transitions() -> None:
    bridge = CancellationReportingBridge(event_bus=RuntimeEventBus(deduplication_window=0))
    first = bridge.report_result(result(CancellationState.CANCELLING))
    final = bridge.report_result(result(CancellationState.CANCELLED))
    assert event_types(first) == [
        "cancellation_requested", "cancellation_accepted", "cancellation_signal_delivered"
    ]
    assert event_types(final) == [
        "cancellation_acknowledged", "cancellation_effect_observed", "cancellation_completed"
    ]
    assert [event.payload["transition_sequence"] for event in first.events + final.events] == list(range(1, 7))


def test_late_acknowledgement_is_distinct_and_does_not_rewrite_timeout() -> None:
    timed_out = result(CancellationState.TIMED_OUT)
    bus = RuntimeEventBus(deduplication_window=0)
    bridge = CancellationReportingBridge(event_bus=bus)
    bridge.report_result(timed_out)
    assert bridge.report_late_acknowledgement(
        timed_out, effect_observed=True, observed_at=NOW + timedelta(seconds=10)
    )
    assert not bridge.report_late_acknowledgement(
        timed_out, effect_observed=True, observed_at=NOW + timedelta(seconds=11)
    )
    assert bus.history[-1].event_type == "cancellation_late_acknowledgement"
    status = bridge.get_status(timed_out.public_reference).status
    assert status is not None and status.state == "TIMED_OUT" and status.terminal


def test_subscriber_failure_is_isolated_and_callback_is_outside_reporting_lock() -> None:
    bus = RuntimeEventBus(deduplication_window=0)
    bridge = CancellationReportingBridge(event_bus=bus)
    received: list[str] = []

    def failing(event) -> None:
        assert not bridge._lock._is_owned()
        raise RuntimeError("C:\\private\\secret.txt https://secret")

    bus.subscribe("cancellation_completed", failing)
    bus.subscribe("cancellation_completed", lambda event: received.append(event.event_type))
    outcome = bridge.report_result(result())
    assert received == ["cancellation_completed"]
    assert "publication_succeeded" in outcome.reporting_codes


class _FailingBus:
    def publish(self, event) -> bool:
        raise RuntimeError("private exception with PID 123")


def test_publication_failure_and_event_bus_unavailable_do_not_change_truth() -> None:
    authoritative = result()
    failed = CancellationReportingBridge(event_bus=_FailingBus()).report_result(authoritative)
    absent = CancellationReportingBridge().report_result(authoritative)
    assert authoritative.state is CancellationState.CANCELLED
    assert failed.status.state == "CANCELLED" and "publication_failed" in failed.reporting_codes
    assert absent.status.state == "CANCELLED" and "event_bus_unavailable" in absent.reporting_codes


def test_safe_exact_status_lookup_recent_order_and_unknown_reference() -> None:
    bridge = CancellationReportingBridge(retention_limit=4, recent_query_limit=3)
    for index in range(3):
        bridge.report_result(result(public_reference=f"cancel_public_{index}", request_id=f"req_{index}"))
    assert bridge.get_status("cancel_public_1").found
    missing = bridge.get_status("cancel_missing")
    assert not missing.found and missing.reason_code == "not_found"
    assert [item.public_reference for item in bridge.list_recent(2)] == ["cancel_public_2", "cancel_public_1"]
    with pytest.raises(ValueError):
        bridge.list_recent(4)
    with pytest.raises(ValueError):
        bridge.get_status("cancel public")


def test_terminal_records_prune_oldest_first_and_active_records_are_not_evicted() -> None:
    bridge = CancellationReportingBridge(retention_limit=2)
    bridge.report_result(result(public_reference="cancel_terminal_1", request_id="req_1"))
    bridge.report_result(result(CancellationState.CANCELLING, public_reference="cancel_active", request_id="req_2"))
    bridge.report_result(result(public_reference="cancel_terminal_2", request_id="req_3"))
    assert not bridge.get_status("cancel_terminal_1").found
    assert bridge.get_status("cancel_active").found

    active_only = CancellationReportingBridge(retention_limit=1)
    active_only.report_result(result(CancellationState.CANCELLING, public_reference="cancel_active_1"))
    with pytest.raises(CancellationReportingError, match="active_retention_limit"):
        active_only.report_result(result(CancellationState.CANCELLING, public_reference="cancel_active_2", request_id="req_2"))
    assert active_only.get_status("cancel_active_1").found


@pytest.mark.parametrize(
    ("value", "category", "forbidden"),
    [
        (result(action=CancellationAction.STOP_SPEAKING, scope=CancellationScope.SPEECH), "speech_stopped", "requested"),
        (result(CancellationState.CANCELLING), "action_cancel_requested", "cancelled"),
        (result(CancellationState.TIMED_OUT), "timed_out", "stopped"),
        (result(CancellationState.COMPLETED_BEFORE_CANCEL), "nothing_active", "cancelled"),
        (result(CancellationState.REJECTED), "rejected", "cancelled"),
        (result(CancellationState.UNSUPPORTED), "unsupported", "cancelled"),
    ],
)
def test_fixed_manager_categories_never_overstate(value, category, forbidden) -> None:
    feedback = ManagerRuntimeFeedbackAdapter().cancellation_feedback(value)
    assert feedback.category.value == category
    assert forbidden not in feedback.message.lower()


def test_workflow_and_mixed_aggregate_feedback_are_conservative() -> None:
    workflow = result(scope=CancellationScope.WORKFLOW)
    mixed = result(CancellationState.FAILED, target_count=3, signal=True)
    adapter = ManagerRuntimeFeedbackAdapter()
    assert adapter.cancellation_feedback(workflow).category.value == "workflow_cancelled"
    partial = adapter.cancellation_feedback(mixed)
    assert partial.category.value == "partially_completed"
    assert "cancelled" not in partial.message.lower()


def test_requested_pause_and_resume_feedback_do_not_fabricate_failure() -> None:
    adapter = ManagerRuntimeFeedbackAdapter()
    requested = adapter.cancellation_feedback(result(CancellationState.REQUESTED))
    paused = adapter.cancellation_feedback(
        result(CancellationState.PAUSED, action=CancellationAction.PAUSE)
    )
    resuming = adapter.cancellation_feedback(
        result(CancellationState.RESUMING, action=CancellationAction.RESUME)
    )
    assert requested.message == "Cancellation request received."
    assert paused.message == "Pause completed." and paused.terminal
    assert resuming.message == "Resume requested."
    assert all("failed" not in item.message.lower() for item in (requested, paused, resuming))


def test_ui_projection_and_schema_contain_public_identity_only() -> None:
    outcome = CancellationReportingBridge().report_result(result())
    ui = UiCancellationStatus(**outcome.ui_projection.to_dict())
    snapshot = UiRuntimeStateSnapshot(
        generated_at=NOW.isoformat(), cancellation_statuses=[ui]
    )
    encoded = snapshot.to_json().lower()
    assert "cancel_public_123" in encoded
    assert "private_operation" not in encoded and "internal_request" not in encoded




def test_raw_exceptions_and_delivery_failures_are_sanitized_and_separate() -> None:
    def fail(_payload) -> None:
        raise RuntimeError("C:\\secret\\path pid=77 https://private.example")

    outcome = CancellationReportingBridge(manager_sink=fail, ui_sink=fail).report_result(result())
    encoded = json.dumps(outcome.status.to_dict()).lower()
    assert outcome.status.state == "CANCELLED"
    assert "manager_delivery_failed" in outcome.reporting_codes
    assert "ui_delivery_failed" in outcome.reporting_codes
    assert outcome.delivery_attempts == 2
    assert "secret" not in encoded and "private.example" not in encoded and "pid=77" not in encoded


def test_security_veto_and_broad_confirmation_remain_authoritative() -> None:
    rejected = result(CancellationState.REJECTED)
    outcome = CancellationReportingBridge().report_result(rejected)
    assert outcome.status.state == "REJECTED"
    assert outcome.feedback.category.value == "rejected"
    assert "ownership" not in outcome.feedback.message.lower()
    with pytest.raises(ValueError, match="broad_confirmation_required"):
        CancellationRequest(
            cancellation_request_id="broad_request",
            action=CancellationAction.CANCEL,
            scope=CancellationScope.ALL_LOCALAGENT_WORK,
            target=CancellationTarget(
                CancellationTargetSelector.ALL_LOCALAGENT, include_descendants=True
            ),
            source=CancellationSource.TEXT,
            requested_at=NOW,
            reason_code=CancellationRequestReasonCode.USER_REQUESTED,
        )


def test_public_reference_is_opaque_not_reversible_and_duplicate_is_stable() -> None:
    coordinator = InterruptionCancellationCoordinator()
    request = CancellationRequest(
        cancellation_request_id="raw_internal_request_abcdef",
        action=CancellationAction.CANCEL,
        scope=CancellationScope.TASK,
        target=CancellationTarget(CancellationTargetSelector.OPERATION_ID, "missing_operation"),
        source=CancellationSource.API,
        requested_at=NOW,
        reason_code=CancellationRequestReasonCode.API_REQUESTED,
    )
    first = coordinator.process_request(request)
    second = coordinator.process_request(request)
    assert first.public_reference == second.public_reference
    assert "raw_internal_request" not in first.public_reference
    assert len(first.public_reference) <= 48


def test_concurrent_duplicate_publication_is_single_ordered_record_and_no_deadlock() -> None:
    bus = RuntimeEventBus(history_limit=100, deduplication_window=0)
    bridge = CancellationReportingBridge(event_bus=bus)
    barrier = Barrier(21)
    failures: list[BaseException] = []

    def worker() -> None:
        try:
            barrier.wait()
            bridge.report_result(result())
        except BaseException as exc:  # test collection only
            failures.append(exc)

    threads = [Thread(target=worker) for _ in range(20)]
    for thread in threads:
        thread.start()
    barrier.wait()
    for thread in threads:
        thread.join(5)
    assert not failures and not any(thread.is_alive() for thread in threads)
    assert len(bus.history) == 6
    assert [event.payload["transition_sequence"] for event in bus.history] == list(range(1, 7))


def test_no_manager_or_subscriber_callback_runs_under_reporting_lock() -> None:
    bus = RuntimeEventBus(deduplication_window=0)
    seen: list[str] = []
    bridge: CancellationReportingBridge

    def manager(payload) -> None:
        assert not bridge._lock._is_owned()
        seen.append("manager")

    def subscriber(event) -> None:
        assert not bridge._lock._is_owned()
        seen.append("subscriber")

    bridge = CancellationReportingBridge(event_bus=bus, manager_sink=manager)
    bus.subscribe("cancellation_completed", subscriber)
    bridge.report_result(result())
    assert seen == ["subscriber", "manager"]




def test_reporting_bridge_has_no_control_or_resource_authority() -> None:
    bridge = CancellationReportingBridge()
    for forbidden in (
        "process_request", "request_cancel", "resolve_target", "lookup_operation",
        "register_handle", "adapter_method", "kill", "shutdown", "close_tab", "delete_file",
    ):
        assert not hasattr(bridge, forbidden)


def test_runtime_event_bus_rejects_extra_or_raw_cancellation_fields() -> None:
    valid = CancellationReportingBridge().report_result(result()).events[-1]
    unsafe_payload = dict(valid.payload)
    unsafe_payload["exception"] = "C:\\secret"
    unsafe = RuntimeEvent(
        event_id="safe_event",
        event_type=valid.event_type,
        timestamp=NOW,
        source="test",
        payload=unsafe_payload,
    )
    bus = RuntimeEventBus(deduplication_window=0)
    assert not bus.publish(unsafe)


def test_event_bus_recent_fingerprints_are_hard_bounded() -> None:
    bus = RuntimeEventBus(
        history_limit=2, deduplication_window=60, recent_fingerprint_limit=3
    )
    for index in range(10):
        assert bus.publish(RuntimeEvent.create("telemetry_updated", "test", {"value": index}))
    assert len(bus._recent) == 3
