# SPDX-License-Identifier: MPL-2.0
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from threading import Barrier, Thread, active_count

import pytest

from core.cancellation_reporting import CancellationReportingBridge
from core.cancellation_runtime_lifecycle import (
    CancellationRuntimeLifecycle,
    CancellationRuntimePhase,
    CancellationRuntimeVerdict,
)
from core.interruption_cancellation_coordinator import (
    AdapterResponse,
    InterruptionCancellationCoordinator,
    OperationHandle,
)
from core.runtime_event_bus import RuntimeEventBus
from lab_support import MemoryLogger as RuntimeLogger
from schemas.cancellation_contract import (
    AdapterControlResult,
    CancellationTargetState,
    OperationCapabilities,
    OperationCorrelation,
)


class _AdmissionComponent:
    def __init__(self, coordinator=None) -> None:
        self.coordinator = coordinator
        self.admission_open = True

    def close_admission(self) -> bool:
        changed = self.admission_open
        self.admission_open = False
        return changed


class _ResourceComponent(_AdmissionComponent):
    def __init__(self, coordinator, *, pending: int = 0, fail: bool = False) -> None:
        super().__init__(coordinator)
        self.pending = pending
        self.fail = fail
        self.cleanup_calls = 0

    def cleanup_owned_resources(self):
        self.cleanup_calls += 1
        if self.fail:
            raise RuntimeError("raw detail must not escape")
        return {"retired": 0, "pending": self.pending}


class _Queue:
    def __init__(self) -> None:
        self.admission_open = True

    def close_admission(self):
        self.admission_open = False


class _Optional:
    def __init__(self) -> None:
        self.close_calls = 0

    def close(self):
        self.close_calls += 1


class _Registry:
    def __init__(self) -> None:
        self.shutdown_calls = 0
        self.resolve_calls = 0

    def shutdown(self):
        self.shutdown_calls += 1
        return ()


class _CompletedAdapter:
    def __init__(self) -> None:
        self.cancel_calls = 0
        self.cleanup_calls = 0

    def request_cancel(self, context):
        self.cancel_calls += 1
        context.acknowledge_cancelled()
        return AdapterResponse(
            AdapterControlResult.COMPLETED,
            CancellationTargetState.CANCELLED,
            acknowledged=True,
            effect_observed=True,
        )

    def cleanup(self):
        self.cleanup_calls += 1


class _TimeoutAdapter:
    def __init__(self) -> None:
        self.cancel_calls = 0

    def request_cancel(self, context):
        self.cancel_calls += 1
        return AdapterResponse(
            AdapterControlResult.ACCEPTED,
            CancellationTargetState.CANCELLATION_REQUESTED,
        )


def _logger(tmp_path: Path) -> RuntimeLogger:
    return RuntimeLogger(
        {
            "enabled": False,
            "log_directory": str(tmp_path / "logs"),
            "file_name": "cancellation-lifecycle.jsonl",
        }
    )


def composition(tmp_path: Path, *, pending=0, resource_fail=False, optional=()):
    coordinator = InterruptionCancellationCoordinator(adapter_wait_seconds=0.01)
    task = _AdmissionComponent(coordinator)
    workflow = _AdmissionComponent(coordinator)
    speech = _AdmissionComponent(coordinator)
    resource = _ResourceComponent(coordinator, pending=pending, fail=resource_fail)
    queue = _Queue()
    bus = RuntimeEventBus(deduplication_window=0)
    logger = _logger(tmp_path)
    reporting = CancellationReportingBridge(event_bus=bus, runtime_logger=logger)
    registry = _Registry()
    lifecycle = CancellationRuntimeLifecycle(
        coordinator=coordinator,
        task_bridge=task,
        workflow_bridge=workflow,
        speech_playback=speech,
        resource_adapters=resource,
        reporting_bridge=reporting,
        event_bus=bus,
        runtime_logger=logger,
        task_queue=queue,
        registry=registry,
        optional_components=optional,
        shutdown_deadline_seconds=0.01,
    )
    return lifecycle, coordinator, task, workflow, speech, resource, queue, reporting, bus, logger, registry


def register_handle(coordinator, operation_id, adapter, *, cancellable=True, generation=0):
    correlation = OperationCorrelation(
        operation_id=operation_id,
        root_operation_id=operation_id,
        generation=generation,
        created_at=datetime.now(timezone.utc),
    )
    handle = OperationHandle(
        correlation=correlation,
        capabilities=OperationCapabilities(
            can_cancel=cancellable,
            supports_deadline_acknowledgement=cancellable,
        ),
        adapter=adapter,
        initial_state=CancellationTargetState.ACTIVE,
    )
    coordinator.register(handle)
    return handle


