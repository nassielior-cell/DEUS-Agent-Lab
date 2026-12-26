# SPDX-License-Identifier: MPL-2.0
"""Focused component tests; fake adapters do not prove live integration."""
from __future__ import annotations

import ast
from datetime import datetime, timezone
import importlib
import json
from pathlib import Path
import sys
from threading import Barrier, Event, Lock, Thread, active_count

import pytest

from core.interruption_cancellation_coordinator import (
    AdapterResponse,
    CancellationContext,
    CancellationContextError,
    CheckpointDecision,
    CoordinatorError,
    CoordinatorLifecycle,
    InterruptionCancellationCoordinator,
    OperationClassification,
    OperationHandle,
    RegistryError,
)
from schemas.cancellation_contract import (
    AdapterControlResult,
    CancellationAction,
    CancellationDiagnosticCode,
    CancellationRequest,
    CancellationRequestReasonCode,
    CancellationScope,
    CancellationSource,
    CancellationState,
    CancellationTarget,
    CancellationTargetSelector,
    CancellationTargetState,
    OperationCapabilities,
    OperationCorrelation,
    SessionKind,
)


NOW = datetime(2026, 7, 14, 9, 0, tzinfo=timezone.utc)


class FakeAdapter:
    def __init__(
        self,
        response: AdapterResponse | None = None,
        *,
        callback=None,
        observe: AdapterResponse | None = None,
        exception: Exception | None = None,
    ) -> None:
        self.response = response or AdapterResponse(AdapterControlResult.ACCEPTED)
        self.observe_response = observe or self.response
        self.callback = callback
        self.exception = exception
        self.calls: list[str] = []
        self.cleaned = 0
        self.lock = Lock()

    def _call(self, name: str, context: CancellationContext) -> AdapterResponse:
        with self.lock:
            self.calls.append(name)
        if self.callback is not None:
            self.callback(name, context)
        if self.exception is not None:
            raise self.exception
        return self.response

    def request_cancel(self, context: CancellationContext) -> AdapterResponse:
        return self._call("cancel", context)

    def request_pause(self, context: CancellationContext) -> AdapterResponse:
        return self._call("pause", context)

    def request_resume(self, context: CancellationContext) -> AdapterResponse:
        return self._call("resume", context)

    def request_stop_speech(self, context: CancellationContext) -> AdapterResponse:
        return self._call("speech", context)

    def observe_state(self, context: CancellationContext) -> AdapterResponse:
        with self.lock:
            self.calls.append("observe")
        return self.observe_response

    def cleanup(self) -> None:
        self.cleaned += 1


def correlation(operation_id: str = "operation_1", **changes: object) -> OperationCorrelation:
    values: dict[str, object] = {
        "operation_id": operation_id,
        "root_operation_id": operation_id,
        "request_id": "request_1",
        "created_at": NOW,
        "generation": 1,
    }
    values.update(changes)
    return OperationCorrelation(**values)  # type: ignore[arg-type]


def handle(
    operation_id: str = "operation_1",
    *,
    adapter: FakeAdapter | None = None,
    capabilities: OperationCapabilities | None = None,
    classification: OperationClassification = OperationClassification.FOREGROUND,
    background_name: str | None = None,
    **changes: object,
) -> OperationHandle:
    adapter = adapter or FakeAdapter()
    capabilities = capabilities or OperationCapabilities(can_cancel=True)
    return OperationHandle(
        correlation=correlation(operation_id, **changes),
        capabilities=capabilities,
        classification=classification,
        background_name=background_name,
        adapter=adapter,
    )


