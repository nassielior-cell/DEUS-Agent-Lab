# SPDX-License-Identifier: MPL-2.0
"""Passive, deterministic interruption and cancellation coordination.

This module owns only transient in-process metadata and cooperative adapter
dispatch.  It performs no I/O, starts no thread, imports no optional runtime
component, and has no process, file, browser, Event Bus, Manager, or UI
authority.

Lock order is coordinator lock, then (briefly) handle lock, then context lock
for Resume commit only. Adapter and cleanup code is never called while the coordinator
lock or a handle lock is held.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from hashlib import blake2s
import math
from threading import Condition, Event, RLock
from time import monotonic
from typing import Callable, Protocol, runtime_checkable

from schemas.cancellation_contract import (
    AdapterControlResult,
    CancellationAction,
    CancellationCapability,
    CancellationDiagnosticCode,
    CancellationRequest,
    CancellationResult,
    CancellationResultReasonCode,
    CancellationScope,
    CancellationSource,
    CancellationState,
    CancellationTarget,
    CancellationTargetSelector,
    CancellationTargetState,
    MAX_RESOLVED_OPERATION_IDS,
    OperationCapabilities,
    OperationCorrelation,
    SessionKind,
)


DEFAULT_SURFACE = "default"
MAX_ACTIVE_HANDLES = 256
MAX_FOREGROUND_SURFACES = 16
MAX_BACKGROUND_NAMES = 64
MAX_REQUEST_RECORDS = 512
MAX_TERMINAL_RESULTS = 256
MAX_PER_REQUEST_HANDLES = min(64, MAX_RESOLVED_OPERATION_IDS)
MAX_PER_HANDLE_DIAGNOSTICS = 16
DEFAULT_ADAPTER_WAIT_SECONDS = 2.0
MAX_ADAPTER_WAIT_SECONDS = 30.0
STOP_SPEECH_WAIT_SECONDS = 0.25
MAX_BACKGROUND_NAME_LENGTH = 128


class CoordinatorError(RuntimeError):
    """Typed privacy-safe coordinator failure."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(f"Cancellation coordinator error; code={code}")


class CancellationContextError(CoordinatorError):
    pass


class RegistryError(CoordinatorError):
    pass


class CoordinatorLifecycle(str, Enum):
    RUNNING = "RUNNING"
    SHUTTING_DOWN = "SHUTTING_DOWN"
    SHUT_DOWN = "SHUT_DOWN"


class RegistrationTicketState(str, Enum):
    """Coordinator-owned lifecycle for one not-yet-public operation handle."""

    RESERVED = "RESERVED"
    FENCED_FOR_CANCEL = "FENCED_FOR_CANCEL"
    ACTIVE = "ACTIVE"
    TERMINALIZING = "TERMINALIZING"
    ABORTED = "ABORTED"
    RETIRED = "RETIRED"


class OperationClassification(str, Enum):
    FOREGROUND = "FOREGROUND"
    BACKGROUND = "BACKGROUND"


class CheckpointDecision(str, Enum):
    CONTINUE = "CONTINUE"
    PAUSE_REQUESTED = "PAUSE_REQUESTED"
    CANCEL_REQUESTED = "CANCEL_REQUESTED"
    DEADLINE_EXPIRED = "DEADLINE_EXPIRED"
    CANCELLED = "CANCELLED"


@dataclass(frozen=True, slots=True)
class CancellationContextSnapshot:
    operation_id: str
    generation: int
    cancel_requested: bool
    pause_requested: bool
    paused_acknowledged: bool
    resume_requested: bool
    cancellation_acknowledged: bool
    terminal: bool
    deadline_present: bool
    deadline_expired: bool
    revision: int

    def to_dict(self) -> dict[str, object]:
        return {
            "operation_id": self.operation_id,
            "generation": self.generation,
            "cancel_requested": self.cancel_requested,
            "pause_requested": self.pause_requested,
            "paused_acknowledged": self.paused_acknowledged,
            "resume_requested": self.resume_requested,
            "cancellation_acknowledged": self.cancellation_acknowledged,
            "terminal": self.terminal,
            "deadline_present": self.deadline_present,
            "deadline_expired": self.deadline_expired,
            "revision": self.revision,
        }


class CancellationContext:
    """Small cooperative context with constant-time checks and bounded waits."""

    def __init__(
        self,
        correlation: OperationCorrelation,
        *,
        monotonic_deadline: float | None = None,
        monotonic_clock=monotonic,
    ) -> None:
        if not isinstance(correlation, OperationCorrelation):
            raise CancellationContextError("correlation_type_invalid")
        if monotonic_deadline is not None and (
            isinstance(monotonic_deadline, bool)
            or not isinstance(monotonic_deadline, (int, float))
            or not math.isfinite(float(monotonic_deadline))
        ):
            raise CancellationContextError("deadline_invalid")
        if not callable(monotonic_clock):
            raise CancellationContextError("clock_invalid")
        self.correlation = correlation
        self.generation = correlation.generation
        self._deadline = (
            None if monotonic_deadline is None else float(monotonic_deadline)
        )
        self._clock = monotonic_clock
        self._lock = RLock()
        self._condition = Condition(self._lock)
        self._cancel_event = Event()
        self._pause_event = Event()
        self._terminal_event = Event()
        self._cancel_requested = False
        self._pause_requested = False
        self._paused_acknowledged = False
        self._resume_requested = False
        self._resume_dispatch = None
        self._resume_dispatch_acknowledged = False
        self._resume_dispatch_retired = False
        self._cancellation_acknowledged = False
        self._revision = 0

    @property
    def monotonic_deadline(self) -> float | None:
        return self._deadline

    def is_cancel_requested(self) -> bool:
        return self._cancel_event.is_set()

    def is_pause_requested(self) -> bool:
        return self._pause_event.is_set() and not self._cancel_event.is_set()

    def is_terminal(self) -> bool:
        return self._terminal_event.is_set()

    def request_cancel(self) -> bool:
        with self._condition:
            if self._cancellation_acknowledged:
                return False
            changed = not self._cancel_requested
            self._cancel_requested = True
            self._pause_requested = False
            self._paused_acknowledged = False
            self._resume_requested = False
            self._resume_dispatch = None
            self._resume_dispatch_acknowledged = False
            self._cancel_event.set()
            self._pause_event.clear()
            if changed:
                self._revision += 1
                self._condition.notify_all()
            return changed

    def request_pause(self) -> bool:
        with self._condition:
            if self._cancel_requested or self._cancellation_acknowledged:
                raise CancellationContextError("pause_rejected_during_cancel")
            changed = not self._pause_requested or self._resume_dispatch is not None
            if self._resume_dispatch is not None:
                self._resume_dispatch_retired = True
            self._resume_dispatch = None
            self._resume_dispatch_acknowledged = False
            self._pause_requested = True
            self._resume_requested = False
            self._pause_event.set()
            if changed:
                self._revision += 1
                self._condition.notify_all()
            return changed

    def clear_pause_for_resume(self) -> bool:
        with self._condition:
            if self._resume_dispatch is not None or self._resume_dispatch_retired:
                raise CancellationContextError("resume_dispatch_not_reusable")
            if self._cancel_requested or self._cancellation_acknowledged:
                raise CancellationContextError("resume_rejected_during_cancel")
            if not self._pause_requested or not self._paused_acknowledged:
                raise CancellationContextError("resume_requires_paused")
            self._pause_requested = False
            self._paused_acknowledged = False
            self._resume_requested = True
            self._pause_event.clear()
            self._revision += 1
            self._condition.notify_all()
            return True

    def _begin_resume_dispatch(self):
        """One original attempt; a request alone must not release paused work."""
        from threading import get_ident
        with self._condition:
            if (self._cancel_requested or self._cancellation_acknowledged
                    or self._resume_dispatch is not None or self._resume_dispatch_retired
                    or not self._pause_requested or not self._paused_acknowledged):
                raise CancellationContextError("resume_dispatch_requires_current_paused_context")
            token = object()
            self._resume_dispatch = (token, get_ident(), True)
            self._resume_dispatch_acknowledged = False
            self._resume_requested = True
            self._revision += 1
            self._condition.notify_all()
            return token

    def resume_attempt_token(self):
        """Async adapters capture this volatile token inside their callback."""
        from threading import get_ident
        with self._condition:
            pending = self._resume_dispatch
            if pending is None or pending[1] != get_ident() or not pending[2]:
                raise CancellationContextError("resume_callback_attempt_required")
            return pending[0]

    def _resume_callback_returned(self, token):
        with self._condition:
            pending = self._resume_dispatch
            if pending is not None and pending[0] is token:
                self._resume_dispatch = (pending[0], pending[1], False)

    def _wait_resume_dispatch(self, token, timeout):
        with self._condition:
            self._condition.wait_for(lambda: (
                self._resume_dispatch is None or self._resume_dispatch[0] is not token
                or self._resume_dispatch_acknowledged or self._cancel_requested), timeout)
            return (self._resume_dispatch is not None and self._resume_dispatch[0] is token
                    and self._resume_dispatch_acknowledged and not self._cancel_requested)

    def _finish_resume_dispatch(self, token, *, commit):
        with self._condition:
            pending = self._resume_dispatch
            if pending is None or pending[0] is not token:
                return False
            self._resume_dispatch = None
            self._resume_dispatch_acknowledged = False
            if (not commit or self._cancel_requested or self._cancellation_acknowledged
                    or not self._pause_requested or not self._paused_acknowledged):
                # A tokenless late ACK cannot satisfy another attempt after a
                # failed/unknown dispatch. Cancel/recovery retains its owners.
                self._resume_dispatch_retired = True
                self._resume_requested = False
                self._revision += 1
                self._condition.notify_all()
                return False
            self._pause_requested = False
            self._paused_acknowledged = False
            self._resume_requested = False
            self._pause_event.clear()
            self._revision += 1
            self._condition.notify_all()
            return True

    def acknowledge_paused(self) -> bool:
        with self._condition:
            if self._cancel_requested or self._cancellation_acknowledged:
                return False
            if not self._pause_requested:
                raise CancellationContextError("pause_ack_without_request")
            changed = not self._paused_acknowledged
            self._paused_acknowledged = True
            if changed:
                self._revision += 1
                self._condition.notify_all()
            return changed

    def acknowledge_resumed(self, *, attempt=None) -> bool:
        from threading import get_ident
        with self._condition:
            if self._cancel_requested or self._cancellation_acknowledged:
                raise CancellationContextError("resume_rejected_during_cancel")
            if not self._resume_requested:
                raise CancellationContextError("resume_ack_without_request")
            pending = self._resume_dispatch
            if pending is not None:
                if ((attempt is not None and attempt is not pending[0])
                        or attempt is None and (pending[1] != get_ident() or not pending[2])):
                    raise CancellationContextError("resume_ack_attempt_required")
                self._resume_dispatch_acknowledged = True
            elif attempt is not None:
                raise CancellationContextError("stale_resume_ack_attempt")
            self._resume_requested = False
            self._revision += 1
            self._condition.notify_all()
            return True

    def acknowledge_cancelled(self) -> bool:
        with self._condition:
            if not self._cancel_requested:
                raise CancellationContextError("cancel_ack_without_request")
            changed = not self._cancellation_acknowledged
            self._cancellation_acknowledged = True
            self._pause_requested = False
            self._paused_acknowledged = False
            self._resume_requested = False
            self._pause_event.clear()
            self._terminal_event.set()
            if changed:
                self._revision += 1
                self._condition.notify_all()
            return changed

    def wait_cancel(self, timeout: float | None = None) -> bool:
        return self._cancel_event.wait(_bounded_timeout(timeout))

    def wait_terminal(self, timeout: float | None = None) -> bool:
        return self._terminal_event.wait(_bounded_timeout(timeout))

    def wait_paused(self, timeout: float | None = None) -> bool:
        timeout = _bounded_timeout(timeout)
        with self._condition:
            return self._condition.wait_for(
                lambda: self._paused_acknowledged
                or self._cancel_requested
                or self._cancellation_acknowledged,
                timeout,
            ) and self._paused_acknowledged and not self._cancel_requested

    def checkpoint(self) -> CheckpointDecision:
        with self._lock:
            if self._cancellation_acknowledged:
                return CheckpointDecision.CANCELLED
            if self._cancel_requested:
                return CheckpointDecision.CANCEL_REQUESTED
            if self._deadline is not None and self._clock() >= self._deadline:
                return CheckpointDecision.DEADLINE_EXPIRED
            if self._pause_requested:
                return CheckpointDecision.PAUSE_REQUESTED
            return CheckpointDecision.CONTINUE

    def snapshot(self) -> CancellationContextSnapshot:
        with self._lock:
            return CancellationContextSnapshot(
                operation_id=self.correlation.operation_id,
                generation=self.generation,
                cancel_requested=self._cancel_requested,
                pause_requested=self._pause_requested,
                paused_acknowledged=self._paused_acknowledged,
                resume_requested=self._resume_requested,
                cancellation_acknowledged=self._cancellation_acknowledged,
                terminal=self._cancellation_acknowledged,
                deadline_present=self._deadline is not None,
                deadline_expired=(
                    self._deadline is not None and self._clock() >= self._deadline
                ),
                revision=self._revision,
            )