def test_shutdown_phase_order_identity_and_exact_snapshot(tmp_path: Path) -> None:
    optional = _Optional()
    values = composition(
        tmp_path, optional=(("already_created", optional, "close"),)
    )
    lifecycle, coordinator, task, workflow, speech, resource, queue, reporting, bus, logger, registry = values
    adapter = _CompletedAdapter()
    register_handle(coordinator, "operation_exact_1", adapter, generation=7)
    seen_bus_open: list[bool] = []
    bus.subscribe("cancellation_completed", lambda event: seen_bus_open.append(not bus.is_shutdown))

    result = lifecycle.shutdown()

    assert result.verdict is CancellationRuntimeVerdict.SHUT_DOWN
    assert result.phases == tuple(CancellationRuntimePhase)
    assert [(item.operation_id, item.generation) for item in result.active_snapshot] == [
        ("operation_exact_1", 7)
    ]
    assert adapter.cancel_calls == adapter.cleanup_calls == 1
    assert all(not item.admission_open for item in (task, workflow, speech, resource, queue))
    assert reporting.is_closed and bus.is_shutdown and logger.is_closed
    assert seen_bus_open == [True]
    assert registry.shutdown_calls == 1 and registry.resolve_calls == 0
    assert optional.close_calls == 1
    assert coordinator.snapshot()["active_handle_count"] == 0


def test_repeated_and_concurrent_shutdown_coalesce_without_duplicate_adapter(tmp_path: Path) -> None:
    lifecycle, coordinator, *_ = composition(tmp_path)
    adapter = _CompletedAdapter()
    register_handle(coordinator, "operation_concurrent", adapter)
    barrier = Barrier(3)
    results = []

    def call_shutdown():
        barrier.wait()
        results.append(lifecycle.shutdown())

    threads = [Thread(target=call_shutdown), Thread(target=call_shutdown)]
    before = active_count()
    for thread in threads:
        thread.start()
    barrier.wait()
    for thread in threads:
        thread.join(2)

    assert len(results) == 2
    assert results[0] is results[1] is lifecycle.shutdown()
    assert adapter.cancel_calls == adapter.cleanup_calls == 1
    assert active_count() == before


def test_truthful_unsupported_timeout_and_failure_verdicts(tmp_path: Path) -> None:
    lifecycle, coordinator, *_ = composition(tmp_path / "unsupported")
    register_handle(coordinator, "operation_unsupported", object(), cancellable=False)
    assert lifecycle.shutdown().verdict is CancellationRuntimeVerdict.SHUT_DOWN_WITH_UNSUPPORTED_WORK

    lifecycle, coordinator, *_ = composition(tmp_path / "timeout")
    timeout = _TimeoutAdapter()
    register_handle(coordinator, "operation_timeout", timeout)
    result = lifecycle.shutdown()
    assert result.verdict is CancellationRuntimeVerdict.SHUT_DOWN_WITH_TIMEOUTS
    assert result.cancellation_result.state.value == "TIMED_OUT"
    assert timeout.cancel_calls == 1

    lifecycle, coordinator, *_ = composition(tmp_path / "failure", resource_fail=True)
    register_handle(coordinator, "operation_failure", _CompletedAdapter())
    result = lifecycle.shutdown()
    assert result.verdict is CancellationRuntimeVerdict.SHUT_DOWN_WITH_FAILURES
    assert "resource_cleanup_failed" in result.failure_codes
    assert "raw detail" not in repr(result.to_dict())


def test_cleanup_pending_is_timeout_not_false_success(tmp_path: Path) -> None:
    lifecycle, coordinator, *_ = composition(tmp_path, pending=1)
    register_handle(coordinator, "operation_pending_cleanup", _CompletedAdapter())
    result = lifecycle.shutdown()
    assert result.cleanup_pending == 1
    assert result.verdict is CancellationRuntimeVerdict.SHUT_DOWN_WITH_TIMEOUTS


def test_no_event_or_reporting_registration_after_close(tmp_path: Path) -> None:
    lifecycle, _, *_, reporting, bus, _, _ = composition(tmp_path)
    lifecycle.shutdown()
    assert bus.subscribe("cancellation_completed", lambda event: None) is None
    assert bus.publish(object()) is False
    assert reporting.is_closed








def test_lifecycle_import_and_shutdown_create_no_background_thread(tmp_path: Path) -> None:
    before = active_count()
    lifecycle, *_ = composition(tmp_path)
    lifecycle.shutdown()
    assert active_count() == before