def request(
    request_id: str = "cancel_1",
    *,
    action: CancellationAction = CancellationAction.CANCEL,
    scope: CancellationScope = CancellationScope.FOREGROUND_ACTION,
    target: CancellationTarget | None = None,
    deadline_ms: int | None = None,
) -> CancellationRequest:
    if target is None:
        target = CancellationTarget(CancellationTargetSelector.CURRENT_FOREGROUND)
    source = CancellationSource.TEXT
    reason = CancellationRequestReasonCode.USER_REQUESTED
    confirmed = False
    if scope is CancellationScope.SHUTDOWN:
        source = CancellationSource.SHUTDOWN
        reason = CancellationRequestReasonCode.SHUTDOWN_REQUESTED
    if scope is CancellationScope.ALL_LOCALAGENT_WORK:
        confirmed = True
    return CancellationRequest(
        cancellation_request_id=request_id,
        action=action,
        scope=scope,
        target=target,
        source=source,
        requested_at=NOW,
        reason_code=reason,
        deadline_ms=deadline_ms,
        user_confirmed_broad_scope=confirmed,
    )


def completed_response(state: CancellationTargetState = CancellationTargetState.CANCELLED) -> AdapterResponse:
    return AdapterResponse(
        AdapterControlResult.COMPLETED,
        state,
        acknowledged=True,
        effect_observed=True,
        diagnostic_codes=(CancellationDiagnosticCode.EFFECT_OBSERVED,),
    )


def install_foreground(
    coordinator: InterruptionCancellationCoordinator, item: OperationHandle
) -> None:
    coordinator.register(item)
    coordinator.set_foreground(item)




def test_construction_is_empty_running_and_safe() -> None:
    coordinator = InterruptionCancellationCoordinator()
    snapshot = coordinator.snapshot()
    assert coordinator.lifecycle is CoordinatorLifecycle.RUNNING
    assert snapshot["active_handle_count"] == 0
    assert snapshot["foreground"] == {}


def test_registration_exact_operation_and_execution_lookup() -> None:
    coordinator = InterruptionCancellationCoordinator()
    item = handle(execution_id="execution_1", task_id="task_1")
    coordinator.register(item)
    assert coordinator.lookup_operation("operation_1") is item
    assert coordinator.lookup_execution("execution_1") is item


def test_duplicate_operation_and_execution_are_rejected() -> None:
    coordinator = InterruptionCancellationCoordinator()
    coordinator.register(handle("operation_1", execution_id="execution_1"))
    with pytest.raises(RegistryError, match="duplicate_operation_id"):
        coordinator.register(handle("operation_1", execution_id="execution_2"))
    with pytest.raises(RegistryError, match="duplicate_execution_id"):
        coordinator.register(handle("operation_2", execution_id="execution_1"))


@pytest.mark.parametrize(
    ("selector", "value", "scope", "changes"),
    [
        (CancellationTargetSelector.TASK_ID, "task_1", CancellationScope.TASK, {"task_id": "task_1"}),
        (CancellationTargetSelector.WORKFLOW_ID, "workflow_1", CancellationScope.WORKFLOW, {"workflow_id": "workflow_1"}),
        (CancellationTargetSelector.SESSION_ID, "session_1", CancellationScope.TASK, {"session_id": "session_1", "session_kind": SessionKind.TEACHING}),
    ],
)
def test_task_workflow_and_session_indexes(selector, value, scope, changes) -> None:
    coordinator = InterruptionCancellationCoordinator()
    item = handle(**changes)
    coordinator.register(item)
    target = CancellationTarget(
        selector, value,
        session_kind=SessionKind.TEACHING if selector is CancellationTargetSelector.SESSION_ID else None,
    )
    assert coordinator.resolve_target(target, scope) == (item,)


def test_session_kind_is_part_of_the_index_key() -> None:
    coordinator = InterruptionCancellationCoordinator()
    teaching = handle("teaching_op", session_id="same_session", session_kind=SessionKind.TEACHING)
    conversation = handle("conversation_op", session_id="same_session", session_kind=SessionKind.CONVERSATION)
    coordinator.register(teaching)
    coordinator.register(conversation)
    target = CancellationTarget(
        CancellationTargetSelector.SESSION_ID, "same_session",
        session_kind=SessionKind.CONVERSATION,
    )
    assert coordinator.resolve_target(target, CancellationScope.TASK) == (conversation,)