@dataclass(frozen=True, slots=True)
class AdapterResponse:
    result: AdapterControlResult
    target_state: CancellationTargetState = CancellationTargetState.UNKNOWN
    acknowledged: bool = False
    effect_observed: bool = False
    diagnostic_codes: tuple[CancellationDiagnosticCode, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.result, AdapterControlResult):
            raise CoordinatorError("adapter_result_type_invalid")
        if not isinstance(self.target_state, CancellationTargetState):
            raise CoordinatorError("adapter_target_state_invalid")
        if not isinstance(self.acknowledged, bool) or not isinstance(
            self.effect_observed, bool
        ):
            raise CoordinatorError("adapter_fact_type_invalid")
        if self.effect_observed and not self.acknowledged:
            raise CoordinatorError("adapter_effect_requires_ack")
        if self.result is AdapterControlResult.COMPLETED and not (
            self.acknowledged and self.effect_observed
        ):
            raise CoordinatorError("adapter_completed_requires_effect")
        diagnostics = tuple(dict.fromkeys(self.diagnostic_codes))
        if len(diagnostics) > MAX_PER_HANDLE_DIAGNOSTICS or not all(
            isinstance(item, CancellationDiagnosticCode) for item in diagnostics
        ):
            raise CoordinatorError("adapter_diagnostics_invalid")
        object.__setattr__(self, "diagnostic_codes", diagnostics)


@runtime_checkable
class OperationControlAdapter(Protocol):
    """Trusted in-process adapter. Implement only advertised capabilities."""

    def request_cancel(self, context: CancellationContext) -> AdapterResponse: ...
    def request_pause(self, context: CancellationContext) -> AdapterResponse: ...
    def request_resume(self, context: CancellationContext) -> AdapterResponse: ...
    def request_stop_speech(self, context: CancellationContext) -> AdapterResponse: ...
    def observe_state(self, context: CancellationContext) -> AdapterResponse: ...
    def cleanup(self) -> None: ...


@dataclass(frozen=True, slots=True)
class OperationHandleSnapshot:
    operation_id: str
    generation: int
    execution_id: str | None
    task_id: str | None
    workflow_id: str | None
    session_id: str | None
    session_kind: str | None
    classification: str
    background_name: str | None
    state: str
    state_revision: int
    registered_at: datetime | None
    retired_at: datetime | None
    retired: bool
    signal_claimed: bool
    diagnostic_codes: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return {name: getattr(self, name) for name in self.__slots__}


class OperationHandle:
    """Non-serializable trusted live handle; never accepted from public data."""

    __slots__ = (
        "correlation", "capabilities", "classification", "background_name",
        "context", "_adapter", "_lock", "_ack_condition", "_state",
        "_state_revision", "_registered_at", "_retired_at", "_retired",
        "_signal_claimed", "_diagnostics",
    )

    def __init__(
        self,
        *,
        correlation: OperationCorrelation,
        capabilities: OperationCapabilities,
        classification: OperationClassification = OperationClassification.FOREGROUND,
        background_name: str | None = None,
        context: CancellationContext | None = None,
        adapter: OperationControlAdapter | object | None = None,
        initial_state: CancellationTargetState = CancellationTargetState.RUNNING,
    ) -> None:
        if not isinstance(correlation, OperationCorrelation):
            raise RegistryError("correlation_type_invalid")
        if not isinstance(capabilities, OperationCapabilities):
            raise RegistryError("capabilities_type_invalid")
        try:
            classification = OperationClassification(classification)
        except (TypeError, ValueError):
            raise RegistryError("classification_invalid") from None
        if classification is OperationClassification.BACKGROUND:
            _validate_background_name(background_name)
        elif background_name is not None:
            raise RegistryError("foreground_background_name_forbidden")
        if context is None:
            context = CancellationContext(correlation)
        if not isinstance(context, CancellationContext) or context.correlation != correlation:
            raise RegistryError("context_correlation_mismatch")
        if not isinstance(initial_state, CancellationTargetState):
            raise RegistryError("initial_state_invalid")
        self.correlation = correlation
        self.capabilities = capabilities
        self.classification = classification
        self.background_name = background_name
        self.context = context
        self._adapter = adapter
        self._validate_adapter()
        self._lock = RLock()
        self._ack_condition = Condition(self._lock)
        self._state = initial_state
        self._state_revision = 0
        self._registered_at: datetime | None = None
        self._retired_at: datetime | None = None
        self._retired = False
        self._signal_claimed = False
        self._diagnostics: list[CancellationDiagnosticCode] = []

    def __getstate__(self) -> object:
        raise TypeError("OperationHandle is not serializable")

    @property
    def operation_id(self) -> str:
        return self.correlation.operation_id

    @property
    def generation(self) -> int:
        return self.correlation.generation

    def _validate_adapter(self) -> None:
        required = {
            "can_cancel": "request_cancel",
            "can_pause": "request_pause",
            "can_resume": "request_resume",
            "can_stop_speech": "request_stop_speech",
        }
        for capability, method in required.items():
            if getattr(self.capabilities, capability) and not callable(
                getattr(self._adapter, method, None)
            ):
                raise RegistryError("adapter_method_missing")

    def _register(self, at: datetime) -> None:
        with self._lock:
            if self._retired:
                raise RegistryError("handle_already_retired")
            if self._registered_at is not None:
                raise RegistryError("handle_already_registered")
            self._registered_at = at
            self._state_revision += 1

    def _claim_signal(self) -> bool:
        with self._lock:
            if self._retired or self._state in _TERMINAL_TARGET_STATES:
                return False
            self._signal_claimed = True
            self._state_revision += 1
            return True

    def _retire(self, at: datetime) -> bool:
        with self._lock:
            if self._retired:
                return False
            self._retired = True
            self._retired_at = at
            self._state_revision += 1
            self._ack_condition.notify_all()
            return True

    def _detach_adapter(self) -> object | None:
        with self._lock:
            adapter = self._adapter
            self._adapter = None
            return adapter

    def adapter_method(self, name: str):
        with self._lock:
            if self._retired or self._adapter is None:
                return None
            return getattr(self._adapter, name, None)

    def current_state(self) -> CancellationTargetState:
        with self._lock:
            return self._state

    def complete_success(self) -> bool:
        """Report normal completion; cancellation terminal state always wins."""
        with self._lock:
            if self._state is CancellationTargetState.CANCELLED:
                self._add_diagnostic_locked(CancellationDiagnosticCode.STALE_RESULT_IGNORED)
                return False
            if self._state in _TERMINAL_TARGET_STATES:
                return False
            self._state = CancellationTargetState.COMPLETED
            self._state_revision += 1
            self._ack_condition.notify_all()
            return True

    def report_response(
        self, action: CancellationAction, response: AdapterResponse, *, late: bool = False
    ) -> bool:
        with self._lock:
            if self._retired:
                return False
            if late:
                self._add_diagnostic_locked(CancellationDiagnosticCode.LATE_ACKNOWLEDGEMENT)
            for diagnostic in response.diagnostic_codes:
                self._add_diagnostic_locked(diagnostic)
            if self._state is CancellationTargetState.COMPLETED:
                self._add_diagnostic_locked(CancellationDiagnosticCode.STALE_RESULT_IGNORED)
                return False
            if self._state is CancellationTargetState.CANCELLED and action is not CancellationAction.PAUSE:
                return False
            if action is CancellationAction.RESUME and (
                self._state in _TERMINAL_TARGET_STATES
                or self._state is CancellationTargetState.CANCELLATION_REQUESTED
                or self.context.is_cancel_requested() or self.context.is_terminal()
                or self.context.is_pause_requested()
            ):
                self._add_diagnostic_locked(CancellationDiagnosticCode.STALE_RESULT_IGNORED)
                return False
            target = response.target_state
            if response.result is AdapterControlResult.COMPLETED:
                if action in {CancellationAction.CANCEL, CancellationAction.STOP_SPEAKING}:
                    target = CancellationTargetState.CANCELLED
                elif action is CancellationAction.PAUSE:
                    if self.context.is_cancel_requested():
                        self._add_diagnostic_locked(CancellationDiagnosticCode.STALE_RESULT_IGNORED)
                        return False
                    target = CancellationTargetState.PAUSED
                elif action is CancellationAction.RESUME:
                    target = CancellationTargetState.RUNNING
            elif response.result in {
                AdapterControlResult.ACCEPTED, AdapterControlResult.ALREADY_REQUESTED,
                AdapterControlResult.ACKNOWLEDGED,
            }:
                target = {
                    CancellationAction.CANCEL: CancellationTargetState.CANCELLATION_REQUESTED,
                    CancellationAction.STOP_SPEAKING: CancellationTargetState.CANCELLATION_REQUESTED,
                    CancellationAction.PAUSE: CancellationTargetState.PAUSE_REQUESTED,
                    CancellationAction.RESUME: CancellationTargetState.RESUME_REQUESTED,
                }[action]
            elif response.result is AdapterControlResult.COMPLETED_BEFORE_REQUEST:
                target = CancellationTargetState.COMPLETED
            elif response.result is AdapterControlResult.UNSUPPORTED:
                target = CancellationTargetState.UNSUPPORTED
            elif response.result is AdapterControlResult.REJECTED:
                target = CancellationTargetState.REJECTED
            elif response.result is AdapterControlResult.FAILED:
                target = CancellationTargetState.FAILED
            self._state = target
            self._state_revision += 1
            self._ack_condition.notify_all()
            return True

    def _commit_resume_response(self, token, response: AdapterResponse) -> bool:
        # Retirement/completion cannot win between validation and releasing
        # the exact paused context. No adapter or wait occurs in this cut.
        with self._lock:
            if (self._retired or self._state in _TERMINAL_TARGET_STATES
                    or self._state is CancellationTargetState.CANCELLATION_REQUESTED):
                return False
            with self.context._condition:
                if not self.context._finish_resume_dispatch(token, commit=True):
                    return False
                return self.report_response(CancellationAction.RESUME, response)

    def add_diagnostic(self, code: CancellationDiagnosticCode) -> None:
        with self._lock:
            self._add_diagnostic_locked(code)

    def _add_diagnostic_locked(self, code: CancellationDiagnosticCode) -> None:
        if code not in self._diagnostics:
            if len(self._diagnostics) == MAX_PER_HANDLE_DIAGNOSTICS:
                self._diagnostics.pop(0)
            self._diagnostics.append(code)

    def snapshot(self) -> OperationHandleSnapshot:
        with self._lock:
            return OperationHandleSnapshot(
                operation_id=self.operation_id,
                generation=self.generation,
                execution_id=self.correlation.execution_id,
                task_id=self.correlation.task_id,
                workflow_id=self.correlation.workflow_id,
                session_id=self.correlation.session_id,
                session_kind=(
                    None if self.correlation.session_kind is None
                    else self.correlation.session_kind.value
                ),
                classification=self.classification.value,
                background_name=self.background_name,
                state=self._state.value,
                state_revision=self._state_revision,
                registered_at=self._registered_at,
                retired_at=self._retired_at,
                retired=self._retired,
                signal_claimed=self._signal_claimed,
                diagnostic_codes=tuple(item.value for item in self._diagnostics),
            )


