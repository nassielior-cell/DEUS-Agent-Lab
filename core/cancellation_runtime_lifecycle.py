# SPDX-License-Identifier: MPL-2.0
"""Composition-owned, bounded shutdown ordering for cancellation runtime state.

This owner is deliberately not a second cancellation coordinator.  It closes
admission, asks the existing coordinator to cancel one exact active snapshot,
orders domain cleanup/reporting/transport teardown, and finally detaches the
coordinator registry.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from threading import Event, RLock
from time import monotonic
from typing import Any, Iterable

from core.cancellation_reporting import (
    CancellationReportingBridge,
    CancellationReportingSource,
)
from core.interruption_cancellation_coordinator import (
    CoordinatorLifecycle,
    InterruptionCancellationCoordinator,
    OperationHandleSnapshot,
)
from schemas.cancellation_contract import CancellationResult, CancellationState


class CancellationRuntimePhase(str, Enum):
    RUNNING = "RUNNING"
    QUIESCING = "QUIESCING"
    CANCELLING_ACTIVE_WORK = "CANCELLING_ACTIVE_WORK"
    WAITING_FOR_EFFECTS = "WAITING_FOR_EFFECTS"
    CLEANING_RESOURCES = "CLEANING_RESOURCES"
    FLUSHING_REPORTING = "FLUSHING_REPORTING"
    CLOSING_EVENT_BUS = "CLOSING_EVENT_BUS"
    CLOSING_REGISTRY_AND_OPTIONAL_COMPONENTS = (
        "CLOSING_REGISTRY_AND_OPTIONAL_COMPONENTS"
    )
    SHUT_DOWN = "SHUT_DOWN"


class CancellationRuntimeVerdict(str, Enum):
    SHUT_DOWN = "SHUT_DOWN"
    SHUT_DOWN_WITH_UNSUPPORTED_WORK = "SHUT_DOWN_WITH_UNSUPPORTED_WORK"
    SHUT_DOWN_WITH_TIMEOUTS = "SHUT_DOWN_WITH_TIMEOUTS"
    SHUT_DOWN_WITH_FAILURES = "SHUT_DOWN_WITH_FAILURES"


@dataclass(frozen=True, slots=True)
class CancellationRuntimeShutdownResult:
    verdict: CancellationRuntimeVerdict
    phases: tuple[CancellationRuntimePhase, ...]
    active_snapshot: tuple[OperationHandleSnapshot, ...]
    cancellation_result: CancellationResult | None
    cleanup_retired: int
    cleanup_pending: int
    reporting_flushed: bool
    event_bus_closed: bool
    logger_closed: bool
    registry_closed: bool
    optional_components_closed: tuple[str, ...]
    failure_codes: tuple[str, ...]
    started_at: datetime
    finished_at: datetime
    elapsed_seconds: float

    def to_dict(self) -> dict[str, object]:
        """Return a privacy-safe projection; exact internal IDs stay transient."""
        return {
            "verdict": self.verdict.value,
            "phases": [item.value for item in self.phases],
            "active_snapshot_count": len(self.active_snapshot),
            "cancellation_state": (
                None
                if self.cancellation_result is None
                else self.cancellation_result.state.value
            ),
            "cleanup_retired": self.cleanup_retired,
            "cleanup_pending": self.cleanup_pending,
            "reporting_flushed": self.reporting_flushed,
            "event_bus_closed": self.event_bus_closed,
            "logger_closed": self.logger_closed,
            "registry_closed": self.registry_closed,
            "optional_components_closed": list(self.optional_components_closed),
            "failure_codes": list(self.failure_codes),
            "started_at": self.started_at.isoformat(),
            "finished_at": self.finished_at.isoformat(),
            "elapsed_seconds": round(self.elapsed_seconds, 6),
        }


class CancellationRuntimeLifecycle:
    """One deterministic lifecycle for the shared Cluster 5 composition."""

    def __init__(
        self,
        *,
        coordinator: InterruptionCancellationCoordinator,
        task_bridge: object,
        workflow_bridge: object,
        speech_playback: object,
        resource_adapters: object,
        reporting_bridge: CancellationReportingBridge,
        event_bus: object,
        runtime_logger: object,
        task_queue: object | None = None,
        registry: object | None = None,
        owned_resource_components: Iterable[tuple[str, object, str]] = (),
        pre_event_bus_components: Iterable[tuple[str, object, str]] = (),
        optional_components: Iterable[tuple[str, object, str]] = (),
        shutdown_deadline_seconds: float = 2.0,
    ) -> None:
        if not isinstance(coordinator, InterruptionCancellationCoordinator):
            raise TypeError("coordinator_type_invalid")
        if not isinstance(reporting_bridge, CancellationReportingBridge):
            raise TypeError("reporting_bridge_type_invalid")
        for component, field in (
            (task_bridge, "task_bridge"),
            (workflow_bridge, "workflow_bridge"),
            (speech_playback, "speech_playback"),
            (resource_adapters, "resource_adapters"),
        ):
            if getattr(component, "coordinator", None) is not coordinator:
                raise ValueError(f"{field}_coordinator_identity_mismatch")
        if reporting_bridge.event_bus is not event_bus:
            raise ValueError("reporting_event_bus_identity_mismatch")
        if reporting_bridge.runtime_logger is not runtime_logger:
            raise ValueError("reporting_logger_identity_mismatch")
        if isinstance(shutdown_deadline_seconds, bool) or not isinstance(
            shutdown_deadline_seconds, (int, float)
        ) or shutdown_deadline_seconds <= 0:
            raise ValueError("shutdown_deadline_invalid")

        normalized_optional: list[tuple[str, object, str]] = []
        normalized_owned_resources: list[tuple[str, object, str]] = []
        seen_names: set[str] = set()
        normalized_pre_event_bus: list[tuple[str, object, str]] = []
        for descriptors, destination in (
            (tuple(owned_resource_components), normalized_owned_resources),
            (tuple(pre_event_bus_components), normalized_pre_event_bus),
            (tuple(optional_components), normalized_optional),
        ):
            for name, component, method_name in descriptors:
                clean_name = str(name or "").strip()
                clean_method = str(method_name or "").strip()
                if not clean_name or clean_name in seen_names or not clean_method:
                    raise ValueError("optional_component_descriptor_invalid")
                seen_names.add(clean_name)
                destination.append((clean_name, component, clean_method))

        self.coordinator = coordinator
        self.task_bridge = task_bridge
        self.workflow_bridge = workflow_bridge
        self.speech_playback = speech_playback
        self.resource_adapters = resource_adapters
        self.reporting_bridge = reporting_bridge
        self.event_bus = event_bus
        self.runtime_logger = runtime_logger
        self.task_queue = task_queue
        self.registry = registry
        self._owned_resource_components = list(normalized_owned_resources)
        self._owned_resource_names = {
            name for name, _, _ in normalized_owned_resources
        }
        self._pre_event_bus_components = tuple(normalized_pre_event_bus)
        self._optional_components = tuple(normalized_optional)
        self._deadline = min(float(shutdown_deadline_seconds), 30.0)
        self._lock = RLock()
        self._done = Event()
        self._phase = CancellationRuntimePhase.RUNNING
        self._phases = [CancellationRuntimePhase.RUNNING]
        self._result: CancellationRuntimeShutdownResult | None = None
        self._accepting_actions = True

    @property
    def phase(self) -> CancellationRuntimePhase:
        with self._lock:
            return self._phase

    @property
    def accepting_actions(self) -> bool:
        with self._lock:
            return self._accepting_actions

    def admit_action(self) -> bool:
        """O(1) ordinary typed/voice/API admission check."""
        with self._lock:
            return self._accepting_actions and self._phase is CancellationRuntimePhase.RUNNING

    def register_owned_resource_component(
        self, name: str, component: object, method_name: str
    ) -> None:
        """Register a lazily constructed resource before shutdown quiescence."""

        clean_name = str(name or "").strip()
        clean_method = str(method_name or "").strip()
        if not clean_name or not clean_method or component is None:
            raise ValueError("owned_resource_descriptor_invalid")
        with self._lock:
            if self._phase is not CancellationRuntimePhase.RUNNING:
                raise RuntimeError("lifecycle_owned_resource_admission_closed")
            if clean_name in self._owned_resource_names:
                existing = next(
                    item
                    for item in self._owned_resource_components
                    if item[0] == clean_name
                )
                if existing[1] is component and existing[2] == clean_method:
                    return
                raise ValueError("owned_resource_name_conflict")
            self._owned_resource_components.append(
                (clean_name, component, clean_method)
            )
            self._owned_resource_names.add(clean_name)

    def shutdown(self) -> CancellationRuntimeShutdownResult:
        owner = False
        with self._lock:
            if self._result is not None:
                return self._result
            if self._phase is CancellationRuntimePhase.RUNNING:
                owner = True
                self._accepting_actions = False
                self._transition_locked(CancellationRuntimePhase.QUIESCING)
        if not owner:
            if not self._done.wait(30.0):
                raise RuntimeError("lifecycle_shutdown_coalescing_timeout")
            with self._lock:
                if self._result is None:
                    raise RuntimeError("lifecycle_shutdown_result_unavailable")
                return self._result

        started_at = datetime.now(timezone.utc)
        started = monotonic()
        failures: list[str] = []
        cancellation_result: CancellationResult | None = None
        active_snapshot: tuple[OperationHandleSnapshot, ...] = ()
        cleanup_retired = 0
        cleanup_pending = 0
        reporting_flushed = False
        event_bus_closed = False
        logger_closed = False
        registry_closed = False
        optional_closed: list[str] = []

        self._quiesce(failures)
        try:
            active_snapshot = self.coordinator.active_handle_snapshots()
        except Exception:
            failures.append("active_snapshot_failed")

        self._transition(CancellationRuntimePhase.CANCELLING_ACTIVE_WORK)
        try:
            cancellation_result = self.coordinator.begin_shutdown_cancellation(
                deadline_seconds=self._deadline
            )
        except Exception:
            failures.append("coordinator_cancellation_failed")

        self._transition(CancellationRuntimePhase.WAITING_FOR_EFFECTS)
        # Coordinator begin uses bounded Event/Condition waits.  No lifecycle
        # polling worker or second adapter invocation is needed here.

        self._transition(CancellationRuntimePhase.CLEANING_RESOURCES)
        try:
            cleanup = self.resource_adapters.cleanup_owned_resources()
            cleanup_retired = int(cleanup.get("retired", 0))
            cleanup_pending = int(cleanup.get("pending", 0))
        except Exception:
            failures.append("resource_cleanup_failed")
        for name, component, method_name in self._owned_resource_components:
            try:
                method = getattr(component, method_name, None)
                if not callable(method):
                    raise TypeError("owned_cleanup_method_missing")
                cleanup = method(timeout_seconds=self._deadline)
                if not isinstance(cleanup, dict):
                    raise TypeError("owned_cleanup_result_invalid")
                cleanup_retired += int(cleanup.get("retired", 0))
                cleanup_pending += int(cleanup.get("pending", 0))
                if int(cleanup.get("failed", 0)) > 0:
                    failures.append(f"owned_cleanup_failed:{name}")
            except Exception:
                failures.append(f"owned_cleanup_failed:{name}")

        self._transition(CancellationRuntimePhase.FLUSHING_REPORTING)
        if cancellation_result is not None:
            try:
                self.reporting_bridge.report_result(
                    cancellation_result,
                    source_class=CancellationReportingSource.SHUTDOWN,
                )
            except Exception:
                failures.append("final_reporting_failed")
        try:
            reporting_flushed = self.reporting_bridge.close_reporting(self._deadline)
            if not reporting_flushed:
                failures.append("reporting_flush_timeout")
        except Exception:
            failures.append("reporting_flush_failed")

        # Components that may emit one final bounded fact must close while the
        # shared transport is still accepting events.  They never own the bus.
        for name, component, method_name in reversed(self._pre_event_bus_components):
            try:
                method = getattr(component, method_name, None)
                if callable(method):
                    method()
                    optional_closed.append(name)
            except Exception:
                failures.append(f"optional_close_failed:{name}")

        self._transition(CancellationRuntimePhase.CLOSING_EVENT_BUS)
        try:
            self.event_bus.shutdown()
            event_bus_closed = bool(getattr(self.event_bus, "is_shutdown", True))
        except Exception:
            failures.append("event_bus_close_failed")
        try:
            self.runtime_logger.close()
            logger_closed = bool(getattr(self.runtime_logger, "is_closed", True))
        except Exception:
            failures.append("runtime_logger_close_failed")

        self._transition(
            CancellationRuntimePhase.CLOSING_REGISTRY_AND_OPTIONAL_COMPONENTS
        )
        for name, component, method_name in reversed(self._optional_components):
            try:
                method = getattr(component, method_name, None)
                if callable(method):
                    acknowledgement = method()
                    # These original observer owners return a completion bool.
                    # A failed/unknown acknowledgement cannot release their
                    # canonical placement while a sampler is still alive.
                    if name in {"resource_control", "admin_observability"} and acknowledgement is not True:
                        cleanup_pending += 1
                        failures.append(f"optional_close_incomplete:{name}")
                        continue
                    optional_closed.append(name)
            except Exception:
                failures.append(f"optional_close_failed:{name}")
        if self.registry is not None:
            try:
                self.registry.shutdown()
                registry_closed = True
            except Exception:
                failures.append("registry_close_failed")

        try:
            if self.coordinator.lifecycle is CoordinatorLifecycle.SHUTTING_DOWN:
                self.coordinator.finish_shutdown(cancellation_result)
            elif self.coordinator.lifecycle is CoordinatorLifecycle.RUNNING:
                self.coordinator.shutdown(deadline_seconds=0.001)
        except Exception:
            failures.append("coordinator_finalize_failed")

        finished = monotonic()
        finished_at = datetime.now(timezone.utc)
        verdict = self._verdict(
            cancellation_result,
            cleanup_pending=cleanup_pending,
            failures=failures,
        )
        with self._lock:
            self._transition_locked(CancellationRuntimePhase.SHUT_DOWN)
            result = CancellationRuntimeShutdownResult(
                verdict=verdict,
                phases=tuple(self._phases),
                active_snapshot=active_snapshot,
                cancellation_result=cancellation_result,
                cleanup_retired=cleanup_retired,
                cleanup_pending=cleanup_pending,
                reporting_flushed=reporting_flushed,
                event_bus_closed=event_bus_closed,
                logger_closed=logger_closed,
                registry_closed=registry_closed,
                optional_components_closed=tuple(optional_closed),
                failure_codes=tuple(dict.fromkeys(failures)),
                started_at=started_at,
                finished_at=finished_at,
                elapsed_seconds=max(0.0, finished - started),
            )
            self._result = result
            self._done.set()
            return result

    def _quiesce(self, failures: list[str]) -> None:
        for name, component, _ in self._owned_resource_components:
            try:
                closer = getattr(component, "close_admission", None)
                if callable(closer):
                    closer()
            except Exception:
                failures.append(f"quiesce_failed:{name}")
        for name, component in (
            ("workflow", self.workflow_bridge),
            ("task", self.task_bridge),
            ("resource", self.resource_adapters),
            ("speech", self.speech_playback),
            ("queue", self.task_queue),
            ("reporting", self.reporting_bridge),
        ):
            if component is None:
                continue
            try:
                closer = getattr(component, "close_admission", None)
                if callable(closer):
                    closer()
            except Exception:
                failures.append(f"quiesce_failed:{name}")

    def _transition(self, phase: CancellationRuntimePhase) -> None:
        with self._lock:
            self._transition_locked(phase)

    def _transition_locked(self, phase: CancellationRuntimePhase) -> None:
        self._phase = phase
        if not self._phases or self._phases[-1] is not phase:
            self._phases.append(phase)

    @staticmethod
    def _verdict(
        cancellation_result: CancellationResult | None,
        *,
        cleanup_pending: int,
        failures: list[str],
    ) -> CancellationRuntimeVerdict:
        if failures or cancellation_result is None:
            return CancellationRuntimeVerdict.SHUT_DOWN_WITH_FAILURES
        if (
            cancellation_result.state is CancellationState.TIMED_OUT
            or cleanup_pending > 0
        ):
            return CancellationRuntimeVerdict.SHUT_DOWN_WITH_TIMEOUTS
        if cancellation_result.state is CancellationState.UNSUPPORTED:
            return CancellationRuntimeVerdict.SHUT_DOWN_WITH_UNSUPPORTED_WORK
        if cancellation_result.state in {
            CancellationState.FAILED,
            CancellationState.REJECTED,
        }:
            return CancellationRuntimeVerdict.SHUT_DOWN_WITH_FAILURES
        return CancellationRuntimeVerdict.SHUT_DOWN


def rollback_created_components(
    components: Iterable[tuple[str, object, str]],
) -> tuple[str, ...]:
    """Close only explicitly created components in reverse order.

    This startup-failure helper deliberately performs no cancellation reporting
    and never discovers, imports, or resolves optional components.
    """
    failures: list[str] = []
    for name, component, method_name in reversed(tuple(components)):
        try:
            method = getattr(component, method_name, None)
            if callable(method):
                method()
        except Exception:
            failures.append(f"rollback_close_failed:{name}")
    return tuple(failures)


__all__ = [
    "CancellationRuntimeLifecycle",
    "CancellationRuntimePhase",
    "CancellationRuntimeShutdownResult",
    "CancellationRuntimeVerdict",
    "rollback_created_components",
]