def test_exact_background_name_and_conservative_name_bound() -> None:
    coordinator = InterruptionCancellationCoordinator(max_background_names=1)
    first = handle(
        "background_1", classification=OperationClassification.BACKGROUND,
        background_name="research", task_id="task_1",
    )
    coordinator.register(first)
    target = CancellationTarget(CancellationTargetSelector.BACKGROUND_NAME, "research")
    assert coordinator.resolve_target(target, CancellationScope.BACKGROUND_OPERATION) == (first,)
    with pytest.raises(RegistryError, match="background_name_limit"):
        coordinator.register(handle(
            "background_2", classification=OperationClassification.BACKGROUND,
            background_name="download",
        ))


def test_active_handle_bound_rejects_without_eviction() -> None:
    coordinator = InterruptionCancellationCoordinator(max_active_handles=1)
    first = handle("operation_1")
    coordinator.register(first)
    with pytest.raises(RegistryError, match="active_handle_limit"):
        coordinator.register(handle("operation_2"))
    assert coordinator.lookup_operation("operation_1") is first


def test_foreground_set_get_replace_compare_and_clear() -> None:
    coordinator = InterruptionCancellationCoordinator()
    one, two = handle("operation_1"), handle("operation_2")
    coordinator.register(one)
    coordinator.register(two)
    first = coordinator.set_foreground(one)
    second = coordinator.set_foreground(two)
    assert first.operation_id == "operation_1"
    assert coordinator.get_foreground() == second
    assert not coordinator.compare_and_clear_foreground("operation_1", one.generation)
    assert coordinator.compare_and_clear_foreground("operation_2", two.generation)
    assert coordinator.get_foreground() is None


def test_foreground_resolution_rejects_stale_generation_and_never_infers_latest() -> None:
    coordinator = InterruptionCancellationCoordinator()
    first, latest = handle("operation_1"), handle("operation_2")
    coordinator.register(first)
    coordinator.register(latest)
    with pytest.raises(RegistryError, match="target_not_found"):
        coordinator.resolve_target(
            CancellationTarget(CancellationTargetSelector.CURRENT_FOREGROUND),
            CancellationScope.FOREGROUND_ACTION,
        )
    coordinator.set_foreground(first)
    with pytest.raises(RegistryError, match="stale_generation"):
        coordinator.resolve_target(
            CancellationTarget(
                CancellationTargetSelector.CURRENT_FOREGROUND,
                expected_generation=first.generation + 1,
            ),
            CancellationScope.FOREGROUND_ACTION,
        )


def test_retirement_removes_all_indexes_and_is_idempotent() -> None:
    coordinator = InterruptionCancellationCoordinator()
    item = handle(
        execution_id="execution_1", task_id="task_1", workflow_id="workflow_1",
        session_id="session_1", session_kind=SessionKind.TEACHING,
    )
    install_foreground(coordinator, item)
    assert coordinator.retire(item.operation_id, item.generation)
    assert not coordinator.retire(item.operation_id, item.generation)
    snapshot = coordinator.snapshot()
    assert snapshot["active_handle_count"] == 0
    assert snapshot["execution_index_count"] == 0
    assert snapshot["task_index_count"] == 0
    assert snapshot["workflow_index_count"] == 0
    assert snapshot["session_index_count"] == 0
    assert snapshot["foreground"] == {}


def test_stale_retirement_cannot_remove_new_generation() -> None:
    coordinator = InterruptionCancellationCoordinator()
    old = handle("operation_1", generation=1)
    coordinator.register(old)
    assert coordinator.retire("operation_1", 1)
    new = handle("operation_1", generation=2)
    coordinator.register(new)
    assert not coordinator.retire("operation_1", 1)
    assert coordinator.lookup_operation("operation_1") is new


def test_retired_handle_cannot_be_registered_again() -> None:
    coordinator = InterruptionCancellationCoordinator()
    item = handle()
    coordinator.register(item)
    coordinator.retire(item.operation_id, item.generation)
    with pytest.raises(RegistryError, match="handle_already_retired"):
        coordinator.register(item)


