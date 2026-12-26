# SPDX-License-Identifier: MPL-2.0
"""Bounded, privacy-safe reporting for authoritative cancellation results.

The bridge observes immutable Coordinator results after control truth exists. It
does not resolve targets, invoke adapters, mutate results, or subscribe to the
Event Bus. All external publication, logging, and delivery calls occur without
the reporting lock held.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from enum import Enum
from threading import Condition, RLock
from time import monotonic
from typing import Any, Callable
from uuid import uuid4

from schemas.cancellation_contract import (
    CancellationAction,
    CancellationDiagnosticCode,
    CancellationResult,
    CancellationScope,
    CancellationState,
    MAX_DIAGNOSTIC_CODES,
    MAX_PUBLIC_REFERENCE_LENGTH,
    MAX_RESOLVED_OPERATION_IDS,
)
from schemas.runtime_event_schema import (
    CANCELLATION_EVENT_SCHEMA_VERSION,
    RuntimeEvent,
    RuntimeEventType,
    validate_cancellation_event_payload,
)
from schemas.runtime_feedback_schema import CancellationFeedback


MAX_STATUS_RECORDS = 256
MAX_RECENT_QUERY_LIMIT = 100
MAX_REPORTING_CODES = 16


class CancellationReportingError(RuntimeError):
    """A safe error carrying a fixed code and no rejected value."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(f"Cancellation reporting error; code={code}")


class CancellationReportingSource(str, Enum):
    COORDINATOR = "coordinator"
    TASK_BRIDGE = "task_bridge"
    WORKFLOW_BRIDGE = "workflow_bridge"
    IMMEDIATE_RUNTIME = "immediate_runtime"
    RESOURCE_ADAPTER = "resource_adapter"
    SHUTDOWN = "shutdown"
    API = "api"


class CancellationReportingCode(str, Enum):
    PUBLICATION_SUCCEEDED = "publication_succeeded"
    PUBLICATION_FAILED = "publication_failed"
    EVENT_BUS_UNAVAILABLE = "event_bus_unavailable"
    AUDIT_SUCCEEDED = "audit_succeeded"
    AUDIT_FAILED = "audit_failed"
    AUDIT_UNAVAILABLE = "audit_unavailable"
    MANAGER_DELIVERY_SUCCEEDED = "manager_delivery_succeeded"
    MANAGER_DELIVERY_FAILED = "manager_delivery_failed"
    MANAGER_DELIVERY_NOT_CONFIGURED = "manager_delivery_not_configured"
    UI_DELIVERY_SUCCEEDED = "ui_delivery_succeeded"
    UI_DELIVERY_FAILED = "ui_delivery_failed"
    UI_DELIVERY_NOT_CONFIGURED = "ui_delivery_not_configured"
    FEEDBACK_FALLBACK_USED = "feedback_fallback_used"
    LATE_ACKNOWLEDGEMENT_RECORDED = "late_acknowledgement_recorded"


_TERMINAL_STATES = frozenset(
    {
        CancellationState.PAUSED,
        CancellationState.CANCELLED,
        CancellationState.COMPLETED_BEFORE_CANCEL,
        CancellationState.UNSUPPORTED,
        CancellationState.REJECTED,
        CancellationState.TIMED_OUT,
        CancellationState.FAILED,
    }
)
_STATE_STAGE = {
    CancellationState.REQUESTED: 0,
    CancellationState.RESOLVING_TARGET: 1,
    CancellationState.ACCEPTED: 2,
    CancellationState.CANCELLING: 3,
    CancellationState.PAUSING: 3,
    CancellationState.RESUMING: 3,
    CancellationState.PAUSED: 4,
    CancellationState.CANCELLED: 4,
    CancellationState.COMPLETED_BEFORE_CANCEL: 4,
    CancellationState.UNSUPPORTED: 4,
    CancellationState.REJECTED: 4,
    CancellationState.TIMED_OUT: 4,
    CancellationState.FAILED: 4,
}