class RegistrationTicket:
    """Opaque, one-shot coordinator reservation.

    Instances are created only by :meth:`InterruptionCancellationCoordinator.reserve`.
    Owners may query the cancellation fence but all state transitions remain
    coordinator-locked.
    """

    __slots__ = (
        "handle", "_state", "_resolution", "_finalizer",
        "_fenced_request_ids", "_transaction",
    )

    def __init__(self, handle: OperationHandle, transaction: object | None = None) -> None:
        self.handle = handle
        self._state = RegistrationTicketState.RESERVED
        self._resolution = Event()
        self._finalizer: Callable[["RegistrationTicket"], None] | None = None
        self._fenced_request_ids: set[str] = set()
        self._transaction = transaction

    @property
    def operation_id(self) -> str:
        return self.handle.operation_id

    @property
    def generation(self) -> int:
        return self.handle.generation

    @property
    def state(self) -> RegistrationTicketState:
        return self._state


@dataclass(frozen=True, slots=True)
class ForegroundReference:
    operation_id: str
    generation: int

    def to_dict(self) -> dict[str, object]:
        return {"operation_id": self.operation_id, "generation": self.generation}


@dataclass(slots=True)
class _RequestRecord:
    request: CancellationRequest
    done: Event
    result: CancellationResult | None = None
    target_diagnostics: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class _TargetOutcome:
    handle: OperationHandle
    result: AdapterControlResult
    signal_delivered: bool
    acknowledged: bool
    effect_observed: bool
    target_state: CancellationTargetState
    diagnostic_codes: tuple[CancellationDiagnosticCode, ...]