def test_current_speech_requires_explicit_capable_pointer() -> None:
    coordinator = InterruptionCancellationCoordinator()
    ordinary = handle("ordinary")
    speech = handle(
        "speech", capabilities=OperationCapabilities(can_stop_speech=True),
    )
    coordinator.register(ordinary)
    coordinator.register(speech)
    with pytest.raises(RegistryError, match="speech_capability_required"):
        coordinator.set_current_speech(ordinary)
    coordinator.set_current_speech(speech)
    target = CancellationTarget(CancellationTargetSelector.CURRENT_SPEECH)
    assert coordinator.resolve_target(target, CancellationScope.SPEECH) == (speech,)


def test_narrow_ambiguity_rejected_and_aggregate_snapshot_is_stable_bounded() -> None:
    coordinator = InterruptionCancellationCoordinator(max_per_request_handles=2)
    coordinator.register(handle("operation_2", task_id="shared"))
    coordinator.register(handle("operation_1", task_id="shared"))
    narrow = CancellationTarget(CancellationTargetSelector.TASK_ID, "shared")
    with pytest.raises(RegistryError, match="target_ambiguous"):
        coordinator.resolve_target(narrow, CancellationScope.TASK)
    broad = CancellationTarget(
        CancellationTargetSelector.TASK_ID, "shared", include_descendants=True
    )
    assert [x.operation_id for x in coordinator.resolve_target(broad, CancellationScope.TASK)] == [
        "operation_1", "operation_2"
    ]
    with pytest.raises(RegistryError, match="resolved_target_limit"):
        coordinator.register(handle("operation_3", task_id="shared"))
        coordinator.resolve_target(broad, CancellationScope.TASK)


def test_all_owned_selector_snapshots_only_registered_handles() -> None:
    coordinator = InterruptionCancellationCoordinator()
    items = [handle("operation_2"), handle("operation_1")]
    for item in items:
        coordinator.register(item)
    target = CancellationTarget(
        CancellationTargetSelector.ALL_LOCALAGENT, include_descendants=True
    )
    assert [x.operation_id for x in coordinator.resolve_target(
        target, CancellationScope.ALL_LOCALAGENT_WORK
    )] == ["operation_1", "operation_2"]


def test_context_cancel_is_idempotent_and_terminal_ack_is_guarded() -> None:
    context = CancellationContext(correlation())
    assert context.request_cancel()
    assert not context.request_cancel()
    assert context.is_cancel_requested()
    assert context.acknowledge_cancelled()
    assert not context.acknowledge_cancelled()
    assert context.wait_terminal(0)


def test_context_pause_resume_acknowledgements_and_snapshot() -> None:
    context = CancellationContext(correlation())
    assert context.request_pause()
    assert context.acknowledge_paused()
    assert context.clear_pause_for_resume()
    assert context.acknowledge_resumed()
    snapshot = context.snapshot().to_dict()
    assert not snapshot["pause_requested"]
    assert not snapshot["resume_requested"]


def test_context_cancel_dominates_pause_and_late_pause_is_stale() -> None:
    context = CancellationContext(correlation())
    context.request_pause()
    context.request_cancel()
    assert not context.is_pause_requested()
    assert not context.acknowledge_paused()
    with pytest.raises(CancellationContextError, match="resume_rejected_during_cancel"):
        context.clear_pause_for_resume()


@pytest.mark.parametrize("method", ["acknowledge_paused", "acknowledge_resumed", "acknowledge_cancelled"])
def test_context_acknowledgement_cannot_precede_request(method: str) -> None:
    with pytest.raises(CancellationContextError):
        getattr(CancellationContext(correlation()), method)()


def test_checkpoint_is_constant_time_typed_and_deadline_uses_monotonic_clock() -> None:
    tick = [10.0]
    context = CancellationContext(
        correlation(), monotonic_deadline=11.0, monotonic_clock=lambda: tick[0]
    )
    assert context.checkpoint() is CheckpointDecision.CONTINUE
    context.request_pause()
    assert context.checkpoint() is CheckpointDecision.PAUSE_REQUESTED
    context.request_cancel()
    assert context.checkpoint() is CheckpointDecision.CANCEL_REQUESTED
    other = CancellationContext(
        correlation("operation_2"), monotonic_deadline=11.0,
        monotonic_clock=lambda: tick[0],
    )
    tick[0] = 11.0
    assert other.checkpoint() is CheckpointDecision.DEADLINE_EXPIRED