@dataclass(frozen=True, slots=True)
class CancellationStatusRecord:
    public_reference: str
    action: str
    scope: str
    state: str
    target_count: int
    signal_delivered: bool
    acknowledged: bool
    effect_observed: bool
    reason_code: str
    diagnostic_codes: tuple[str, ...]
    requested_at: str
    updated_at: str
    terminal: bool
    category: str
    message: str
    reporting_codes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "public_reference": self.public_reference,
            "action": self.action,
            "scope": self.scope,
            "state": self.state,
            "target_count": self.target_count,
            "signal_delivered": self.signal_delivered,
            "acknowledged": self.acknowledged,
            "effect_observed": self.effect_observed,
            "reason_code": self.reason_code,
            "diagnostic_codes": list(self.diagnostic_codes),
            "requested_at": self.requested_at,
            "updated_at": self.updated_at,
            "terminal": self.terminal,
            "category": self.category,
            "message": self.message,
            "reporting_codes": list(self.reporting_codes),
        }


@dataclass(frozen=True, slots=True)
class CancellationStatusLookup:
    found: bool
    public_reference: str
    status: CancellationStatusRecord | None = None
    reason_code: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "found": self.found,
            "public_reference": self.public_reference,
            "status": None if self.status is None else self.status.to_dict(),
            "reason_code": self.reason_code,
        }


@dataclass(frozen=True, slots=True)
class CancellationUiProjection:
    public_reference: str
    category: str
    state: str
    message: str
    terminal: bool
    updated_at: str

    def to_dict(self) -> dict[str, object]:
        return {
            "public_reference": self.public_reference,
            "category": self.category,
            "state": self.state,
            "message": self.message,
            "terminal": self.terminal,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True, slots=True)
class CancellationAuditRecord:
    public_reference: str
    action: str
    scope: str
    transition: str
    target_count: int
    source_class: str
    signal_delivered: bool
    acknowledged: bool
    effect_observed: bool
    reason_code: str
    diagnostic_codes: tuple[str, ...]
    timestamp: str
    reporting_code: str

    def to_dict(self) -> dict[str, object]:
        return {
            "public_reference": self.public_reference,
            "action": self.action,
            "scope": self.scope,
            "transition": self.transition,
            "target_count": self.target_count,
            "source_class": self.source_class,
            "signal_delivered": self.signal_delivered,
            "acknowledged": self.acknowledged,
            "effect_observed": self.effect_observed,
            "reason_code": self.reason_code,
            "diagnostic_codes": list(self.diagnostic_codes),
            "timestamp": self.timestamp,
            "reporting_code": self.reporting_code,
        }


@dataclass(frozen=True, slots=True)
class CancellationReportingOutcome:
    status: CancellationStatusRecord
    feedback: CancellationFeedback
    ui_projection: CancellationUiProjection
    events: tuple[RuntimeEvent, ...]
    audit_records: tuple[CancellationAuditRecord, ...]
    reporting_codes: tuple[str, ...]
    delivery_attempts: int


@dataclass(slots=True)
class _RecordState:
    status: CancellationStatusRecord
    emitted: set[str]
    next_sequence: int


class CancellationReportingPolicy:
    """Local reporting boundary; it grants no cancellation permission."""

    @staticmethod
    def validate(
        result: CancellationResult,
        source_class: CancellationReportingSource | str,
    ) -> CancellationReportingSource:
        if not isinstance(result, CancellationResult):
            raise CancellationReportingError("result_type_invalid")
        try:
            source = CancellationReportingSource(source_class)
        except (TypeError, ValueError):
            raise CancellationReportingError("source_class_invalid") from None
        reference = result.public_reference
        if (
            not isinstance(reference, str)
            or not reference
            or len(reference) > MAX_PUBLIC_REFERENCE_LENGTH
            or not reference.isascii()
            or not reference[0].isalnum()
            or not all(character.isalnum() or character in "_:-" for character in reference)
        ):
            raise CancellationReportingError("public_reference_invalid")
        if len(result.resolved_operation_ids) > MAX_RESOLVED_OPERATION_IDS:
            raise CancellationReportingError("target_count_invalid")
        # Broad confirmation and LocalAgent ownership are Coordinator/request
        # authority. Reporting only preserves the resulting state and reason.
        return source