class InterruptionCancellationCoordinator:
    """Bounded active-handle registry and synchronous cooperative coordinator."""

    def __init__(
        self,
        *,
        max_active_handles: int = MAX_ACTIVE_HANDLES,
        max_foreground_surfaces: int = MAX_FOREGROUND_SURFACES,
        max_background_names: int = MAX_BACKGROUND_NAMES,
        max_request_records: int = MAX_REQUEST_RECORDS,
        max_terminal_results: int = MAX_TERMINAL_RESULTS,
        max_per_request_handles: int = MAX_PER_REQUEST_HANDLES,
        adapter_wait_seconds: float = DEFAULT_ADAPTER_WAIT_SECONDS,
        stop_speech_wait_seconds: float = STOP_SPEECH_WAIT_SECONDS,
        monotonic_clock=monotonic,
        utc_clock=None,
    ) -> None:
        for name, value in (
            ("max_active_handles", max_active_handles),
            ("max_foreground_surfaces", max_foreground_surfaces),
            ("max_background_names", max_background_names),
            ("max_request_records", max_request_records),
            ("max_terminal_results", max_terminal_results),
            ("max_per_request_handles", max_per_request_handles),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise CoordinatorError(f"{name}_invalid")
        if max_per_request_handles > MAX_RESOLVED_OPERATION_IDS:
            raise CoordinatorError("max_per_request_handles_too_large")
        self._adapter_wait = _configured_timeout(adapter_wait_seconds)
        self._speech_wait = _configured_timeout(stop_speech_wait_seconds)
        if not callable(monotonic_clock) or (utc_clock is not None and not callable(utc_clock)):
            raise CoordinatorError("clock_invalid")
        self._monotonic = monotonic_clock
        self._utc = utc_clock or (lambda: datetime.now(timezone.utc))
        self._max_active = max_active_handles
        self._max_surfaces = max_foreground_surfaces
        self._max_background_names = max_background_names
        self._max_records = max_request_records
        self._max_terminal = min(max_terminal_results, max_request_records)
        self._max_targets = max_per_request_handles
        self._lock = RLock()
        self._lifecycle = CoordinatorLifecycle.RUNNING
        self._operations: dict[str, OperationHandle] = {}
        # Reserved tickets are visible to cancellation resolution but are not
        # active handles and therefore never appear in active snapshots.
        self._reservations: dict[str, RegistrationTicket] = {}
        self._active_tickets: dict[str, RegistrationTicket] = {}
        self._consumed_ticket_identities: set[tuple[str, int]] = set()
        self._executions: dict[str, OperationHandle] = {}
        self._tasks: dict[str, set[str]] = {}
        self._workflows: dict[str, set[str]] = {}
        self._sessions: dict[tuple[SessionKind, str], set[str]] = {}
        self._background: dict[str, set[str]] = {}
        self._foreground: dict[str, ForegroundReference] = {}
        self._speech: ForegroundReference | None = None
        self._requests: OrderedDict[str, _RequestRecord] = OrderedDict()
        self._terminal_summaries: OrderedDict[tuple[str, int], OperationHandleSnapshot] = OrderedDict()
        self._shutdown_result: CancellationResult | None = None
        self._shutdown_request_id: str | None = None
        self._shutdown_done = Event()
        self._shutdown_prepared = Event()
        self._shutdown_handles: tuple[OperationHandle, ...] = ()
        self._shutdown_finalizing = False
        self._shutdown_sequence = 0

    @property
    def lifecycle(self) -> CoordinatorLifecycle:
        with self._lock:
            return self._lifecycle

    def reserve(
        self,
        handle: OperationHandle,
        *,
        transaction: object | None = None,
    ) -> RegistrationTicket:
        """Atomically make an exact operation/generation cancellably known.

        Queue/workflow owners must reserve before exposing the correlation or
        preparing dispatchable work.  Reservation intentionally does not call
        adapters and does not make the handle active.
        """
        if not isinstance(handle, OperationHandle):
            raise RegistryError("handle_type_invalid")
        if handle.snapshot().retired:
            raise RegistryError("handle_already_retired")
        with self._lock:
            if self._lifecycle is not CoordinatorLifecycle.RUNNING:
                raise RegistryError("registration_rejected_during_shutdown")
            if len(self._operations) + len(self._reservations) >= self._max_active:
                raise RegistryError("active_handle_limit")
            identity = (handle.operation_id, handle.generation)
            if identity in self._consumed_ticket_identities:
                raise RegistryError("ticket_generation_consumed")
            if handle.operation_id in self._operations or handle.operation_id in self._reservations:
                raise RegistryError("duplicate_operation_id")
            execution_id = handle.correlation.execution_id
            if execution_id is not None and (
                execution_id in self._executions
                or any(
                    ticket.handle.correlation.execution_id == execution_id
                    for ticket in self._reservations.values()
                )
            ):
                raise RegistryError("duplicate_execution_id")
            if (
                handle.background_name is not None
                and handle.background_name not in self._background
                and len(self._background) >= self._max_background_names
            ):
                raise RegistryError("background_name_limit")
            ticket = RegistrationTicket(handle, transaction)
            bind_ticket = getattr(transaction, "bind_ticket", None)
            if callable(bind_ticket):
                bind_ticket(ticket)
            self._reservations[handle.operation_id] = ticket
            self._index_add(self._tasks, handle.correlation.task_id, handle.operation_id)
            self._index_add(self._workflows, handle.correlation.workflow_id, handle.operation_id)
            if handle.correlation.session_id is not None:
                assert isinstance(handle.correlation.session_kind, SessionKind)
                self._index_add(
                    self._sessions,
                    (handle.correlation.session_kind, handle.correlation.session_id),
                    handle.operation_id,
                )
            self._index_add(self._background, handle.background_name, handle.operation_id)
            return ticket

    def set_registration_finalizer(
        self,
        ticket: RegistrationTicket,
        finalizer: Callable[[RegistrationTicket], None],
    ) -> None:
        """Attach one idempotent owner cleanup hook before activation."""
        if not isinstance(ticket, RegistrationTicket) or not callable(finalizer):
            raise RegistryError("registration_finalizer_invalid")
        with self._lock:
            current = self._reservations.get(ticket.operation_id)
            if current is not ticket or ticket._state not in {
                RegistrationTicketState.RESERVED,
                RegistrationTicketState.FENCED_FOR_CANCEL,
            }:
                raise RegistryError("registration_ticket_not_reservable")
            if ticket._finalizer is not None:
                raise RegistryError("registration_finalizer_already_set")
            ticket._finalizer = finalizer

    def fence(self, ticket: RegistrationTicket, *, request_id: str | None = None) -> bool:
        """Prevent one reservation from activating; safe during shutdown."""
        if not isinstance(ticket, RegistrationTicket):
            raise RegistryError("registration_ticket_invalid")
        with self._lock:
            current = self._reservations.get(ticket.operation_id)
            if current is not ticket:
                return False
            if ticket._state is RegistrationTicketState.RESERVED:
                ticket._state = RegistrationTicketState.FENCED_FOR_CANCEL
            if ticket._state is not RegistrationTicketState.FENCED_FOR_CANCEL:
                return False
            if request_id is not None:
                ticket._fenced_request_ids.add(request_id)
            return True

    def activate(self, ticket: RegistrationTicket) -> OperationHandleSnapshot | None:
        """Move one unfenced reservation to ACTIVE, never publishing queue work."""
        if not isinstance(ticket, RegistrationTicket):
            raise RegistryError("registration_ticket_invalid")
        with self._lock:
            current = self._reservations.get(ticket.operation_id)
            if current is not ticket:
                raise RegistryError("registration_ticket_not_reserved")
            if ticket._state is RegistrationTicketState.FENCED_FOR_CANCEL:
                return None
            if ticket._state is not RegistrationTicketState.RESERVED:
                raise RegistryError("registration_ticket_not_reservable")
            ticket.handle._register(self._now())
            self._reservations.pop(ticket.operation_id, None)
            self._operations[ticket.operation_id] = ticket.handle
            self._active_tickets[ticket.operation_id] = ticket
            if ticket.handle.correlation.execution_id is not None:
                self._executions[ticket.handle.correlation.execution_id] = ticket.handle
            ticket._state = RegistrationTicketState.ACTIVE
            return ticket.handle.snapshot()

    def abort(self, ticket: RegistrationTicket) -> bool:
        """Consume a reservation after its owner has compensated provisional work."""
        if not isinstance(ticket, RegistrationTicket):
            raise RegistryError("registration_ticket_invalid")
        terminalize = getattr(ticket._transaction, "abort_ticket", None)
        if callable(terminalize):
            return bool(terminalize())
        adapter: object | None = None
        finalizer: Callable[[RegistrationTicket], None] | None = None
        with self._lock:
            if ticket._state in {RegistrationTicketState.ABORTED, RegistrationTicketState.RETIRED}:
                return False
            reserved = self._reservations.get(ticket.operation_id)
            active = self._operations.get(ticket.operation_id)
            if reserved is not ticket and active is not ticket.handle:
                return False
            if reserved is ticket:
                self._reservations.pop(ticket.operation_id, None)
            if active is ticket.handle:
                self._remove_indexes_locked(ticket.handle)
                adapter = ticket.handle._detach_adapter()
            else:
                self._remove_indexes_locked(ticket.handle)
            self._active_tickets.pop(ticket.operation_id, None)
            ticket.handle._retire(self._now())
            ticket._state = RegistrationTicketState.ABORTED
            self._consumed_ticket_identities.add((ticket.operation_id, ticket.generation))
            finalizer = ticket._finalizer
        self._safe_cleanup(adapter)
        self._run_ticket_finalizer(ticket, finalizer)
        ticket._resolution.set()
        return True

    def ticket_is_fenced(self, ticket: RegistrationTicket) -> bool:
        if not isinstance(ticket, RegistrationTicket):
            raise RegistryError("registration_ticket_invalid")
        with self._lock:
            return ticket._state is RegistrationTicketState.FENCED_FOR_CANCEL

    def register(self, handle: OperationHandle) -> OperationHandleSnapshot:
        """Compatibility registration: reserve then immediately activate."""
        ticket = self.reserve(handle)
        snapshot = self.activate(ticket)
        if snapshot is None:
            self.abort(ticket)
            raise RegistryError("registration_fenced")
        return snapshot

    register_handle = register

    def lookup_operation(self, operation_id: str) -> OperationHandle | None:
        with self._lock:
            return self._operations.get(operation_id)

    def lookup_execution(self, execution_id: str) -> OperationHandle | None:
        with self._lock:
            return self._executions.get(execution_id)

    def set_foreground(
        self, handle: OperationHandle, *, surface: str = DEFAULT_SURFACE
    ) -> ForegroundReference:
        _validate_surface(surface)
        with self._lock:
            current = self._operations.get(handle.operation_id)
            if current is not handle or current.generation != handle.generation:
                raise RegistryError("foreground_handle_not_active")
            if surface not in self._foreground and len(self._foreground) >= self._max_surfaces:
                raise RegistryError("foreground_surface_limit")
            reference = ForegroundReference(handle.operation_id, handle.generation)
            self._foreground[surface] = reference
            return reference

    def get_foreground(self, *, surface: str = DEFAULT_SURFACE) -> ForegroundReference | None:
        _validate_surface(surface)
        with self._lock:
            return self._foreground.get(surface)

    def compare_and_clear_foreground(
        self, operation_id: str, generation: int, *, surface: str = DEFAULT_SURFACE
    ) -> bool:
        _validate_surface(surface)
        reference = ForegroundReference(operation_id, generation)
        with self._lock:
            if self._foreground.get(surface) != reference:
                return False
            del self._foreground[surface]
            return True

    def set_current_speech(self, handle: OperationHandle) -> ForegroundReference:
        with self._lock:
            current = self._operations.get(handle.operation_id)
            if current is not handle or current.generation != handle.generation:
                raise RegistryError("speech_handle_not_active")
            if not handle.capabilities.can_stop_speech:
                raise RegistryError("speech_capability_required")
            self._speech = ForegroundReference(handle.operation_id, handle.generation)
            return self._speech

    def get_current_speech(self) -> ForegroundReference | None:
        """Return the exact current-speech generation without scanning handles."""
        with self._lock:
            return self._speech

    def compare_and_clear_current_speech(self, operation_id: str, generation: int) -> bool:
        reference = ForegroundReference(operation_id, generation)
        with self._lock:
            if self._speech != reference:
                return False
            self._speech = None
            return True

    def retire(self, operation_id: str, generation: int) -> bool:
        adapter: object | None = None
        ticket: RegistrationTicket | None = None
        finalizer: Callable[[RegistrationTicket], None] | None = None
        with self._lock:
            handle = self._operations.get(operation_id)
            if handle is None:
                return False
            if handle.generation != generation:
                return False
            ticket = self._active_tickets.get(operation_id)
            terminalize = getattr(
                None if ticket is None else ticket._transaction,
                "retire_ticket",
                None,
            )
        if callable(terminalize):
            return bool(terminalize())
        with self._lock:
            handle = self._operations.get(operation_id)
            if handle is None or handle.generation != generation:
                return False
            self._remove_indexes_locked(handle)
            ticket = self._active_tickets.pop(operation_id, None)
            if ticket is not None:
                ticket._state = RegistrationTicketState.RETIRED
                self._consumed_ticket_identities.add((ticket.operation_id, ticket.generation))
                finalizer = ticket._finalizer
            handle._retire(self._now())
            snapshot = handle.snapshot()
            self._remember_terminal_locked(snapshot)
            adapter = handle._detach_adapter()
        self._safe_cleanup(adapter)
        if ticket is not None:
            self._run_ticket_finalizer(ticket, finalizer)
            ticket._resolution.set()
        return True

    def _begin_transaction_terminalization(self, ticket: RegistrationTicket) -> bool:
        """Mark one transaction-owned ticket terminalizing without queue I/O.

        The registration transaction owns the queue transition.  This method is
        deliberately coordinator-lock-only so no registry lock is held while
        storage or file locking is acquired.
        """
        if not isinstance(ticket, RegistrationTicket):
            raise RegistryError("registration_ticket_invalid")
        with self._lock:
            if ticket._state in {
                RegistrationTicketState.ABORTED,
                RegistrationTicketState.RETIRED,
            }:
                return False
            if ticket._state is RegistrationTicketState.TERMINALIZING:
                return False
            reserved = self._reservations.get(ticket.operation_id)
            active = self._operations.get(ticket.operation_id)
            if reserved is not ticket and active is not ticket.handle:
                return False
            ticket._state = RegistrationTicketState.TERMINALIZING
            return True

    def _complete_transaction_terminalization(
        self,
        ticket: RegistrationTicket,
        *,
        retired: bool,
    ) -> tuple[object | None, Callable[[RegistrationTicket], None] | None] | None:
        """Detach a transaction-owned ticket only after durable queue resolution."""
        if not isinstance(ticket, RegistrationTicket):
            raise RegistryError("registration_ticket_invalid")
        with self._lock:
            if ticket._state is not RegistrationTicketState.TERMINALIZING:
                return None
            reserved = self._reservations.get(ticket.operation_id)
            active = self._operations.get(ticket.operation_id)
            if reserved is not ticket and active is not ticket.handle:
                return None
            adapter: object | None = None
            if reserved is ticket:
                self._reservations.pop(ticket.operation_id, None)
                self._remove_indexes_locked(ticket.handle)
            else:
                self._remove_indexes_locked(ticket.handle)
                adapter = ticket.handle._detach_adapter()
            self._active_tickets.pop(ticket.operation_id, None)
            ticket.handle._retire(self._now())
            if retired:
                self._remember_terminal_locked(ticket.handle.snapshot())
                ticket._state = RegistrationTicketState.RETIRED
            else:
                ticket._state = RegistrationTicketState.ABORTED
            self._consumed_ticket_identities.add((ticket.operation_id, ticket.generation))
            return adapter, ticket._finalizer

    retire_handle = retire

    def resolve_target(
        self, target: CancellationTarget, scope: CancellationScope
    ) -> tuple[OperationHandle, ...]:
        if not isinstance(target, CancellationTarget) or not isinstance(scope, CancellationScope):
            raise CoordinatorError("target_type_invalid")
        with self._lock:
            return self._resolve_locked(target, scope)

    def process_request(self, request: CancellationRequest) -> CancellationResult:
        if not isinstance(request, CancellationRequest):
            raise CoordinatorError("request_type_invalid")
        if (
            request.scope is CancellationScope.SHUTDOWN
            or request.source is CancellationSource.SHUTDOWN
        ):
            return self.shutdown(request)
        with self._lock:
            existing = self._requests.get(request.cancellation_request_id)
            if existing is not None:
                if existing.request != request:
                    return self._result(
                        request, (), CancellationState.REJECTED,
                        CancellationTargetState.REJECTED,
                        CancellationResultReasonCode.CONTRACT_REJECTED,
                    )
                record = existing
                owner = False
            else:
                if self._lifecycle is not CoordinatorLifecycle.RUNNING:
                    return self._result(
                        request, (), CancellationState.REJECTED,
                        CancellationTargetState.REJECTED,
                        CancellationResultReasonCode.TARGET_REJECTED,
                    )
                self._make_record_room_locked()
                record = _RequestRecord(request=request, done=Event())
                self._requests[request.cancellation_request_id] = record
                owner = True
        if not owner:
            record.done.wait(self._request_wait(request))
            if record.result is None:
                raise CoordinatorError("duplicate_request_still_in_progress")
            return record.result
        try:
            result, diagnostics = self._process_owned(request)
        except CoordinatorError:
            result = self._result(
                request, (), CancellationState.FAILED,
                CancellationTargetState.FAILED,
                CancellationResultReasonCode.ADAPTER_FAILED,
                diagnostics=(CancellationDiagnosticCode.SIGNAL_NOT_DELIVERED,),
            )
            diagnostics = ()
        if result.state in {
            CancellationState.CANCELLED,
            CancellationState.COMPLETED_BEFORE_CANCEL,
            CancellationState.UNSUPPORTED,
            CancellationState.REJECTED,
            CancellationState.TIMED_OUT,
            CancellationState.FAILED,
        }:
            self._finalize_ticket_handles(result.resolved_operation_ids)
        with self._lock:
            record.result = result
            record.target_diagnostics = diagnostics[: self._max_targets]
            record.done.set()
            self._prune_records_locked()
        return result

    def query_result(self, cancellation_request_id: str) -> CancellationResult | None:
        with self._lock:
            record = self._requests.get(cancellation_request_id)
            if record is not None:
                return record.result
            if cancellation_request_id == self._shutdown_request_id:
                return self._shutdown_result
            return None

    def report_adapter_result(
        self,
        operation_id: str,
        generation: int,
        action: CancellationAction,
        response: AdapterResponse,
    ) -> bool:
        if not isinstance(action, CancellationAction) or not isinstance(response, AdapterResponse):
            raise CoordinatorError("late_result_type_invalid")
        with self._lock:
            handle = self._operations.get(operation_id)
            if handle is None or handle.generation != generation:
                return False
        changed = handle.report_response(action, response, late=True)
        if changed and response.result is AdapterControlResult.COMPLETED:
            self._ack_context(handle, action)
        return changed

    def shutdown(
        self, request: CancellationRequest | None = None, *, deadline_seconds: float | None = None
    ) -> CancellationResult:
        """Run the legacy one-call coordinator shutdown.

        Composition owners should use :meth:`begin_shutdown_cancellation` and
        :meth:`finish_shutdown` so final reporting and owned-resource cleanup
        can occur before live adapters and indexes are detached.
        """
        result = self.begin_shutdown_cancellation(
            request,
            deadline_seconds=deadline_seconds,
        )
        return self.finish_shutdown(result)

    def begin_shutdown_cancellation(
        self,
        request: CancellationRequest | None = None,
        *,
        deadline_seconds: float | None = None,
    ) -> CancellationResult:
        """Close coordinator admission and cancel one exact active snapshot.

        This stage intentionally leaves handles and callbacks attached.  It is
        safe for a composition lifecycle to report the truthful result and run
        exact domain cleanup before calling :meth:`finish_shutdown`.
        """
        if request is not None and not isinstance(request, CancellationRequest):
            raise CoordinatorError("shutdown_request_invalid")
        if request is not None and not (
            request.scope is CancellationScope.SHUTDOWN
            and request.source is CancellationSource.SHUTDOWN
        ):
            raise CoordinatorError("shutdown_request_invalid")
        wait_for_existing = False
        with self._lock:
            if self._lifecycle is CoordinatorLifecycle.SHUT_DOWN:
                if self._shutdown_result is None:
                    raise CoordinatorError("shutdown_result_unavailable")
                return self._shutdown_result
            if self._lifecycle is CoordinatorLifecycle.SHUTTING_DOWN:
                wait_for_existing = True
            else:
                self._lifecycle = CoordinatorLifecycle.SHUTTING_DOWN
                reservations = tuple(self._reservations.values())
                for ticket in reservations:
                    if ticket._state is RegistrationTicketState.RESERVED:
                        ticket._state = RegistrationTicketState.FENCED_FOR_CANCEL
                handles = tuple(sorted(self._operations.values(), key=lambda h: h.operation_id))
                self._shutdown_sequence += 1
                if request is None:
                    now = self._now()
                    request = CancellationRequest(
                        cancellation_request_id=f"shutdown_{self._shutdown_sequence}",
                        action=CancellationAction.CANCEL,
                        scope=CancellationScope.SHUTDOWN,
                        target=CancellationTarget(
                            CancellationTargetSelector.ALL_LOCALAGENT,
                            include_descendants=True,
                        ),
                        source=CancellationSource.SHUTDOWN,
                        requested_at=now,
                        reason_code="shutdown_requested",
                        deadline_ms=(
                            None if deadline_seconds is None
                            else max(1, min(300_000, int(deadline_seconds * 1000)))
                        ),
                    )
                self._shutdown_request_id = request.cancellation_request_id
        if wait_for_existing:
            if not self._shutdown_prepared.wait(MAX_ADAPTER_WAIT_SECONDS):
                raise CoordinatorError("shutdown_coalescing_timeout")
            with self._lock:
                if self._shutdown_result is None:
                    raise CoordinatorError("shutdown_result_unavailable")
                return self._shutdown_result
        assert request is not None
        # Registration owners perform their own exact queue/map compensation.
        # Shutdown may not detach while any of those owners can still publish.
        for ticket in reservations:
            terminalize = getattr(ticket._transaction, "abort_for_shutdown", None)
            if not callable(terminalize):
                terminalize = getattr(ticket._transaction, "abort_ticket", None)
            if callable(terminalize):
                terminalize()
        for ticket in reservations:
            if not ticket._resolution.wait(MAX_ADAPTER_WAIT_SECONDS):
                raise CoordinatorError("shutdown_registration_timeout")
        outcomes = self._dispatch_snapshot(request, handles, skip_foreground_check=True)
        result = self._aggregate(request, handles, outcomes)
        self._finalize_ticket_handles(result.resolved_operation_ids)
        with self._lock:
            self._shutdown_handles = handles
            self._shutdown_result = result
            self._shutdown_prepared.set()
        return result

    def finish_shutdown(
        self,
        result: CancellationResult | None = None,
    ) -> CancellationResult:
        """Detach exact shutdown-snapshot handles and close the coordinator."""
        wait_for_existing = False
        with self._lock:
            if self._lifecycle is CoordinatorLifecycle.SHUT_DOWN:
                if self._shutdown_result is None:
                    raise CoordinatorError("shutdown_result_unavailable")
                return self._shutdown_result
            if self._lifecycle is CoordinatorLifecycle.RUNNING:
                raise CoordinatorError("shutdown_not_prepared")
            if not self._shutdown_prepared.is_set() or self._shutdown_result is None:
                wait_for_existing = True
            elif self._shutdown_finalizing:
                wait_for_existing = True
            else:
                if result is not None and result is not self._shutdown_result:
                    raise CoordinatorError("shutdown_result_mismatch")
                self._shutdown_finalizing = True
                handles = self._shutdown_handles
        if wait_for_existing:
            if not self._shutdown_done.wait(MAX_ADAPTER_WAIT_SECONDS):
                raise CoordinatorError("shutdown_coalescing_timeout")
            with self._lock:
                if self._shutdown_result is None:
                    raise CoordinatorError("shutdown_result_unavailable")
                return self._shutdown_result

        transaction_tickets: list[RegistrationTicket] = []
        with self._lock:
            for handle in handles:
                ticket = self._active_tickets.get(handle.operation_id)
                if ticket is not None and callable(
                    getattr(ticket._transaction, "retire_ticket", None)
                ):
                    transaction_tickets.append(ticket)
        for ticket in transaction_tickets:
            if self.retire(ticket.operation_id, ticket.generation):
                continue
            with self._lock:
                if self._active_tickets.get(ticket.operation_id) is ticket:
                    raise CoordinatorError("shutdown_registration_terminalization_unresolved")

        adapters: list[object] = []
        with self._lock:
            for handle in handles:
                current = self._operations.get(handle.operation_id)
                if current is handle and current.generation == handle.generation:
                    self._remove_indexes_locked(handle)
                    handle._retire(self._now())
                    self._remember_terminal_locked(handle.snapshot())
                    adapter = handle._detach_adapter()
                    if adapter is not None:
                        adapters.append(adapter)
            self._foreground.clear()
            self._speech = None
        for adapter in adapters:
            self._safe_cleanup(adapter)
        with self._lock:
            self._lifecycle = CoordinatorLifecycle.SHUT_DOWN
            self._shutdown_handles = ()
            self._shutdown_done.set()
            assert self._shutdown_result is not None
            return self._shutdown_result

    def active_handle_snapshots(self) -> tuple[OperationHandleSnapshot, ...]:
        """Return the exact active operation/generation snapshot without scans."""
        with self._lock:
            return tuple(
                handle.snapshot()
                for handle in sorted(
                    self._operations.values(),
                    key=lambda item: (item.operation_id, item.generation),
                )
            )

    def snapshot(self) -> dict[str, object]:
        with self._lock:
            return {
                "lifecycle": self._lifecycle.value,
                "active_handle_count": len(self._operations),
                "reserved_registration_count": len(self._reservations),
                "active_operation_ids": tuple(sorted(self._operations)),
                "execution_index_count": len(self._executions),
                "task_index_count": len(self._tasks),
                "workflow_index_count": len(self._workflows),
                "session_index_count": len(self._sessions),
                "background_name_count": len(self._background),
                "foreground": {
                    key: value.to_dict() for key, value in sorted(self._foreground.items())
                },
                "current_speech": None if self._speech is None else self._speech.to_dict(),
                "request_record_count": len(self._requests),
                "terminal_summary_count": len(self._terminal_summaries),
            }

    def terminal_summary(
        self, operation_id: str, generation: int
    ) -> OperationHandleSnapshot | None:
        """Return one sanitized retained summary, never a live handle."""

        with self._lock:
            return self._terminal_summaries.get((operation_id, generation))

    def _process_owned(
        self, request: CancellationRequest
    ) -> tuple[CancellationResult, tuple[tuple[str, str], ...]]:
        try:
            with self._lock:
                handles = self._resolve_locked(request.target, request.scope)
        except RegistryError as error:
            reason = {
                "target_not_found": CancellationResultReasonCode.TARGET_NOT_FOUND,
                "target_ambiguous": CancellationResultReasonCode.TARGET_AMBIGUOUS,
                "stale_generation": CancellationResultReasonCode.STALE_GENERATION,
            }.get(error.code, CancellationResultReasonCode.TARGET_REJECTED)
            if (
                error.code == "target_not_found"
                and request.action is CancellationAction.STOP_SPEAKING
            ):
                return (
                    self._result(
                        request, (), CancellationState.COMPLETED_BEFORE_CANCEL,
                        CancellationTargetState.COMPLETED,
                        CancellationResultReasonCode.ALREADY_COMPLETED,
                        diagnostics=(CancellationDiagnosticCode.NO_ACTIVE_TARGET,),
                    ),
                    (),
                )
            if (
                error.code == "target_not_found"
                and request.target.selector is CancellationTargetSelector.OPERATION_ID
            ):
                with self._lock:
                    terminal = [
                        summary
                        for (operation_id, generation), summary in self._terminal_summaries.items()
                        if operation_id == request.target.value
                        and (
                            request.target.expected_generation is None
                            or generation == request.target.expected_generation
                        )
                    ]
                if terminal and terminal[-1].state == CancellationTargetState.COMPLETED.value:
                    return (
                        self._result(
                            request, (terminal[-1],),
                            CancellationState.COMPLETED_BEFORE_CANCEL,
                            CancellationTargetState.COMPLETED,
                            CancellationResultReasonCode.ALREADY_COMPLETED,
                            diagnostics=(CancellationDiagnosticCode.ALREADY_COMPLETED,),
                        ),
                        (),
                    )
                if terminal and terminal[-1].state == CancellationTargetState.CANCELLED.value:
                    return (
                        self._result(
                            request, (terminal[-1],), CancellationState.CANCELLED,
                            CancellationTargetState.CANCELLED,
                            CancellationResultReasonCode.EFFECT_OBSERVED,
                            signal_delivered=True,
                            target_acknowledged=True,
                            effect_observed=True,
                            diagnostics=(CancellationDiagnosticCode.EFFECT_OBSERVED,),
                        ),
                        (),
                    )
            return (
                self._result(
                    request, (), CancellationState.REJECTED,
                    CancellationTargetState.REJECTED, reason,
                    diagnostics=(CancellationDiagnosticCode.SIGNAL_NOT_DELIVERED,),
                ),
                (),
            )
        with self._lock:
            reserved = tuple(
                ticket
                for handle in handles
                if (ticket := self._reservations.get(handle.operation_id)) is not None
                and ticket.handle is handle
            )
        if reserved:
            if request.action not in {
                CancellationAction.CANCEL,
                CancellationAction.STOP_SPEAKING,
            }:
                return (
                    self._result(
                        request, handles, CancellationState.REJECTED,
                        CancellationTargetState.REJECTED,
                        CancellationResultReasonCode.TARGET_REJECTED,
                        diagnostics=(CancellationDiagnosticCode.SIGNAL_NOT_DELIVERED,),
                    ),
                    (),
                )
            for ticket in reserved:
                self.fence(ticket, request_id=request.cancellation_request_id)
            active = tuple(handle for handle in handles if handle not in {ticket.handle for ticket in reserved})
            outcomes = self._dispatch_snapshot(request, active)
            deadline = monotonic() + self._effective_wait(request)
            for ticket in reserved:
                remaining = max(0.0, deadline - monotonic())
                if not ticket._resolution.wait(remaining):
                    return (
                        self._result(
                            request, handles, CancellationState.TIMED_OUT,
                            CancellationTargetState.TIMED_OUT,
                            CancellationResultReasonCode.DEADLINE_EXPIRED,
                            signal_delivered=True,
                            diagnostics=(CancellationDiagnosticCode.DEADLINE_EXPIRED,),
                        ),
                        (),
                    )
            reserved_outcomes = tuple(
                _TargetOutcome(
                    ticket.handle,
                    AdapterControlResult.COMPLETED,
                    True,
                    True,
                    True,
                    CancellationTargetState.CANCELLED,
                    (CancellationDiagnosticCode.EFFECT_OBSERVED,),
                )
                for ticket in reserved
            )
            combined = outcomes + reserved_outcomes
            result = self._aggregate(request, handles, combined)
            diagnostics = tuple((item.handle.operation_id, item.result.value) for item in combined)
            return result, diagnostics
        unsupported = [h for h in handles if not self._supports(h, request.action)]
        if unsupported and len(handles) == 1:
            capability = _capability_for(request.action)
            return (
                self._result(
                    request, handles, CancellationState.UNSUPPORTED,
                    CancellationTargetState.UNSUPPORTED,
                    CancellationResultReasonCode.CAPABILITY_UNSUPPORTED,
                    unsupported_capability=capability,
                    diagnostics=(CancellationDiagnosticCode.ADAPTER_UNAVAILABLE,),
                ),
                ((unsupported[0].operation_id, "unsupported"),),
            )
        outcomes = self._dispatch_snapshot(request, handles)
        result = self._aggregate(request, handles, outcomes)
        diagnostics = tuple((item.handle.operation_id, item.result.value) for item in outcomes)
        return result, diagnostics

    def _dispatch_snapshot(
        self,
        request: CancellationRequest,
        handles: tuple[OperationHandle, ...],
        *,
        skip_foreground_check: bool = False,
    ) -> tuple[_TargetOutcome, ...]:
        outcomes: list[_TargetOutcome] = []
        for handle in handles:
            if not self._supports(handle, request.action):
                outcomes.append(_unsupported_outcome(handle))
                continue
            with self._lock:
                current = self._operations.get(handle.operation_id)
                exact = current is handle and current.generation == handle.generation
                if exact and not skip_foreground_check and request.target.selector is CancellationTargetSelector.CURRENT_FOREGROUND:
                    exact = self._foreground.get(DEFAULT_SURFACE) == ForegroundReference(
                        handle.operation_id, handle.generation
                    )
                if exact and not skip_foreground_check and request.target.selector is CancellationTargetSelector.CURRENT_SPEECH:
                    exact = self._speech == ForegroundReference(handle.operation_id, handle.generation)
                claimed = exact and handle._claim_signal()
            if not claimed:
                state = handle.current_state()
                already_effective = (
                    state is CancellationTargetState.CANCELLED
                    and request.action
                    in {CancellationAction.CANCEL, CancellationAction.STOP_SPEAKING}
                ) or (
                    state is CancellationTargetState.PAUSED
                    and request.action is CancellationAction.PAUSE
                )
                adapter_result = (
                    AdapterControlResult.COMPLETED
                    if already_effective
                    else AdapterControlResult.COMPLETED_BEFORE_REQUEST
                    if state is CancellationTargetState.COMPLETED
                    else AdapterControlResult.REJECTED
                )
                outcomes.append(
                    _TargetOutcome(
                        handle,
                        adapter_result,
                        already_effective,
                        already_effective,
                        already_effective,
                        state
                        if state
                        in {
                            CancellationTargetState.COMPLETED,
                            CancellationTargetState.CANCELLED,
                            CancellationTargetState.PAUSED,
                        }
                        else CancellationTargetState.REJECTED,
                        (
                            CancellationDiagnosticCode.EFFECT_OBSERVED
                            if already_effective
                            else CancellationDiagnosticCode.STALE_RESULT_IGNORED
                        ,),
                    )
                )
                continue
            outcomes.append(self._invoke_one(request, handle))
        return tuple(outcomes)

    def _invoke_one(self, request: CancellationRequest, handle: OperationHandle) -> _TargetOutcome:
        state_before = handle.current_state()
        if state_before in _TERMINAL_TARGET_STATES:
            return _TargetOutcome(
                handle, AdapterControlResult.COMPLETED_BEFORE_REQUEST,
                False, False, False, state_before,
                (CancellationDiagnosticCode.ALREADY_COMPLETED,),
            )
        method_name = {
            CancellationAction.CANCEL: "request_cancel",
            CancellationAction.PAUSE: "request_pause",
            CancellationAction.RESUME: "request_resume",
            CancellationAction.STOP_SPEAKING: "request_stop_speech",
        }[request.action]
        method = handle.adapter_method(method_name)
        if method is None:
            return _unsupported_outcome(handle)
        if request.action is CancellationAction.RESUME:
            return self._invoke_resume(request, handle, method)
        try:
            self._prepare_context(handle.context, request.action)
            response = method(handle.context)
            if not isinstance(response, AdapterResponse):
                raise CoordinatorError("adapter_response_type_invalid")
        except CancellationContextError:
            response = AdapterResponse(
                AdapterControlResult.REJECTED,
                CancellationTargetState.REJECTED,
                diagnostic_codes=(CancellationDiagnosticCode.SIGNAL_NOT_DELIVERED,),
            )
        except Exception:
            response = AdapterResponse(
                AdapterControlResult.FAILED,
                CancellationTargetState.FAILED,
                diagnostic_codes=(CancellationDiagnosticCode.ADAPTER_UNAVAILABLE,),
            )
        signal = response.result in {
            AdapterControlResult.ACCEPTED,
            AdapterControlResult.ALREADY_REQUESTED,
            AdapterControlResult.ACKNOWLEDGED,
            AdapterControlResult.COMPLETED,
        }
        handle.report_response(request.action, response)
        if response.result is AdapterControlResult.COMPLETED:
            self._ack_context(handle, request.action)
        wait_seconds = self._effective_wait(request)
        observed = response
        if (
            response.result in {
                AdapterControlResult.ACCEPTED,
                AdapterControlResult.ALREADY_REQUESTED,
                AdapterControlResult.ACKNOWLEDGED,
            }
            and handle.capabilities.supports_deadline_acknowledgement
            and wait_seconds > 0
        ):
            acknowledged = self._wait_context(handle.context, request.action, wait_seconds)
            if acknowledged:
                observed = self._observe(handle, request.action)
                if observed.result is AdapterControlResult.COMPLETED:
                    handle.report_response(request.action, observed)
                    self._ack_context(handle, request.action)
            else:
                return _TargetOutcome(
                    handle, AdapterControlResult.FAILED, signal,
                    response.acknowledged, False, CancellationTargetState.TIMED_OUT,
                    tuple(dict.fromkeys(response.diagnostic_codes + (
                        CancellationDiagnosticCode.DEADLINE_EXPIRED,
                    ))),
                )
        return _TargetOutcome(
            handle=handle,
            result=observed.result,
            signal_delivered=signal,
            acknowledged=observed.acknowledged or response.acknowledged,
            effect_observed=observed.effect_observed,
            target_state=handle.current_state(),
            diagnostic_codes=tuple(dict.fromkeys(
                observed.diagnostic_codes
                + ((CancellationDiagnosticCode.SIGNAL_DELIVERED,) if signal else ())
            )),
        )

    def _invoke_resume(self, request: CancellationRequest, handle: OperationHandle, method) -> _TargetOutcome:
        # Pause remains effective until this exact callback and its bounded
        # acknowledgement have established completion. No owner lock spans
        # adapter code or waits. A failed control does not terminalize the work:
        # its last verified state remains available to original Cancel/recovery.
        context = handle.context
        token = None
        signal = False
        try:
            token = context._begin_resume_dispatch()
            try:
                response = method(context)
            finally:
                context._resume_callback_returned(token)
            if not isinstance(response, AdapterResponse):
                raise CoordinatorError("adapter_response_type_invalid")
            signal = response.result in {
                AdapterControlResult.ACCEPTED, AdapterControlResult.ALREADY_REQUESTED,
                AdapterControlResult.ACKNOWLEDGED, AdapterControlResult.COMPLETED,
            }
            if (response.result in {
                AdapterControlResult.ACCEPTED, AdapterControlResult.ALREADY_REQUESTED,
                AdapterControlResult.ACKNOWLEDGED,
            } and handle.capabilities.supports_deadline_acknowledgement):
                if not context._wait_resume_dispatch(token, self._effective_wait(request)):
                    return _TargetOutcome(
                        handle, AdapterControlResult.FAILED, signal, response.acknowledged,
                        False, CancellationTargetState.TIMED_OUT,
                        (CancellationDiagnosticCode.DEADLINE_EXPIRED,),
                    )
                response = self._observe(handle, CancellationAction.RESUME)
            if (response.result is AdapterControlResult.COMPLETED
                    and response.target_state is CancellationTargetState.RUNNING
                    and response.acknowledged and response.effect_observed):
                if handle._commit_resume_response(token, response):
                    return _TargetOutcome(
                        handle, response.result, signal, True, True,
                        CancellationTargetState.RUNNING,
                        tuple(dict.fromkeys(response.diagnostic_codes + (
                            CancellationDiagnosticCode.SIGNAL_DELIVERED,
                        ))),
                    )
                response = AdapterResponse(
                    AdapterControlResult.FAILED, handle.current_state(),
                    diagnostic_codes=(CancellationDiagnosticCode.STALE_RESULT_IGNORED,),
                )
            # A completed response for another state cannot establish Resume.
            result = (AdapterControlResult.FAILED
                      if response.result is AdapterControlResult.COMPLETED else response.result)
            return _TargetOutcome(
                handle, result, signal, response.acknowledged, False,
                handle.current_state(), response.diagnostic_codes,
            )
        except CancellationContextError:
            return _TargetOutcome(
                handle, AdapterControlResult.REJECTED, signal, False, False,
                handle.current_state(), (CancellationDiagnosticCode.STALE_RESULT_IGNORED,),
            )
        except Exception:
            return _TargetOutcome(
                handle, AdapterControlResult.FAILED, signal, False, False,
                handle.current_state(), (CancellationDiagnosticCode.ADAPTER_UNAVAILABLE,),
            )
        finally:
            if token is not None:
                context._finish_resume_dispatch(token, commit=False)

    def _observe(self, handle: OperationHandle, action: CancellationAction) -> AdapterResponse:
        context = handle.context.snapshot()
        if action in {CancellationAction.CANCEL, CancellationAction.STOP_SPEAKING} and context.cancellation_acknowledged:
            return AdapterResponse(
                AdapterControlResult.COMPLETED,
                CancellationTargetState.CANCELLED,
                True, True,
                (CancellationDiagnosticCode.TARGET_ACKNOWLEDGED, CancellationDiagnosticCode.EFFECT_OBSERVED),
            )
        if action is CancellationAction.PAUSE and context.paused_acknowledged:
            return AdapterResponse(
                AdapterControlResult.COMPLETED,
                CancellationTargetState.PAUSED,
                True, True,
                (CancellationDiagnosticCode.TARGET_ACKNOWLEDGED, CancellationDiagnosticCode.EFFECT_OBSERVED),
            )
        if action is CancellationAction.RESUME and (context.cancel_requested or context.terminal):
            return AdapterResponse(
                AdapterControlResult.REJECTED, handle.current_state(),
                diagnostic_codes=(CancellationDiagnosticCode.STALE_RESULT_IGNORED,),
            )
        observer = handle.adapter_method("observe_state")
        if observer is None:
            return AdapterResponse(
                AdapterControlResult.ACKNOWLEDGED,
                handle.current_state(),
                acknowledged=True,
                effect_observed=False,
                diagnostic_codes=(CancellationDiagnosticCode.EFFECT_NOT_OBSERVED,),
            )
        try:
            response = observer(handle.context)
            if not isinstance(response, AdapterResponse):
                raise CoordinatorError("adapter_response_type_invalid")
            return response
        except Exception:
            return AdapterResponse(
                AdapterControlResult.FAILED,
                CancellationTargetState.FAILED,
                diagnostic_codes=(CancellationDiagnosticCode.ADAPTER_UNAVAILABLE,),
            )

    def _aggregate(
        self,
        request: CancellationRequest,
        handles: tuple[OperationHandle, ...],
        outcomes: tuple[_TargetOutcome, ...],
    ) -> CancellationResult:
        if not outcomes:
            return self._result(
                request, handles, CancellationState.COMPLETED_BEFORE_CANCEL,
                CancellationTargetState.COMPLETED,
                CancellationResultReasonCode.ALREADY_COMPLETED,
                diagnostics=(CancellationDiagnosticCode.NO_ACTIVE_TARGET,),
            )
        results = {item.result for item in outcomes}
        timed_out = any(item.target_state is CancellationTargetState.TIMED_OUT for item in outcomes)
        diagnostics = tuple(dict.fromkeys(
            code for item in outcomes for code in item.diagnostic_codes
        ))[:16]
        signal = any(item.signal_delivered for item in outcomes)
        ack = bool(outcomes) and all(
            item.acknowledged or item.result is AdapterControlResult.COMPLETED_BEFORE_REQUEST
            for item in outcomes
        )
        all_effect_accounted = all(
            item.effect_observed or item.result is AdapterControlResult.COMPLETED_BEFORE_REQUEST
            for item in outcomes
        )
        if timed_out:
            return self._result(
                request, handles, CancellationState.TIMED_OUT,
                CancellationTargetState.TIMED_OUT,
                CancellationResultReasonCode.DEADLINE_EXPIRED,
                signal_delivered=signal,
                target_acknowledged=ack and signal,
                diagnostics=diagnostics + (CancellationDiagnosticCode.DEADLINE_EXPIRED,),
            )
        if results == {AdapterControlResult.COMPLETED_BEFORE_REQUEST}:
            return self._result(
                request, handles, CancellationState.COMPLETED_BEFORE_CANCEL,
                CancellationTargetState.COMPLETED,
                CancellationResultReasonCode.ALREADY_COMPLETED,
                diagnostics=diagnostics + (CancellationDiagnosticCode.ALREADY_COMPLETED,),
            )
        if all_effect_accounted and results <= {
            AdapterControlResult.COMPLETED,
            AdapterControlResult.COMPLETED_BEFORE_REQUEST,
        }:
            state = (
                CancellationState.PAUSED
                if request.action is CancellationAction.PAUSE
                else CancellationState.RESUMING
                if request.action is CancellationAction.RESUME
                else CancellationState.CANCELLED
            )
            target_state = {
                CancellationAction.PAUSE: CancellationTargetState.PAUSED,
                CancellationAction.RESUME: CancellationTargetState.RUNNING,
                CancellationAction.CANCEL: CancellationTargetState.CANCELLED,
                CancellationAction.STOP_SPEAKING: CancellationTargetState.CANCELLED,
            }[request.action]
            return self._result(
                request, handles, state, target_state,
                CancellationResultReasonCode.EFFECT_OBSERVED,
                signal_delivered=True, target_acknowledged=True,
                effect_observed=True,
                diagnostics=diagnostics + (CancellationDiagnosticCode.EFFECT_OBSERVED,),
            )
        if len(outcomes) == 1 and results == {AdapterControlResult.UNSUPPORTED}:
            return self._result(
                request, handles, CancellationState.UNSUPPORTED,
                CancellationTargetState.UNSUPPORTED,
                CancellationResultReasonCode.CAPABILITY_UNSUPPORTED,
                unsupported_capability=_capability_for(request.action),
                diagnostics=diagnostics,
            )
        if results & {
            AdapterControlResult.UNSUPPORTED,
            AdapterControlResult.REJECTED,
            AdapterControlResult.FAILED,
        }:
            state = CancellationState.FAILED if len(outcomes) > 1 else (
                CancellationState.REJECTED
                if AdapterControlResult.REJECTED in results
                else CancellationState.FAILED
            )
            target_state = (
                CancellationTargetState.REJECTED
                if state is CancellationState.REJECTED
                else CancellationTargetState.FAILED
            )
            return self._result(
                request, handles, state, target_state,
                CancellationResultReasonCode.ADAPTER_FAILED,
                signal_delivered=signal,
                target_acknowledged=ack and signal,
                diagnostics=diagnostics,
            )
        state = {
            CancellationAction.CANCEL: CancellationState.CANCELLING,
            CancellationAction.STOP_SPEAKING: CancellationState.CANCELLING,
            CancellationAction.PAUSE: CancellationState.PAUSING,
            CancellationAction.RESUME: CancellationState.RESUMING,
        }[request.action]
        target_state = {
            CancellationAction.CANCEL: CancellationTargetState.CANCELLATION_REQUESTED,
            CancellationAction.STOP_SPEAKING: CancellationTargetState.CANCELLATION_REQUESTED,
            CancellationAction.PAUSE: CancellationTargetState.PAUSE_REQUESTED,
            CancellationAction.RESUME: CancellationTargetState.RESUME_REQUESTED,
        }[request.action]
        return self._result(
            request, handles, state, target_state,
            CancellationResultReasonCode.TARGET_ACKNOWLEDGED if ack else CancellationResultReasonCode.SIGNAL_ACCEPTED,
            signal_delivered=signal,
            target_acknowledged=ack and signal,
            diagnostics=diagnostics,
        )

    def _result(
        self,
        request: CancellationRequest,
        handles: tuple[OperationHandle, ...],
        state: CancellationState,
        target_state: CancellationTargetState,
        reason: CancellationResultReasonCode,
        *,
        signal_delivered: bool = False,
        target_acknowledged: bool = False,
        effect_observed: bool = False,
        unsupported_capability: CancellationCapability | None = None,
        diagnostics: tuple[CancellationDiagnosticCode, ...] = (),
    ) -> CancellationResult:
        accepted_states = {
            CancellationState.ACCEPTED, CancellationState.CANCELLING,
            CancellationState.PAUSING, CancellationState.PAUSED,
            CancellationState.RESUMING, CancellationState.CANCELLED,
        }
        terminal_states = {
            CancellationState.CANCELLED, CancellationState.COMPLETED_BEFORE_CANCEL,
            CancellationState.UNSUPPORTED, CancellationState.REJECTED,
            CancellationState.TIMED_OUT, CancellationState.FAILED,
            CancellationState.PAUSED,
        }
        now = max(self._now(), request.requested_at)
        accepted_at = now if state in accepted_states else None
        acknowledged_at = now if target_acknowledged else None
        finished_at = now if state in terminal_states else None
        return CancellationResult(
            cancellation_request_id=request.cancellation_request_id,
            public_reference=_public_reference(request.cancellation_request_id),
            action=request.action,
            scope=request.scope,
            resolved_operation_ids=tuple(h.operation_id for h in handles),
            state=state,
            target_state=target_state,
            signal_delivered=signal_delivered,
            target_acknowledged=target_acknowledged,
            effect_observed=effect_observed,
            requested_at=request.requested_at,
            accepted_at=accepted_at,
            acknowledged_at=acknowledged_at,
            finished_at=finished_at,
            reason_code=reason,
            unsupported_capability=unsupported_capability,
            diagnostic_codes=tuple(dict.fromkeys(diagnostics))[:16],
        )

    def _resolve_locked(
        self, target: CancellationTarget, scope: CancellationScope
    ) -> tuple[OperationHandle, ...]:
        selector = target.selector
        if not _selector_scope_compatible(selector, scope):
            raise RegistryError("selector_scope_mismatch")
        handles: list[OperationHandle]
        if selector is CancellationTargetSelector.CURRENT_FOREGROUND:
            reference = self._foreground.get(DEFAULT_SURFACE)
            handles = self._reference_handles_locked(reference)
        elif selector is CancellationTargetSelector.CURRENT_SPEECH:
            handles = self._reference_handles_locked(self._speech)
            handles = [item for item in handles if item.capabilities.can_stop_speech]
        elif selector is CancellationTargetSelector.OPERATION_ID:
            operation_id = target.value or ""
            handle = self._operations.get(operation_id)
            if handle is None:
                ticket = self._reservations.get(operation_id)
                handle = None if ticket is None else ticket.handle
            handles = [] if handle is None else [handle]
        elif selector is CancellationTargetSelector.TASK_ID:
            handles = self._indexed_handles_locked(self._tasks, target.value)
        elif selector is CancellationTargetSelector.WORKFLOW_ID:
            handles = self._indexed_handles_locked(self._workflows, target.value)
        elif selector is CancellationTargetSelector.SESSION_ID:
            assert isinstance(target.session_kind, SessionKind)
            handles = self._indexed_handles_locked(
                self._sessions, (target.session_kind, target.value or "")
            )
        elif selector is CancellationTargetSelector.BACKGROUND_NAME:
            handles = self._indexed_handles_locked(self._background, target.value)
        elif selector is CancellationTargetSelector.ALL_LOCALAGENT:
            handles = list(self._operations.values())
        else:
            raise RegistryError("selector_unsupported")
        handles.sort(key=lambda item: (item.operation_id, item.generation))
        if not handles:
            raise RegistryError("target_not_found")
        if len(handles) > self._max_targets:
            raise RegistryError("resolved_target_limit")
        aggregate = (
            selector is CancellationTargetSelector.ALL_LOCALAGENT
            or target.include_descendants
            or scope in {CancellationScope.ALL_LOCALAGENT_WORK, CancellationScope.SHUTDOWN}
        )
        if len(handles) > 1 and not aggregate:
            raise RegistryError("target_ambiguous")
        if target.expected_generation is not None and any(
            item.generation != target.expected_generation for item in handles
        ):
            raise RegistryError("stale_generation")
        return tuple(handles)

    def _reference_handles_locked(
        self, reference: ForegroundReference | None
    ) -> list[OperationHandle]:
        if reference is None:
            return []
        handle = self._operations.get(reference.operation_id)
        if handle is None or handle.generation != reference.generation:
            raise RegistryError("stale_generation")
        return [handle]

    def _indexed_handles_locked(self, index, key) -> list[OperationHandle]:
        handles: list[OperationHandle] = []
        for item in sorted(index.get(key, ())):
            handle = self._operations.get(item)
            if handle is None:
                ticket = self._reservations.get(item)
                handle = None if ticket is None else ticket.handle
            if handle is not None:
                handles.append(handle)
        return handles

    @staticmethod
    def _index_add(index, key, operation_id: str) -> None:
        if key is not None:
            index.setdefault(key, set()).add(operation_id)

    @staticmethod
    def _index_remove(index, key, operation_id: str) -> None:
        if key is None:
            return
        values = index.get(key)
        if values is None:
            return
        values.discard(operation_id)
        if not values:
            index.pop(key, None)

    def _remove_indexes_locked(self, handle: OperationHandle) -> None:
        self._operations.pop(handle.operation_id, None)
        if handle.correlation.execution_id is not None:
            current = self._executions.get(handle.correlation.execution_id)
            if current is handle:
                self._executions.pop(handle.correlation.execution_id, None)
        self._index_remove(self._tasks, handle.correlation.task_id, handle.operation_id)
        self._index_remove(self._workflows, handle.correlation.workflow_id, handle.operation_id)
        if handle.correlation.session_id is not None:
            self._index_remove(
                self._sessions,
                (handle.correlation.session_kind, handle.correlation.session_id),
                handle.operation_id,
            )
        self._index_remove(self._background, handle.background_name, handle.operation_id)
        for surface, reference in tuple(self._foreground.items()):
            if reference == ForegroundReference(handle.operation_id, handle.generation):
                del self._foreground[surface]
        if self._speech == ForegroundReference(handle.operation_id, handle.generation):
            self._speech = None

    def _finalize_ticket_handles(self, operation_ids: tuple[str, ...]) -> None:
        """Run the one registered queued-work finalizer after adapter accounting."""
        tickets: list[RegistrationTicket] = []
        with self._lock:
            for operation_id in operation_ids:
                ticket = self._active_tickets.get(operation_id)
                if ticket is not None and ticket._finalizer is not None:
                    tickets.append(ticket)
        for ticket in tickets:
            self.retire(ticket.operation_id, ticket.generation)

    @staticmethod
    def _run_ticket_finalizer(
        ticket: RegistrationTicket,
        finalizer: Callable[[RegistrationTicket], None] | None,
    ) -> None:
        if finalizer is None:
            return
        try:
            finalizer(ticket)
        except Exception:
            # Owner finalizers are cleanup-only and intentionally cannot make
            # a completed cancellation result untruthful.
            pass

    def _remember_terminal_locked(self, snapshot: OperationHandleSnapshot) -> None:
        key = (snapshot.operation_id, snapshot.generation)
        self._terminal_summaries[key] = snapshot
        while len(self._terminal_summaries) > self._max_terminal:
            self._terminal_summaries.popitem(last=False)

    def _make_record_room_locked(self) -> None:
        self._prune_records_locked()
        if len(self._requests) >= self._max_records:
            raise CoordinatorError("request_record_limit")

    def _prune_records_locked(self) -> None:
        completed = [key for key, value in self._requests.items() if value.result is not None]
        while len(completed) > self._max_terminal or len(self._requests) >= self._max_records:
            if not completed:
                break
            key = completed.pop(0)
            self._requests.pop(key, None)

    def _supports(self, handle: OperationHandle, action: CancellationAction) -> bool:
        return {
            CancellationAction.CANCEL: handle.capabilities.can_cancel,
            CancellationAction.PAUSE: handle.capabilities.can_pause,
            CancellationAction.RESUME: handle.capabilities.can_resume,
            CancellationAction.STOP_SPEAKING: handle.capabilities.can_stop_speech,
        }[action]

    @staticmethod
    def _prepare_context(context: CancellationContext, action: CancellationAction) -> None:
        if action in {CancellationAction.CANCEL, CancellationAction.STOP_SPEAKING}:
            context.request_cancel()
        elif action is CancellationAction.PAUSE:
            context.request_pause()

    @staticmethod
    def _ack_context(handle: OperationHandle, action: CancellationAction) -> None:
        try:
            if action in {CancellationAction.CANCEL, CancellationAction.STOP_SPEAKING}:
                handle.context.acknowledge_cancelled()
            elif action is CancellationAction.PAUSE:
                handle.context.acknowledge_paused()
            elif action is CancellationAction.RESUME:
                handle.context.acknowledge_resumed()
        except CancellationContextError:
            handle.add_diagnostic(CancellationDiagnosticCode.STALE_RESULT_IGNORED)

    @staticmethod
    def _wait_context(context: CancellationContext, action: CancellationAction, timeout: float) -> bool:
        if action in {CancellationAction.CANCEL, CancellationAction.STOP_SPEAKING}:
            return context.wait_terminal(timeout)
        if action is CancellationAction.PAUSE:
            return context.wait_paused(timeout)
        with context._condition:
            return context._condition.wait_for(
                lambda: not context._resume_requested or context._cancel_requested,
                timeout,
            ) and not context._cancel_requested

    def _effective_wait(self, request: CancellationRequest) -> float:
        configured = self._speech_wait if request.action is CancellationAction.STOP_SPEAKING else self._adapter_wait
        if request.deadline_ms is None:
            return configured
        return min(configured, request.deadline_ms / 1000.0)

    def _request_wait(self, request: CancellationRequest) -> float:
        return self._effective_wait(request) + self._adapter_wait

    def _now(self) -> datetime:
        value = self._utc()
        if not isinstance(value, datetime):
            raise CoordinatorError("utc_clock_invalid")
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    @staticmethod
    def _safe_cleanup(adapter: object | None) -> None:
        cleanup = getattr(adapter, "cleanup", None)
        if callable(cleanup):
            try:
                cleanup()
            except Exception:
                pass


_TERMINAL_TARGET_STATES = frozenset(
    {
        CancellationTargetState.CANCELLED,
        CancellationTargetState.COMPLETED,
        CancellationTargetState.FAILED,
    }
)


def _unsupported_outcome(handle: OperationHandle) -> _TargetOutcome:
    return _TargetOutcome(
        handle, AdapterControlResult.UNSUPPORTED, False, False, False,
        CancellationTargetState.UNSUPPORTED,
        (CancellationDiagnosticCode.ADAPTER_UNAVAILABLE,),
    )


def _capability_for(action: CancellationAction) -> CancellationCapability:
    return {
        CancellationAction.CANCEL: CancellationCapability.CANCEL,
        CancellationAction.PAUSE: CancellationCapability.PAUSE,
        CancellationAction.RESUME: CancellationCapability.RESUME,
        CancellationAction.STOP_SPEAKING: CancellationCapability.STOP_SPEECH,
    }[action]


def _public_reference(request_id: str) -> str:
    # The public reference is stable for idempotent replay but does not expose
    # or reversibly encode the internal cancellation request identifier.
    digest = blake2s(request_id.encode("ascii"), digest_size=12).hexdigest()
    return f"cancel_{digest}"


def _bounded_timeout(timeout: float | None) -> float | None:
    if timeout is None:
        return None
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
        raise CancellationContextError("timeout_invalid")
    timeout = float(timeout)
    if not math.isfinite(timeout) or timeout < 0 or timeout > MAX_ADAPTER_WAIT_SECONDS:
        raise CancellationContextError("timeout_invalid")
    return timeout


def _configured_timeout(value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CoordinatorError("adapter_wait_invalid")
    value = float(value)
    if not math.isfinite(value) or value < 0 or value > MAX_ADAPTER_WAIT_SECONDS:
        raise CoordinatorError("adapter_wait_invalid")
    return value


def _validate_background_name(value: str | None) -> None:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > MAX_BACKGROUND_NAME_LENGTH
        or not value.isascii()
        or not value[0].isalnum()
        or not all(character.isalnum() or character in "_:-" for character in value)
    ):
        raise RegistryError("background_name_invalid")


def _validate_surface(value: str) -> None:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > 64
        or not value.isascii()
        or not value[0].isalnum()
        or not all(character.isalnum() or character in "_:-" for character in value)
    ):
        raise RegistryError("surface_invalid")