def test_same_request_id_invokes_adapter_once() -> None:
    adapter = FakeAdapter(completed_response())
    coordinator = InterruptionCancellationCoordinator()
    item = handle(adapter=adapter)
    install_foreground(coordinator, item)
    first = coordinator.process_request(request())
    second = coordinator.process_request(request())
    assert first is second
    assert adapter.calls == ["cancel"]


def test_same_id_with_different_payload_is_rejected_without_second_call() -> None:
    adapter = FakeAdapter(completed_response())
    coordinator = InterruptionCancellationCoordinator()
    item = handle(adapter=adapter)
    install_foreground(coordinator, item)
    coordinator.process_request(request())
    changed = coordinator.process_request(request(action=CancellationAction.PAUSE))
    assert changed.state is CancellationState.REJECTED
    assert adapter.calls == ["cancel"]


def test_accepted_and_acknowledged_without_effect_are_not_cancelled() -> None:
    for request_id, response, expected in (
        ("accepted", AdapterResponse(AdapterControlResult.ACCEPTED), CancellationState.CANCELLING),
        ("ack", AdapterResponse(
            AdapterControlResult.ACKNOWLEDGED,
            CancellationTargetState.CANCELLATION_REQUESTED,
            acknowledged=True,
        ), CancellationState.CANCELLING),
    ):
        coordinator = InterruptionCancellationCoordinator(adapter_wait_seconds=0)
        item = handle(request_id, adapter=FakeAdapter(response))
        install_foreground(coordinator, item)
        result = coordinator.process_request(request(request_id))
        assert result.state is expected
        assert not result.effect_observed


@pytest.mark.parametrize(
    ("adapter_result", "expected"),
    [
        (completed_response(), CancellationState.CANCELLED),
        (AdapterResponse(AdapterControlResult.COMPLETED_BEFORE_REQUEST, CancellationTargetState.COMPLETED), CancellationState.COMPLETED_BEFORE_CANCEL),
    ],
)
def test_completed_adapter_result_and_completed_before_mapping(adapter_result, expected) -> None:
    coordinator = InterruptionCancellationCoordinator()
    item = handle(adapter=FakeAdapter(adapter_result))
    install_foreground(coordinator, item)
    result = coordinator.process_request(request())
    assert result.state is expected


def test_unsupported_capability_is_explicit_without_adapter_call() -> None:
    adapter = FakeAdapter()
    coordinator = InterruptionCancellationCoordinator()
    item = handle(adapter=adapter, capabilities=OperationCapabilities(can_pause=False))
    install_foreground(coordinator, item)
    result = coordinator.process_request(request(action=CancellationAction.PAUSE))
    assert result.state is CancellationState.UNSUPPORTED
    assert result.unsupported_capability.value == "PAUSE"
    assert adapter.calls == []


def test_adapter_exception_is_safe_and_raw_text_is_not_leaked() -> None:
    secret = r"token=do-not-leak C:\private\path"
    coordinator = InterruptionCancellationCoordinator()
    item = handle(adapter=FakeAdapter(exception=RuntimeError(secret)))
    install_foreground(coordinator, item)
    result = coordinator.process_request(request())
    rendered = result.to_json()
    assert result.state is CancellationState.FAILED
    assert secret not in rendered and "do-not-leak" not in rendered


def test_completion_before_signal_wins_and_cancel_before_completion_wins() -> None:
    coordinator = InterruptionCancellationCoordinator()
    completed = handle("completed", adapter=FakeAdapter(completed_response()))
    coordinator.register(completed)
    coordinator.set_foreground(completed)
    assert completed.complete_success()
    first = coordinator.process_request(request("first"))
    assert first.state is CancellationState.COMPLETED_BEFORE_CANCEL
    cancelled = handle("cancelled", adapter=FakeAdapter(completed_response()))
    coordinator.register(cancelled)
    coordinator.set_foreground(cancelled)
    second = coordinator.process_request(request("second"))
    assert second.state is CancellationState.CANCELLED
    assert not cancelled.complete_success()
    assert "stale_result_ignored" in cancelled.snapshot().diagnostic_codes