class CancellationReportingBridge:
    """Publish and retain sanitized facts after Coordinator truth is available."""

    def __init__(
        self,
        *,
        event_bus: object | None = None,
        runtime_logger: object | None = None,
        feedback_adapter: object | None = None,
        manager_sink: Callable[[dict[str, object]], Any] | None = None,
        ui_sink: Callable[[dict[str, object]], Any] | None = None,
        retention_limit: int = MAX_STATUS_RECORDS,
        recent_query_limit: int = MAX_RECENT_QUERY_LIMIT,
    ) -> None:
        for name, value in (
            ("retention_limit", retention_limit),
            ("recent_query_limit", recent_query_limit),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(f"{name} must be positive")
        self.event_bus = event_bus
        self.runtime_logger = runtime_logger
        self.feedback_adapter = feedback_adapter
        self.manager_sink = manager_sink
        self.ui_sink = ui_sink
        self._retention_limit = retention_limit
        self._recent_limit = recent_query_limit
        self._lock = RLock()
        self._condition = Condition(self._lock)
        self._accepting_new = True
        self._closed = False
        self._active_reports = 0
        self._records: OrderedDict[str, _RecordState] = OrderedDict()

    def report_result(
        self,
        result: CancellationResult,
        *,
        source_class: CancellationReportingSource | str = CancellationReportingSource.COORDINATOR,
    ) -> CancellationReportingOutcome:
        source = CancellationReportingPolicy.validate(result, source_class)
        with self._condition:
            if self._closed:
                raise CancellationReportingError("reporting_closed")
            if (
                not self._accepting_new
                and source is not CancellationReportingSource.SHUTDOWN
                and result.public_reference not in self._records
            ):
                raise CancellationReportingError("reporting_admission_closed")
            self._active_reports += 1
        try:
            return self._report_result_admitted(result, source_class=source)
        finally:
            with self._condition:
                self._active_reports -= 1
                self._condition.notify_all()

    def _report_result_admitted(
        self,
        result: CancellationResult,
        *,
        source_class: CancellationReportingSource | str,
    ) -> CancellationReportingOutcome:
        """Report one immutable result without changing it on any failure."""

        source = CancellationReportingPolicy.validate(result, source_class)
        feedback, feedback_code = self._feedback(result)
        status = self._status(result, feedback)
        transition_specs = self._transition_specs(result)
        with self._lock:
            previous = self._records.get(result.public_reference)
            self._validate_progress(previous, status)
            if previous is None:
                self._make_room_locked()
                record = _RecordState(status=status, emitted=set(), next_sequence=1)
                self._records[result.public_reference] = record
            else:
                record = previous
                record.status = status
                self._records.move_to_end(result.public_reference)
            events: list[RuntimeEvent] = []
            for event_type, event_state, timestamp in transition_specs:
                if event_type.value in record.emitted:
                    continue
                event = self._event(
                    result,
                    event_type,
                    event_state,
                    timestamp,
                    source,
                    record.next_sequence,
                )
                record.next_sequence += 1
                record.emitted.add(event_type.value)
                events.append(event)

        codes: list[CancellationReportingCode] = []
        if feedback_code is not None:
            codes.append(feedback_code)
        audits: list[CancellationAuditRecord] = []
        for event in events:
            publication_code = self._publish(event)
            codes.append(publication_code)
            audit = self._audit_record(result, event, source, publication_code)
            audit_code = self._write_audit(audit)
            codes.append(audit_code)
            audits.append(audit)

        manager_code, manager_attempts = self._deliver(
            self.manager_sink,
            feedback.to_dict(),
            configured=CancellationReportingCode.MANAGER_DELIVERY_SUCCEEDED,
            failed=CancellationReportingCode.MANAGER_DELIVERY_FAILED,
            absent=CancellationReportingCode.MANAGER_DELIVERY_NOT_CONFIGURED,
        )
        codes.append(manager_code)
        projection = CancellationUiProjection(
            public_reference=status.public_reference,
            category=status.category,
            state=status.state,
            message=status.message,
            terminal=status.terminal,
            updated_at=status.updated_at,
        )
        ui_code, ui_attempts = self._deliver(
            self.ui_sink,
            projection.to_dict(),
            configured=CancellationReportingCode.UI_DELIVERY_SUCCEEDED,
            failed=CancellationReportingCode.UI_DELIVERY_FAILED,
            absent=CancellationReportingCode.UI_DELIVERY_NOT_CONFIGURED,
        )
        codes.append(ui_code)
        normalized_codes = tuple(dict.fromkeys(item.value for item in codes))[:MAX_REPORTING_CODES]
        final_status = replace(status, reporting_codes=normalized_codes)
        with self._lock:
            current = self._records.get(result.public_reference)
            if current is not None:
                current.status = final_status
        return CancellationReportingOutcome(
            status=final_status,
            feedback=feedback,
            ui_projection=projection,
            events=tuple(events),
            audit_records=tuple(audits),
            reporting_codes=normalized_codes,
            delivery_attempts=manager_attempts + ui_attempts,
        )

    def close_admission(self) -> bool:
        """Stop new ordinary status registrations; shutdown reporting remains allowed."""
        with self._condition:
            changed = self._accepting_new
            self._accepting_new = False
            return changed

    def flush(self, timeout_seconds: float = 2.0) -> bool:
        """Wait boundedly for already-admitted synchronous reporting calls."""
        if isinstance(timeout_seconds, bool) or not isinstance(
            timeout_seconds, (int, float)
        ) or timeout_seconds < 0:
            raise ValueError("timeout_seconds_invalid")
        deadline = monotonic() + min(float(timeout_seconds), 30.0)
        with self._condition:
            while self._active_reports:
                remaining = deadline - monotonic()
                if remaining <= 0:
                    return False
                self._condition.wait(remaining)
            return True

    def close_reporting(self, timeout_seconds: float = 2.0) -> bool:
        """Boundedly drain and prevent every later publication attempt."""
        self.close_admission()
        if not self.flush(timeout_seconds):
            return False
        with self._condition:
            self._closed = True
            return True

    @property
    def is_closed(self) -> bool:
        with self._condition:
            return self._closed

    def report_late_acknowledgement(
        self,
        result: CancellationResult,
        *,
        effect_observed: bool,
        observed_at: datetime,
        source_class: CancellationReportingSource | str = CancellationReportingSource.COORDINATOR,
    ) -> bool:
        with self._condition:
            if self._closed:
                return False
            self._active_reports += 1
        try:
            return self._report_late_acknowledgement_admitted(
                result,
                effect_observed=effect_observed,
                observed_at=observed_at,
                source_class=source_class,
            )
        finally:
            with self._condition:
                self._active_reports -= 1
                self._condition.notify_all()

    def _report_late_acknowledgement_admitted(
        self,
        result: CancellationResult,
        *,
        effect_observed: bool,
        observed_at: datetime,
        source_class: CancellationReportingSource | str,
    ) -> bool:
        """Publish one distinct late acknowledgement without rewriting timeout."""

        source = CancellationReportingPolicy.validate(result, source_class)
        if result.state is not CancellationState.TIMED_OUT:
            raise CancellationReportingError("late_ack_requires_timeout")
        if not isinstance(effect_observed, bool):
            raise CancellationReportingError("late_ack_effect_invalid")
        observed_at = _utc(observed_at)
        with self._lock:
            record = self._records.get(result.public_reference)
            if record is None:
                raise CancellationReportingError("unknown_public_reference")
            event_type = RuntimeEventType.CANCELLATION_LATE_ACKNOWLEDGEMENT
            if event_type.value in record.emitted:
                return False
            event = self._event(
                result,
                event_type,
                CancellationState.TIMED_OUT,
                observed_at,
                source,
                record.next_sequence,
                acknowledged=True,
                effect_observed=effect_observed,
            )
            record.next_sequence += 1
            record.emitted.add(event_type.value)
        publication_code = self._publish(event)
        audit = self._audit_record(result, event, source, publication_code)
        audit_code = self._write_audit(audit)
        additions = (
            CancellationReportingCode.LATE_ACKNOWLEDGEMENT_RECORDED.value,
            publication_code.value,
            audit_code.value,
        )
        with self._lock:
            current = self._records.get(result.public_reference)
            if current is not None:
                codes = tuple(dict.fromkeys(current.status.reporting_codes + additions))[:MAX_REPORTING_CODES]
                current.status = replace(current.status, reporting_codes=codes)
        return True

    def get_status(self, public_reference: str) -> CancellationStatusLookup:
        reference = _public_reference(public_reference)
        with self._lock:
            record = self._records.get(reference)
            if record is None:
                return CancellationStatusLookup(False, reference, reason_code="not_found")
            return CancellationStatusLookup(True, reference, status=record.status)

    def list_recent(self, limit: int = 10) -> tuple[CancellationStatusRecord, ...]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= self._recent_limit:
            raise ValueError("limit is outside the bounded recent-query range")
        with self._lock:
            values = tuple(item.status for item in reversed(self._records.values()))
            return values[:limit]

    def snapshot(self) -> dict[str, int]:
        with self._lock:
            return {
                "record_count": len(self._records),
                "terminal_record_count": sum(item.status.terminal for item in self._records.values()),
                "active_record_count": sum(not item.status.terminal for item in self._records.values()),
            }

    def _feedback(
        self, result: CancellationResult
    ) -> tuple[CancellationFeedback, CancellationReportingCode | None]:
        adapter = self.feedback_adapter
        if adapter is not None:
            formatter = getattr(adapter, "cancellation_feedback", None)
            if callable(formatter):
                try:
                    value = formatter(result)
                    if isinstance(value, CancellationFeedback):
                        return value, None
                except Exception:
                    pass
        # Import the existing feedback path lazily; passive reporting import
        # never imports ManagerAgent or any UI module.
        from core.manager_runtime_feedback import ManagerRuntimeFeedbackAdapter

        return (
            ManagerRuntimeFeedbackAdapter().cancellation_feedback(result),
            CancellationReportingCode.FEEDBACK_FALLBACK_USED if adapter is not None else None,
        )

    @staticmethod
    def _status(
        result: CancellationResult, feedback: CancellationFeedback
    ) -> CancellationStatusRecord:
        updated = result.finished_at or result.acknowledged_at or result.accepted_at or result.requested_at
        return CancellationStatusRecord(
            public_reference=result.public_reference,
            action=result.action.value,
            scope=result.scope.value,
            state=result.state.value,
            target_count=len(result.resolved_operation_ids),
            signal_delivered=result.signal_delivered,
            acknowledged=result.target_acknowledged,
            effect_observed=result.effect_observed,
            reason_code=result.reason_code.value,
            diagnostic_codes=tuple(item.value for item in result.diagnostic_codes)[:MAX_DIAGNOSTIC_CODES],
            requested_at=result.requested_at.isoformat(),
            updated_at=updated.isoformat(),
            terminal=result.state in _TERMINAL_STATES,
            category=feedback.category.value,
            message=feedback.message,
        )

    @staticmethod
    def _transition_specs(
        result: CancellationResult,
    ) -> tuple[tuple[RuntimeEventType, CancellationState, datetime], ...]:
        specs: list[tuple[RuntimeEventType, CancellationState, datetime]] = [
            (RuntimeEventType.CANCELLATION_REQUESTED, CancellationState.REQUESTED, result.requested_at)
        ]
        progress_state = {
            CancellationAction.CANCEL: CancellationState.CANCELLING,
            CancellationAction.STOP_SPEAKING: CancellationState.CANCELLING,
            CancellationAction.PAUSE: CancellationState.PAUSING,
            CancellationAction.RESUME: CancellationState.RESUMING,
        }[result.action]
        if result.accepted_at is not None:
            specs.append((RuntimeEventType.CANCELLATION_ACCEPTED, CancellationState.ACCEPTED, result.accepted_at))
        if result.signal_delivered:
            specs.append((RuntimeEventType.CANCELLATION_SIGNAL_DELIVERED, progress_state, result.accepted_at or result.requested_at))
        if result.target_acknowledged:
            specs.append((RuntimeEventType.CANCELLATION_ACKNOWLEDGED, progress_state, result.acknowledged_at or result.requested_at))
        if result.effect_observed:
            specs.append((RuntimeEventType.CANCELLATION_EFFECT_OBSERVED, result.state, result.finished_at or result.acknowledged_at or result.requested_at))
        terminal_type = {
            CancellationState.PAUSED: RuntimeEventType.CANCELLATION_COMPLETED,
            CancellationState.CANCELLED: RuntimeEventType.CANCELLATION_COMPLETED,
            CancellationState.COMPLETED_BEFORE_CANCEL: RuntimeEventType.CANCELLATION_COMPLETED,
            CancellationState.UNSUPPORTED: RuntimeEventType.CANCELLATION_UNSUPPORTED,
            CancellationState.REJECTED: RuntimeEventType.CANCELLATION_REJECTED,
            CancellationState.TIMED_OUT: RuntimeEventType.CANCELLATION_TIMED_OUT,
            CancellationState.FAILED: RuntimeEventType.CANCELLATION_FAILED,
        }.get(result.state)
        if terminal_type is not None:
            specs.append((terminal_type, result.state, result.finished_at or result.requested_at))
        return tuple(specs)

    @staticmethod
    def _event(
        result: CancellationResult,
        event_type: RuntimeEventType,
        state: CancellationState,
        timestamp: datetime,
        source: CancellationReportingSource,
        sequence: int,
        *,
        acknowledged: bool | None = None,
        effect_observed: bool | None = None,
    ) -> RuntimeEvent:
        event_id = f"cancel_event_{uuid4().hex}"
        timestamp = _utc(timestamp)
        signal_fact = result.signal_delivered
        acknowledgement_fact = result.target_acknowledged
        effect_fact = result.effect_observed
        if event_type in {
            RuntimeEventType.CANCELLATION_REQUESTED,
            RuntimeEventType.CANCELLATION_ACCEPTED,
        }:
            signal_fact = acknowledgement_fact = effect_fact = False
        elif event_type is RuntimeEventType.CANCELLATION_SIGNAL_DELIVERED:
            signal_fact, acknowledgement_fact, effect_fact = True, False, False
        elif event_type is RuntimeEventType.CANCELLATION_ACKNOWLEDGED:
            signal_fact, acknowledgement_fact, effect_fact = True, True, False
        elif event_type is RuntimeEventType.CANCELLATION_EFFECT_OBSERVED:
            signal_fact, acknowledgement_fact, effect_fact = True, True, True
        if acknowledged is not None:
            acknowledgement_fact = acknowledged
        if effect_observed is not None:
            effect_fact = effect_observed
        payload = {
            "schema_version": CANCELLATION_EVENT_SCHEMA_VERSION,
            "event_id": event_id,
            "public_reference": result.public_reference,
            "action": result.action.value,
            "scope": result.scope.value,
            "state": state.value,
            "target_count": len(result.resolved_operation_ids),
            "signal_delivered": signal_fact,
            "acknowledged": acknowledgement_fact,
            "effect_observed": effect_fact,
            "reason_code": result.reason_code.value,
            "diagnostic_codes": [item.value for item in result.diagnostic_codes],
            "source_class": source.value,
            "timestamp": timestamp.isoformat(),
            "transition_sequence": sequence,
            "target_category": _target_category(result.scope),
        }
        validate_cancellation_event_payload(event_type, payload)
        return RuntimeEvent(
            event_id=event_id,
            event_type=event_type,
            timestamp=timestamp,
            source="cancellation_reporting",
            payload=payload,
        )

    def _publish(self, event: RuntimeEvent) -> CancellationReportingCode:
        publisher = getattr(self.event_bus, "publish", None)
        if not callable(publisher):
            return CancellationReportingCode.EVENT_BUS_UNAVAILABLE
        try:
            return (
                CancellationReportingCode.PUBLICATION_SUCCEEDED
                if publisher(event) is True
                else CancellationReportingCode.PUBLICATION_FAILED
            )
        except Exception:
            return CancellationReportingCode.PUBLICATION_FAILED

    @staticmethod
    def _audit_record(
        result: CancellationResult,
        event: RuntimeEvent,
        source: CancellationReportingSource,
        publication_code: CancellationReportingCode,
    ) -> CancellationAuditRecord:
        return CancellationAuditRecord(
            public_reference=result.public_reference,
            action=result.action.value,
            scope=result.scope.value,
            transition=event.event_type,
            target_count=len(result.resolved_operation_ids),
            source_class=source.value,
            signal_delivered=bool(event.payload["signal_delivered"]),
            acknowledged=bool(event.payload["acknowledged"]),
            effect_observed=bool(event.payload["effect_observed"]),
            reason_code=result.reason_code.value,
            diagnostic_codes=tuple(item.value for item in result.diagnostic_codes),
            timestamp=event.timestamp.isoformat(),
            reporting_code=publication_code.value,
        )

    def _write_audit(self, record: CancellationAuditRecord) -> CancellationReportingCode:
        writer = getattr(self.runtime_logger, "log_event", None)
        if not callable(writer):
            return CancellationReportingCode.AUDIT_UNAVAILABLE
        try:
            writer(
                "cancellation_transition",
                component="cancellation_reporting",
                summary="Cancellation status updated.",
                metadata=record.to_dict(),
            )
            return CancellationReportingCode.AUDIT_SUCCEEDED
        except Exception:
            return CancellationReportingCode.AUDIT_FAILED

    @staticmethod
    def _deliver(
        sink: Callable[[dict[str, object]], Any] | None,
        payload: dict[str, object],
        *,
        configured: CancellationReportingCode,
        failed: CancellationReportingCode,
        absent: CancellationReportingCode,
    ) -> tuple[CancellationReportingCode, int]:
        if sink is None:
            return absent, 0
        try:
            sink(payload)
            return configured, 1
        except Exception:
            # Exactly one attempt: no recursive voice/UI delivery or retry loop.
            return failed, 1

    def _make_room_locked(self) -> None:
        while len(self._records) >= self._retention_limit:
            removable = next(
                (reference for reference, item in self._records.items() if item.status.terminal),
                None,
            )
            if removable is None:
                raise CancellationReportingError("active_retention_limit")
            self._records.pop(removable)

    @staticmethod
    def _validate_progress(
        previous: _RecordState | None,
        current: CancellationStatusRecord,
    ) -> None:
        if previous is None:
            return
        old = previous.status
        if old.action != current.action or old.scope != current.scope or old.target_count != current.target_count:
            raise CancellationReportingError("record_identity_mismatch")
        if old.terminal and old.state != current.state:
            raise CancellationReportingError("terminal_transition_rejected")
        if _STATE_STAGE[CancellationState(current.state)] < _STATE_STAGE[CancellationState(old.state)]:
            raise CancellationReportingError("state_regression_rejected")
        if old.signal_delivered and not current.signal_delivered:
            raise CancellationReportingError("signal_fact_regression")
        if old.acknowledged and not current.acknowledged:
            raise CancellationReportingError("acknowledgement_fact_regression")
        if old.effect_observed and not current.effect_observed:
            raise CancellationReportingError("effect_fact_regression")


def _public_reference(value: object) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > MAX_PUBLIC_REFERENCE_LENGTH
        or not value.isascii()
        or not value[0].isalnum()
        or not all(character.isalnum() or character in "_:-" for character in value)
    ):
        raise ValueError("public_reference must be an exact bounded token")
    return value


def _utc(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() != timezone.utc.utcoffset(value):
        raise CancellationReportingError("timestamp_invalid")
    return value.astimezone(timezone.utc)


def _target_category(scope: CancellationScope) -> str:
    return {
        CancellationScope.SPEECH: "speech",
        CancellationScope.FOREGROUND_ACTION: "foreground",
        CancellationScope.TASK: "task",
        CancellationScope.WORKFLOW: "workflow",
        CancellationScope.BACKGROUND_OPERATION: "background",
        CancellationScope.ALL_LOCALAGENT_WORK: "all_localagent",
        CancellationScope.SHUTDOWN: "shutdown",
    }[scope]


__all__ = [
    "CancellationAuditRecord",
    "CancellationReportingBridge",
    "CancellationReportingCode",
    "CancellationReportingError",
    "CancellationReportingOutcome",
    "CancellationReportingPolicy",
    "CancellationReportingSource",
    "CancellationStatusLookup",
    "CancellationStatusRecord",
    "CancellationUiProjection",
    "MAX_RECENT_QUERY_LIMIT",
    "MAX_STATUS_RECORDS",
]