def _selector_scope_compatible(
    selector: CancellationTargetSelector, scope: CancellationScope
) -> bool:
    if selector is CancellationTargetSelector.CURRENT_SPEECH:
        return scope is CancellationScope.SPEECH
    if selector is CancellationTargetSelector.TASK_ID:
        return scope is CancellationScope.TASK
    if selector is CancellationTargetSelector.WORKFLOW_ID:
        return scope is CancellationScope.WORKFLOW
    if selector is CancellationTargetSelector.SESSION_ID:
        return scope in {CancellationScope.TASK, CancellationScope.WORKFLOW}
    if selector is CancellationTargetSelector.BACKGROUND_NAME:
        return scope is CancellationScope.BACKGROUND_OPERATION
    if selector is CancellationTargetSelector.ALL_LOCALAGENT:
        return scope in {
            CancellationScope.ALL_LOCALAGENT_WORK,
            CancellationScope.SHUTDOWN,
        }
    if selector is CancellationTargetSelector.CURRENT_FOREGROUND:
        return scope in {
            CancellationScope.FOREGROUND_ACTION,
            CancellationScope.TASK,
            CancellationScope.WORKFLOW,
        }
    if selector is CancellationTargetSelector.OPERATION_ID:
        return scope not in {
            CancellationScope.SPEECH,
            CancellationScope.ALL_LOCALAGENT_WORK,
            CancellationScope.SHUTDOWN,
        }
    return False


__all__ = [
    "AdapterResponse",
    "CancellationContext",
    "CancellationContextError",
    "CancellationContextSnapshot",
    "CheckpointDecision",
    "CoordinatorError",
    "CoordinatorLifecycle",
    "DEFAULT_SURFACE",
    "ForegroundReference",
    "InterruptionCancellationCoordinator",
    "MAX_ACTIVE_HANDLES",
    "MAX_BACKGROUND_NAMES",
    "MAX_FOREGROUND_SURFACES",
    "MAX_PER_REQUEST_HANDLES",
    "MAX_REQUEST_RECORDS",
    "MAX_TERMINAL_RESULTS",
    "OperationClassification",
    "OperationControlAdapter",
    "OperationHandle",
    "OperationHandleSnapshot",
    "RegistryError",
]