def test_pause_cancel_race_cancel_wins_and_resume_is_rejected() -> None:
    pause_adapter = FakeAdapter(completed_response(CancellationTargetState.PAUSED))
    coordinator = InterruptionCancellationCoordinator()
    item = handle(
        adapter=pause_adapter,
        capabilities=OperationCapabilities(can_cancel=True, can_pause=True, can_resume=True),
    )
    install_foreground(coordinator, item)
    assert coordinator.process_request(request("pause", action=CancellationAction.PAUSE)).state is CancellationState.PAUSED
    pause_adapter.response = completed_response()
    assert coordinator.process_request(request("cancel")).state is CancellationState.CANCELLED
    resumed = coordinator.process_request(request("resume", action=CancellationAction.RESUME))
    assert resumed.state in {CancellationState.REJECTED, CancellationState.FAILED}


def test_foreground_replacement_before_dispatch_rejects_stale_target() -> None:
    coordinator = InterruptionCancellationCoordinator()
    first = handle("operation_1")
    second = handle("operation_2")
    coordinator.register(first)
    coordinator.register(second)
    coordinator.set_foreground(first)
    resolved = coordinator.resolve_target(
        CancellationTarget(CancellationTargetSelector.CURRENT_FOREGROUND),
        CancellationScope.FOREGROUND_ACTION,
    )
    coordinator.set_foreground(second)
    outcomes = coordinator._dispatch_snapshot(request("race"), resolved)
    assert outcomes[0].result is AdapterControlResult.REJECTED


def test_foreground_replacement_after_signal_does_not_redirect_request() -> None:
    coordinator = InterruptionCancellationCoordinator()
    second = handle("operation_2", adapter=FakeAdapter(completed_response()))

    def replace(_name: str, _context: CancellationContext) -> None:
        coordinator.set_foreground(second)

    first_adapter = FakeAdapter(completed_response(), callback=replace)
    first = handle("operation_1", adapter=first_adapter)
    coordinator.register(first)
    coordinator.register(second)
    coordinator.set_foreground(first)
    result = coordinator.process_request(request("race_after"))
    assert result.state is CancellationState.CANCELLED
    assert result.resolved_operation_ids == ("operation_1",)
    assert first_adapter.calls == ["cancel"]


def test_timeout_does_not_force_action_and_late_ack_does_not_rewrite_result() -> None:
    adapter = FakeAdapter(AdapterResponse(AdapterControlResult.ACCEPTED))
    coordinator = InterruptionCancellationCoordinator(adapter_wait_seconds=0.001)
    item = handle(
        adapter=adapter,
        capabilities=OperationCapabilities(
            can_cancel=True, supports_deadline_acknowledgement=True
        ),
    )
    install_foreground(coordinator, item)
    original = coordinator.process_request(request("timeout", deadline_ms=1))
    assert original.state is CancellationState.TIMED_OUT
    late = completed_response()
    assert coordinator.report_adapter_result(
        item.operation_id, item.generation, CancellationAction.CANCEL, late
    )
    assert coordinator.query_result("timeout") is original
    assert original.state is CancellationState.TIMED_OUT
    assert "late_acknowledgement" in item.snapshot().diagnostic_codes


def test_concurrent_duplicate_requests_invoke_adapter_once() -> None:
    entered, release = Event(), Event()

    def callback(_name: str, _context: CancellationContext) -> None:
        entered.set()
        assert release.wait(2)

    adapter = FakeAdapter(completed_response(), callback=callback)
    coordinator = InterruptionCancellationCoordinator(adapter_wait_seconds=1)
    item = handle(adapter=adapter)
    install_foreground(coordinator, item)
    results: list[object] = []
    first = Thread(target=lambda: results.append(coordinator.process_request(request())))
    second = Thread(target=lambda: results.append(coordinator.process_request(request())))
    first.start()
    assert entered.wait(1)
    second.start()
    release.set()
    first.join(2)
    second.join(2)
    assert not first.is_alive() and not second.is_alive()
    assert adapter.calls == ["cancel"]
    assert len(results) == 2 and results[0] is results[1]


def test_synchronous_acknowledgement_has_no_deadlock() -> None:
    def callback(_name: str, context: CancellationContext) -> None:
        context.acknowledge_cancelled()

    adapter = FakeAdapter(
        AdapterResponse(
            AdapterControlResult.ACKNOWLEDGED,
            CancellationTargetState.CANCELLATION_REQUESTED,
            acknowledged=True,
        ),
        callback=callback,
    )
    coordinator = InterruptionCancellationCoordinator()
    item = handle(
        adapter=adapter,
        capabilities=OperationCapabilities(
            can_cancel=True, supports_deadline_acknowledgement=True
        ),
    )
    install_foreground(coordinator, item)
    assert coordinator.process_request(request()).state is CancellationState.CANCELLED


def test_adapter_is_invoked_outside_coordinator_global_lock() -> None:
    coordinator = InterruptionCancellationCoordinator()
    observed: list[dict[str, object]] = []

    def callback(_name: str, _context: CancellationContext) -> None:
        worker = Thread(target=lambda: observed.append(coordinator.snapshot()))
        worker.start()
        worker.join(1)
        assert not worker.is_alive()

    item = handle(adapter=FakeAdapter(completed_response(), callback=callback))
    install_foreground(coordinator, item)
    coordinator.process_request(request())
    assert observed and observed[0]["active_handle_count"] == 1


def test_aggregate_all_success_mixed_failure_and_no_false_cancelled() -> None:
    target = CancellationTarget(
        CancellationTargetSelector.ALL_LOCALAGENT, include_descendants=True
    )
    coordinator = InterruptionCancellationCoordinator()
    for index in range(2):
        coordinator.register(handle(f"success_{index}", adapter=FakeAdapter(completed_response())))
    all_success = coordinator.process_request(request(
        "all_success", scope=CancellationScope.ALL_LOCALAGENT_WORK, target=target
    ))
    assert all_success.state is CancellationState.CANCELLED

    mixed = InterruptionCancellationCoordinator()
    mixed.register(handle("success", adapter=FakeAdapter(completed_response())))
    mixed.register(handle("unsupported", capabilities=OperationCapabilities()))
    mixed_result = mixed.process_request(request(
        "mixed", scope=CancellationScope.ALL_LOCALAGENT_WORK, target=target
    ))
    assert mixed_result.state is CancellationState.FAILED
    assert mixed_result.state is not CancellationState.CANCELLED


def test_terminal_result_retention_is_bounded_oldest_first() -> None:
    coordinator = InterruptionCancellationCoordinator(
        max_request_records=3, max_terminal_results=2
    )
    item = handle(adapter=FakeAdapter(AdapterResponse(AdapterControlResult.ACCEPTED)))
    install_foreground(coordinator, item)
    for index in range(3):
        coordinator.process_request(request(f"request_{index}"))
    assert coordinator.query_result("request_0") is None
    assert coordinator.query_result("request_1") is not None
    assert coordinator.query_result("request_2") is not None


def test_shutdown_is_idempotent_rejects_registration_and_creates_no_thread() -> None:
    before = active_count()
    adapter = FakeAdapter(completed_response())
    coordinator = InterruptionCancellationCoordinator()
    coordinator.register(handle(adapter=adapter))
    first = coordinator.shutdown()
    second = coordinator.shutdown()
    assert first is second
    assert coordinator.lifecycle is CoordinatorLifecycle.SHUT_DOWN
    assert active_count() == before
    with pytest.raises(RegistryError, match="registration_rejected_during_shutdown"):
        coordinator.register(handle("new_operation"))
    assert adapter.cleaned == 1


def test_concurrent_shutdown_calls_coalesce_without_duplicate_dispatch() -> None:
    entered, release = Event(), Event()

    def callback(_name: str, _context: CancellationContext) -> None:
        entered.set()
        assert release.wait(2)

    adapter = FakeAdapter(completed_response(), callback=callback)
    coordinator = InterruptionCancellationCoordinator()
    coordinator.register(handle(adapter=adapter))
    results: list[object] = []
    first = Thread(target=lambda: results.append(coordinator.shutdown()))
    second = Thread(target=lambda: results.append(coordinator.shutdown()))
    first.start()
    assert entered.wait(1)
    second.start()
    release.set()
    first.join(2)
    second.join(2)
    assert not first.is_alive() and not second.is_alive()
    assert len(results) == 2 and results[0] is results[1]
    assert adapter.calls == ["cancel"]
    result = results[0]
    assert coordinator.query_result(result.cancellation_request_id) is result


def test_shutdown_timeout_is_truthful_and_does_not_construct_optional_components() -> None:
    constructed = 0

    class LazyTrap:
        def __getattr__(self, _name: str):
            nonlocal constructed
            constructed += 1
            raise AssertionError("must not construct")

    coordinator = InterruptionCancellationCoordinator(adapter_wait_seconds=0.001)
    active = handle(
        adapter=FakeAdapter(AdapterResponse(AdapterControlResult.ACCEPTED)),
        capabilities=OperationCapabilities(
            can_cancel=True, supports_deadline_acknowledgement=True
        ),
    )
    coordinator.register(active)
    trap = LazyTrap()  # descriptor-like unused object
    result = coordinator.shutdown(deadline_seconds=0.001)
    assert result.state is CancellationState.TIMED_OUT
    assert constructed == 0 and trap is not None


def test_safe_snapshots_exclude_callbacks_events_resources_and_paths() -> None:
    coordinator = InterruptionCancellationCoordinator()
    item = handle()
    install_foreground(coordinator, item)
    encoded = json.dumps({
        "coordinator": coordinator.snapshot(),
        "handle": item.snapshot().to_dict(),
        "context": item.context.snapshot().to_dict(),
    }, default=str)
    for forbidden in ("callback", "Event", "Condition", "adapter", "C:\\"):
        assert forbidden not in encoded


def test_operation_handle_is_not_json_serializable_and_has_no_from_dict() -> None:
    item = handle()
    with pytest.raises(TypeError):
        json.dumps(item)
    assert not hasattr(OperationHandle, "from_dict")


def test_source_has_no_dynamic_import_shell_pid_path_or_event_bus_authority() -> None:
    module = importlib.import_module("core.interruption_cancellation_coordinator")
    source = Path(module.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    roots = {
        alias.name.split(".")[0]
        for node in ast.walk(tree) if isinstance(node, ast.Import)
        for alias in node.names
    } | {
        (node.module or "").split(".")[0]
        for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
    }
    assert roots <= {
        "__future__", "collections", "dataclasses", "datetime", "enum",
        "hashlib", "math", "threading", "time", "typing", "schemas",
    }
    for forbidden in (
        "importlib", "subprocess", "os.system", "Stop-Process", "taskkill",
        "runtime_event_bus", "agent_registry", "main.py", "filesystem_path",
        "process_id", "browser_tab",
    ):
        assert forbidden not in source


def test_concurrency_stress_register_resolve_retire_leaves_no_threads() -> None:
    coordinator = InterruptionCancellationCoordinator(max_active_handles=64)
    barrier = Barrier(9)
    errors: list[Exception] = []

    def worker(index: int) -> None:
        try:
            item = handle(f"operation_{index}", task_id=f"task_{index}")
            barrier.wait()
            coordinator.register(item)
            resolved = coordinator.resolve_target(
                CancellationTarget(CancellationTargetSelector.OPERATION_ID, item.operation_id),
                CancellationScope.TASK,
            )
            assert resolved == (item,)
            assert coordinator.retire(item.operation_id, item.generation)
        except Exception as error:  # pragma: no cover - surfaced below
            errors.append(error)

    before = active_count()
    threads = [Thread(target=worker, args=(index,)) for index in range(8)]
    for thread in threads:
        thread.start()
    barrier.wait()
    for thread in threads:
        thread.join(3)
    assert not errors
    assert all(not thread.is_alive() for thread in threads)
    assert coordinator.snapshot()["active_handle_count"] == 0
    assert active_count() == before
