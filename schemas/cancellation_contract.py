# SPDX-License-Identifier: MPL-2.0
"""Canonical, passive contracts for operation correlation and cancellation.

The values in this module grant no execution authority.  They contain no live
handles, callbacks, resource descriptors, registries, event publication, or
automatic identity generation.  Importing the module performs no I/O.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
import json
import re
from typing import Any, Mapping, TypeVar


CANCELLATION_SCHEMA_VERSION = "1.0"
MAX_IDENTIFIER_LENGTH = 128
MAX_PUBLIC_REFERENCE_LENGTH = 48
MAX_RESOLVED_OPERATION_IDS = 64
MAX_DIAGNOSTIC_CODES = 16
MAX_DEADLINE_MS = 300_000
MAX_RETRY_AFTER_MS = 300_000

_OPAQUE_IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_:-]*$")
_ERROR_CODE_RE = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$")


class CancellationContractError(ValueError):
    """A typed validation failure that never includes a rejected raw value."""

    def __init__(self, code: str, field: str | None = None) -> None:
        self.code = code if _ERROR_CODE_RE.fullmatch(code) else "contract_error"
        self.error_code = self.code
        self.field = field if field and _ERROR_CODE_RE.fullmatch(field) else None
        parts = [
            "Cancellation contract validation failed.",
            f"code={self.code}",
        ]
        if self.field is not None:
            parts.append(f"field={self.field}")
        super().__init__("; ".join(parts))


# Descriptive aliases retain one exception authority while accommodating callers
# that prefer a validation-specific name.
CancellationContractValidationError = CancellationContractError
CancellationValidationError = CancellationContractError


class SessionKind(str, Enum):
    CONVERSATION = "conversation"
    TEACHING = "teaching"
    GUIDANCE = "guidance"
    PRACTICE = "practice"
    OTHER = "other"


class CancellationAction(str, Enum):
    STOP_SPEAKING = "STOP_SPEAKING"
    PAUSE = "PAUSE"
    RESUME = "RESUME"
    CANCEL = "CANCEL"


class CancellationScope(str, Enum):
    SPEECH = "SPEECH"
    FOREGROUND_ACTION = "FOREGROUND_ACTION"
    TASK = "TASK"
    WORKFLOW = "WORKFLOW"
    BACKGROUND_OPERATION = "BACKGROUND_OPERATION"
    ALL_LOCALAGENT_WORK = "ALL_LOCALAGENT_WORK"
    SHUTDOWN = "SHUTDOWN"


class CancellationTargetSelector(str, Enum):
    CURRENT_SPEECH = "CURRENT_SPEECH"
    CURRENT_FOREGROUND = "CURRENT_FOREGROUND"
    OPERATION_ID = "OPERATION_ID"
    TASK_ID = "TASK_ID"
    WORKFLOW_ID = "WORKFLOW_ID"
    SESSION_ID = "SESSION_ID"
    BACKGROUND_NAME = "BACKGROUND_NAME"
    ALL_LOCALAGENT = "ALL_LOCALAGENT"


class CancellationSource(str, Enum):
    TEXT = "TEXT"
    VOICE_FINAL = "VOICE_FINAL"
    VOICE_INTERIM = "VOICE_INTERIM"
    UI = "UI"
    API = "API"
    SHUTDOWN = "SHUTDOWN"


class CancellationState(str, Enum):
    REQUESTED = "REQUESTED"
    RESOLVING_TARGET = "RESOLVING_TARGET"
    ACCEPTED = "ACCEPTED"
    CANCELLING = "CANCELLING"
    PAUSING = "PAUSING"
    PAUSED = "PAUSED"
    RESUMING = "RESUMING"
    CANCELLED = "CANCELLED"
    COMPLETED_BEFORE_CANCEL = "COMPLETED_BEFORE_CANCEL"
    UNSUPPORTED = "UNSUPPORTED"
    REJECTED = "REJECTED"
    TIMED_OUT = "TIMED_OUT"
    FAILED = "FAILED"


class AdapterControlResult(str, Enum):
    """Result authority returned by a future trusted live adapter."""

    ACCEPTED = "ACCEPTED"
    ALREADY_REQUESTED = "ALREADY_REQUESTED"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    COMPLETED = "COMPLETED"
    COMPLETED_BEFORE_REQUEST = "COMPLETED_BEFORE_REQUEST"
    UNSUPPORTED = "UNSUPPORTED"
    REJECTED = "REJECTED"
    FAILED = "FAILED"


class CancellationOwnerScope(str, Enum):
    LOCALAGENT_ONLY = "LOCALAGENT_ONLY"


class CancellationCapability(str, Enum):
    CANCEL = "CANCEL"
    PAUSE = "PAUSE"
    RESUME = "RESUME"
    STOP_SPEECH = "STOP_SPEECH"


class CancellationRequestReasonCode(str, Enum):
    USER_REQUESTED = "user_requested"
    USER_CONFIRMED = "user_confirmed"
    IMMEDIATE_SAFETY_REQUEST = "immediate_safety_request"
    API_REQUESTED = "api_requested"
    SYSTEM_POLICY = "system_policy"
    SHUTDOWN_REQUESTED = "shutdown_requested"


class CancellationResultReasonCode(str, Enum):
    REQUEST_RECORDED = "request_recorded"
    TARGET_RESOLVED = "target_resolved"
    SIGNAL_ACCEPTED = "signal_accepted"
    TARGET_ACKNOWLEDGED = "target_acknowledged"
    EFFECT_OBSERVED = "effect_observed"
    ALREADY_COMPLETED = "already_completed"
    CAPABILITY_UNSUPPORTED = "capability_unsupported"
    TARGET_NOT_FOUND = "target_not_found"
    TARGET_AMBIGUOUS = "target_ambiguous"
    STALE_GENERATION = "stale_generation"
    OWNERSHIP_UNVERIFIED = "ownership_unverified"
    TARGET_REJECTED = "target_rejected"
    DEADLINE_EXPIRED = "deadline_expired"
    ADAPTER_FAILED = "adapter_failed"
    CONTRACT_REJECTED = "contract_rejected"


class CancellationTargetState(str, Enum):
    UNKNOWN = "UNKNOWN"
    ACTIVE = "ACTIVE"
    CANCELLATION_REQUESTED = "CANCELLATION_REQUESTED"
    PAUSE_REQUESTED = "PAUSE_REQUESTED"
    PAUSED = "PAUSED"
    RESUME_REQUESTED = "RESUME_REQUESTED"
    RUNNING = "RUNNING"
    CANCELLED = "CANCELLED"
    COMPLETED = "COMPLETED"
    UNSUPPORTED = "UNSUPPORTED"
    REJECTED = "REJECTED"
    TIMED_OUT = "TIMED_OUT"
    FAILED = "FAILED"


class CancellationDiagnosticCode(str, Enum):
    TARGET_GENERATION_MATCHED = "target_generation_matched"
    DESCENDANTS_INCLUDED = "descendants_included"
    NO_ACTIVE_TARGET = "no_active_target"
    SIGNAL_NOT_DELIVERED = "signal_not_delivered"
    SIGNAL_DELIVERED = "signal_delivered"
    TARGET_ACKNOWLEDGED = "target_acknowledged"
    EFFECT_NOT_OBSERVED = "effect_not_observed"
    EFFECT_OBSERVED = "effect_observed"
    LATE_ACKNOWLEDGEMENT = "late_acknowledgement"
    STALE_RESULT_IGNORED = "stale_result_ignored"
    ADAPTER_UNAVAILABLE = "adapter_unavailable"
    DEADLINE_EXPIRED = "deadline_expired"
    ALREADY_COMPLETED = "already_completed"


@dataclass(frozen=True)
class OperationCorrelation:
    """Immutable additive correlation; ``operation_id`` is canonical here."""

    operation_id: str = ""
    root_operation_id: str = ""
    created_at: datetime | None = None
    request_id: str | None = None
    execution_id: str | None = None
    task_id: str | None = None
    workflow_id: str | None = None
    session_id: str | None = None
    session_kind: SessionKind | str | None = None
    plan_id: str | None = None
    step_id: str | None = None
    parent_operation_id: str | None = None
    generation: int = 0

    def __post_init__(self) -> None:
        operation_id = _identifier("operation_id", self.operation_id)
        root_operation_id = _identifier(
            "root_operation_id", self.root_operation_id
        )
        parent_operation_id = _optional_identifier(
            "parent_operation_id", self.parent_operation_id
        )
        for name in (
            "request_id",
            "execution_id",
            "task_id",
            "workflow_id",
            "session_id",
            "plan_id",
            "step_id",
        ):
            object.__setattr__(
                self,
                name,
                _optional_identifier(name, getattr(self, name)),
            )
        session_kind = _optional_enum(
            "session_kind", SessionKind, self.session_kind
        )
        generation = _non_negative_int("generation", self.generation)
        created_at = _utc_datetime("created_at", self.created_at)

        if (self.session_id is None) != (session_kind is None):
            _fail("session_pair_required", "session_id")
        if self.step_id is not None and self.plan_id is None:
            _fail("plan_required_for_step", "step_id")
        if parent_operation_id == operation_id:
            _fail("self_parent", "parent_operation_id")
        if parent_operation_id is None and root_operation_id != operation_id:
            _fail("root_identity_mismatch", "root_operation_id")
        if parent_operation_id is not None and root_operation_id == operation_id:
            _fail("child_root_identity_mismatch", "root_operation_id")

        object.__setattr__(self, "operation_id", operation_id)
        object.__setattr__(self, "root_operation_id", root_operation_id)
        object.__setattr__(self, "parent_operation_id", parent_operation_id)
        object.__setattr__(self, "session_kind", session_kind)
        object.__setattr__(self, "generation", generation)
        object.__setattr__(self, "created_at", created_at)

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "OperationCorrelation":
        data = _mapping(
            "correlation",
            value,
            {
                "operation_id",
                "root_operation_id",
                "created_at",
                "request_id",
                "execution_id",
                "task_id",
                "workflow_id",
                "session_id",
                "session_kind",
                "plan_id",
                "step_id",
                "parent_operation_id",
                "generation",
            },
        )
        if "created_at" in data:
            data["created_at"] = _datetime_from_json(
                "created_at", data["created_at"]
            )
        return cls(**data)

    def to_dict(self) -> dict[str, Any]:
        return {
            "operation_id": self.operation_id,
            "request_id": self.request_id,
            "execution_id": self.execution_id,
            "task_id": self.task_id,
            "workflow_id": self.workflow_id,
            "session_id": self.session_id,
            "session_kind": _enum_value(self.session_kind),
            "plan_id": self.plan_id,
            "step_id": self.step_id,
            "parent_operation_id": self.parent_operation_id,
            "root_operation_id": self.root_operation_id,
            "generation": self.generation,
            "created_at": _datetime_value(self.created_at),
        }

    def to_json(self) -> str:
        return _json(self.to_dict())

    def validate_for_request(self) -> "OperationCorrelation":
        """Require the request ID mandated at user/control request boundaries."""

        if self.request_id is None:
            _fail("request_id_required", "request_id")
        return self


@dataclass(frozen=True)
class CancellationCorrelationHint:
    """A bounded ID-only hint; it is not target-selection authority."""

    request_id: str | None = None
    operation_id: str | None = None
    execution_id: str | None = None
    task_id: str | None = None
    workflow_id: str | None = None
    session_id: str | None = None
    session_kind: SessionKind | str | None = None
    plan_id: str | None = None
    step_id: str | None = None

    def __post_init__(self) -> None:
        for name in (
            "request_id",
            "operation_id",
            "execution_id",
            "task_id",
            "workflow_id",
            "session_id",
            "plan_id",
            "step_id",
        ):
            object.__setattr__(
                self,
                name,
                _optional_identifier(name, getattr(self, name)),
            )
        session_kind = _optional_enum(
            "session_kind", SessionKind, self.session_kind
        )
        if (self.session_id is None) != (session_kind is None):
            _fail("session_pair_required", "session_id")
        if self.step_id is not None and self.plan_id is None:
            _fail("plan_required_for_step", "step_id")
        if not any(
            getattr(self, name) is not None
            for name in (
                "request_id",
                "operation_id",
                "execution_id",
                "task_id",
                "workflow_id",
                "session_id",
                "plan_id",
                "step_id",
            )
        ):
            _fail("empty_correlation_hint", "correlation_hint")
        object.__setattr__(self, "session_kind", session_kind)

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "CancellationCorrelationHint":
        data = _mapping(
            "correlation_hint",
            value,
            {
                "request_id",
                "operation_id",
                "execution_id",
                "task_id",
                "workflow_id",
                "session_id",
                "session_kind",
                "plan_id",
                "step_id",
            },
        )
        return cls(**data)

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "operation_id": self.operation_id,
            "execution_id": self.execution_id,
            "task_id": self.task_id,
            "workflow_id": self.workflow_id,
            "session_id": self.session_id,
            "session_kind": _enum_value(self.session_kind),
            "plan_id": self.plan_id,
            "step_id": self.step_id,
        }


@dataclass(frozen=True)
class CancellationTarget:
    selector: CancellationTargetSelector | str | None = None
    value: str | None = None
    expected_generation: int | None = None
    owner_scope: CancellationOwnerScope | str = (
        CancellationOwnerScope.LOCALAGENT_ONLY
    )
    include_descendants: bool = False
    session_kind: SessionKind | str | None = None

    def __post_init__(self) -> None:
        selector = _enum("selector", CancellationTargetSelector, self.selector)
        owner_scope = _enum(
            "owner_scope", CancellationOwnerScope, self.owner_scope
        )
        value = _optional_identifier("value", self.value)
        session_kind = _optional_enum(
            "session_kind", SessionKind, self.session_kind
        )
        expected_generation = _optional_non_negative_int(
            "expected_generation", self.expected_generation
        )
        _bool("include_descendants", self.include_descendants)

        valued = {
            CancellationTargetSelector.OPERATION_ID,
            CancellationTargetSelector.TASK_ID,
            CancellationTargetSelector.WORKFLOW_ID,
            CancellationTargetSelector.SESSION_ID,
            CancellationTargetSelector.BACKGROUND_NAME,
        }
        if selector in valued and value is None:
            _fail("target_value_required", "value")
        if selector not in valued and value is not None:
            _fail("target_value_forbidden", "value")
        if selector is CancellationTargetSelector.SESSION_ID:
            if session_kind is None:
                _fail("session_kind_required", "session_kind")
        elif session_kind is not None:
            _fail("session_kind_forbidden", "session_kind")
        if (
            selector is CancellationTargetSelector.ALL_LOCALAGENT
            and not self.include_descendants
        ):
            _fail("all_target_requires_descendants", "include_descendants")
        if (
            selector is CancellationTargetSelector.CURRENT_SPEECH
            and self.include_descendants
        ):
            _fail("speech_descendants_forbidden", "include_descendants")

        object.__setattr__(self, "selector", selector)
        object.__setattr__(self, "owner_scope", owner_scope)
        object.__setattr__(self, "value", value)
        object.__setattr__(self, "session_kind", session_kind)
        object.__setattr__(self, "expected_generation", expected_generation)

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "CancellationTarget":
        data = _mapping(
            "target",
            value,
            {
                "selector",
                "value",
                "expected_generation",
                "owner_scope",
                "include_descendants",
                "session_kind",
            },
        )
        return cls(**data)

    def to_dict(self) -> dict[str, Any]:
        return {
            "selector": _enum_value(self.selector),
            "value": self.value,
            "expected_generation": self.expected_generation,
            "owner_scope": _enum_value(self.owner_scope),
            "include_descendants": self.include_descendants,
            "session_kind": _enum_value(self.session_kind),
        }


@dataclass(frozen=True)
class CancellationRequest:
    cancellation_request_id: str = ""
    action: CancellationAction | str | None = None
    scope: CancellationScope | str | None = None
    target: CancellationTarget | None = None
    source: CancellationSource | str | None = None
    requested_at: datetime | None = None
    reason_code: CancellationRequestReasonCode | str | None = None
    deadline_ms: int | None = None
    user_confirmed_broad_scope: bool = False
    correlation_hint: CancellationCorrelationHint | None = None
    schema_version: str = CANCELLATION_SCHEMA_VERSION

    def __post_init__(self) -> None:
        request_id = _identifier(
            "cancellation_request_id", self.cancellation_request_id
        )
        action = _enum("action", CancellationAction, self.action)
        scope = _enum("scope", CancellationScope, self.scope)
        source = _enum("source", CancellationSource, self.source)
        reason_code = _enum(
            "reason_code", CancellationRequestReasonCode, self.reason_code
        )
        if not isinstance(self.target, CancellationTarget):
            _fail("invalid_contract_type", "target")
        requested_at = _utc_datetime("requested_at", self.requested_at)
        deadline_ms = _optional_positive_bounded_int(
            "deadline_ms", self.deadline_ms, MAX_DEADLINE_MS
        )
        _bool(
            "user_confirmed_broad_scope", self.user_confirmed_broad_scope
        )
        if (
            self.correlation_hint is not None
            and not isinstance(
                self.correlation_hint, CancellationCorrelationHint
            )
        ):
            _fail("invalid_contract_type", "correlation_hint")
        if self.schema_version != CANCELLATION_SCHEMA_VERSION:
            _fail("unsupported_schema_version", "schema_version")

        assert self.target is not None
        if action is CancellationAction.STOP_SPEAKING and not (
            scope is CancellationScope.SPEECH
            and self.target.selector
            is CancellationTargetSelector.CURRENT_SPEECH
        ):
            _fail("invalid_stop_speaking_scope", "scope")
        if scope is CancellationScope.SPEECH and (
            self.target.selector
            is not CancellationTargetSelector.CURRENT_SPEECH
        ):
            _fail("invalid_speech_target", "target")
        if (
            self.target.selector
            is CancellationTargetSelector.CURRENT_SPEECH
            and scope is not CancellationScope.SPEECH
        ):
            _fail("invalid_speech_scope", "scope")

        broad = (
            scope in {
                CancellationScope.ALL_LOCALAGENT_WORK,
                CancellationScope.SHUTDOWN,
            }
            or self.target.selector
            is CancellationTargetSelector.ALL_LOCALAGENT
        )
        if broad and source is CancellationSource.VOICE_INTERIM:
            _fail("interim_broad_scope_forbidden", "source")
        if (
            broad
            and source is not CancellationSource.SHUTDOWN
            and not self.user_confirmed_broad_scope
        ):
            _fail("broad_confirmation_required", "user_confirmed_broad_scope")
        if source is CancellationSource.SHUTDOWN:
            if scope not in {
                CancellationScope.SHUTDOWN,
                CancellationScope.ALL_LOCALAGENT_WORK,
            }:
                _fail("invalid_shutdown_scope", "scope")
            if action is not CancellationAction.CANCEL:
                _fail("invalid_shutdown_action", "action")
        if scope in {
            CancellationScope.ALL_LOCALAGENT_WORK,
            CancellationScope.SHUTDOWN,
        } and self.target.selector is not CancellationTargetSelector.ALL_LOCALAGENT:
            _fail("invalid_broad_target", "target")
        if scope is CancellationScope.SHUTDOWN and action is not CancellationAction.CANCEL:
            _fail("invalid_shutdown_action", "action")

        object.__setattr__(self, "cancellation_request_id", request_id)
        object.__setattr__(self, "action", action)
        object.__setattr__(self, "scope", scope)
        object.__setattr__(self, "source", source)
        object.__setattr__(self, "reason_code", reason_code)
        object.__setattr__(self, "requested_at", requested_at)
        object.__setattr__(self, "deadline_ms", deadline_ms)

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "CancellationRequest":
        data = _mapping(
            "request",
            value,
            {
                "schema_version",
                "cancellation_request_id",
                "action",
                "scope",
                "target",
                "source",
                "requested_at",
                "deadline_ms",
                "reason_code",
                "user_confirmed_broad_scope",
                "correlation_hint",
            },
        )
        if "schema_version" not in data:
            _fail("schema_version_required", "schema_version")
        if "target" in data:
            data["target"] = CancellationTarget.from_dict(data["target"])
        if data.get("correlation_hint") is not None:
            data["correlation_hint"] = CancellationCorrelationHint.from_dict(
                data["correlation_hint"]
            )
        if "requested_at" in data:
            data["requested_at"] = _datetime_from_json(
                "requested_at", data["requested_at"]
            )
        return cls(**data)

    def to_dict(self) -> dict[str, Any]:
        assert self.target is not None
        return {
            "schema_version": self.schema_version,
            "cancellation_request_id": self.cancellation_request_id,
            "action": _enum_value(self.action),
            "scope": _enum_value(self.scope),
            "target": self.target.to_dict(),
            "source": _enum_value(self.source),
            "requested_at": _datetime_value(self.requested_at),
            "deadline_ms": self.deadline_ms,
            "reason_code": _enum_value(self.reason_code),
            "user_confirmed_broad_scope": self.user_confirmed_broad_scope,
            "correlation_hint": (
                None
                if self.correlation_hint is None
                else self.correlation_hint.to_dict()
            ),
        }

    def to_json(self) -> str:
        return _json(self.to_dict())


@dataclass(frozen=True)
class OperationCapabilities:
    can_cancel: bool = False
    can_pause: bool = False
    can_resume: bool = False
    can_stop_speech: bool = False
    supports_descendants: bool = False
    supports_deadline_acknowledgement: bool = False

    def __post_init__(self) -> None:
        for name in (
            "can_cancel",
            "can_pause",
            "can_resume",
            "can_stop_speech",
            "supports_descendants",
            "supports_deadline_acknowledgement",
        ):
            _bool(name, getattr(self, name))

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "OperationCapabilities":
        data = _mapping(
            "capabilities",
            value,
            {
                "can_cancel",
                "can_pause",
                "can_resume",
                "can_stop_speech",
                "supports_descendants",
                "supports_deadline_acknowledgement",
            },
        )
        return cls(**data)

    def to_dict(self) -> dict[str, bool]:
        return {
            "can_cancel": self.can_cancel,
            "can_pause": self.can_pause,
            "can_resume": self.can_resume,
            "can_stop_speech": self.can_stop_speech,
            "supports_descendants": self.supports_descendants,
            "supports_deadline_acknowledgement": (
                self.supports_deadline_acknowledgement
            ),
        }


_TERMINAL_RESULT_STATES = frozenset(
    {
        CancellationState.CANCELLED,
        CancellationState.COMPLETED_BEFORE_CANCEL,
        CancellationState.UNSUPPORTED,
        CancellationState.REJECTED,
        CancellationState.TIMED_OUT,
        CancellationState.FAILED,
    }
)
_ACCEPTED_RESULT_STATES = frozenset(
    {
        CancellationState.ACCEPTED,
        CancellationState.CANCELLING,
        CancellationState.PAUSING,
        CancellationState.PAUSED,
        CancellationState.RESUMING,
        CancellationState.CANCELLED,
    }
)


@dataclass(frozen=True)
class CancellationResult:
    cancellation_request_id: str = ""
    public_reference: str = ""
    action: CancellationAction | str | None = None
    scope: CancellationScope | str | None = None
    resolved_operation_ids: tuple[str, ...] = ()
    state: CancellationState | str | None = None
    target_state: CancellationTargetState | str | None = None
    signal_delivered: bool = False
    target_acknowledged: bool = False
    effect_observed: bool = False
    requested_at: datetime | None = None
    accepted_at: datetime | None = None
    acknowledged_at: datetime | None = None
    finished_at: datetime | None = None
    reason_code: CancellationResultReasonCode | str | None = None
    unsupported_capability: CancellationCapability | str | None = None
    retry_after_ms: int | None = None
    diagnostic_codes: tuple[CancellationDiagnosticCode | str, ...] = ()
    schema_version: str = CANCELLATION_SCHEMA_VERSION

    def __post_init__(self) -> None:
        request_id = _identifier(
            "cancellation_request_id", self.cancellation_request_id
        )
        public_reference = _identifier(
            "public_reference",
            self.public_reference,
            limit=MAX_PUBLIC_REFERENCE_LENGTH,
        )
        action = _enum("action", CancellationAction, self.action)
        scope = _enum("scope", CancellationScope, self.scope)
        state = _enum("state", CancellationState, self.state)
        target_state = _enum(
            "target_state", CancellationTargetState, self.target_state
        )
        reason_code = _enum(
            "reason_code", CancellationResultReasonCode, self.reason_code
        )
        unsupported_capability = _optional_enum(
            "unsupported_capability",
            CancellationCapability,
            self.unsupported_capability,
        )
        operation_ids = _identifier_collection(
            "resolved_operation_ids",
            self.resolved_operation_ids,
            MAX_RESOLVED_OPERATION_IDS,
        )
        diagnostics = _enum_collection(
            "diagnostic_codes",
            CancellationDiagnosticCode,
            self.diagnostic_codes,
            MAX_DIAGNOSTIC_CODES,
        )
        for name in (
            "signal_delivered",
            "target_acknowledged",
            "effect_observed",
        ):
            _bool(name, getattr(self, name))
        requested_at = _utc_datetime("requested_at", self.requested_at)
        accepted_at = _optional_utc_datetime("accepted_at", self.accepted_at)
        acknowledged_at = _optional_utc_datetime(
            "acknowledged_at", self.acknowledged_at
        )
        finished_at = _optional_utc_datetime("finished_at", self.finished_at)
        retry_after_ms = _optional_positive_bounded_int(
            "retry_after_ms", self.retry_after_ms, MAX_RETRY_AFTER_MS
        )
        if self.schema_version != CANCELLATION_SCHEMA_VERSION:
            _fail("unsupported_schema_version", "schema_version")

        _validate_result_timestamps(
            state=state,
            requested_at=requested_at,
            accepted_at=accepted_at,
            acknowledged_at=acknowledged_at,
            finished_at=finished_at,
            target_acknowledged=self.target_acknowledged,
        )
        _validate_result_truthfulness(
            state=state,
            target_state=target_state,
            signal_delivered=self.signal_delivered,
            target_acknowledged=self.target_acknowledged,
            effect_observed=self.effect_observed,
            unsupported_capability=unsupported_capability,
        )

        object.__setattr__(self, "cancellation_request_id", request_id)
        object.__setattr__(self, "public_reference", public_reference)
        object.__setattr__(self, "action", action)
        object.__setattr__(self, "scope", scope)
        object.__setattr__(self, "resolved_operation_ids", operation_ids)
        object.__setattr__(self, "state", state)
        object.__setattr__(self, "target_state", target_state)
        object.__setattr__(self, "requested_at", requested_at)
        object.__setattr__(self, "accepted_at", accepted_at)
        object.__setattr__(self, "acknowledged_at", acknowledged_at)
        object.__setattr__(self, "finished_at", finished_at)
        object.__setattr__(self, "reason_code", reason_code)
        object.__setattr__(
            self, "unsupported_capability", unsupported_capability
        )
        object.__setattr__(self, "retry_after_ms", retry_after_ms)
        object.__setattr__(self, "diagnostic_codes", diagnostics)

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "CancellationResult":
        data = _mapping(
            "result",
            value,
            {
                "schema_version",
                "cancellation_request_id",
                "public_reference",
                "action",
                "scope",
                "resolved_operation_ids",
                "state",
                "target_state",
                "signal_delivered",
                "target_acknowledged",
                "effect_observed",
                "requested_at",
                "accepted_at",
                "acknowledged_at",
                "finished_at",
                "reason_code",
                "unsupported_capability",
                "retry_after_ms",
                "diagnostic_codes",
            },
        )
        if "schema_version" not in data:
            _fail("schema_version_required", "schema_version")
        for name in (
            "requested_at",
            "accepted_at",
            "acknowledged_at",
            "finished_at",
        ):
            if data.get(name) is not None:
                data[name] = _datetime_from_json(name, data[name])
        return cls(**data)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "cancellation_request_id": self.cancellation_request_id,
            "public_reference": self.public_reference,
            "action": _enum_value(self.action),
            "scope": _enum_value(self.scope),
            "resolved_operation_ids": list(self.resolved_operation_ids),
            "state": _enum_value(self.state),
            "target_state": _enum_value(self.target_state),
            "signal_delivered": self.signal_delivered,
            "target_acknowledged": self.target_acknowledged,
            "effect_observed": self.effect_observed,
            "requested_at": _datetime_value(self.requested_at),
            "accepted_at": _datetime_value(self.accepted_at),
            "acknowledged_at": _datetime_value(self.acknowledged_at),
            "finished_at": _datetime_value(self.finished_at),
            "reason_code": _enum_value(self.reason_code),
            "unsupported_capability": _enum_value(
                self.unsupported_capability
            ),
            "retry_after_ms": self.retry_after_ms,
            "diagnostic_codes": [item.value for item in self.diagnostic_codes],
        }

    def to_json(self) -> str:
        return _json(self.to_dict())


def _validate_result_timestamps(
    *,
    state: CancellationState,
    requested_at: datetime,
    accepted_at: datetime | None,
    acknowledged_at: datetime | None,
    finished_at: datetime | None,
    target_acknowledged: bool,
) -> None:
    if state in _ACCEPTED_RESULT_STATES and accepted_at is None:
        _fail("accepted_timestamp_required", "accepted_at")
    if target_acknowledged and acknowledged_at is None:
        _fail("acknowledged_timestamp_required", "acknowledged_at")
    if not target_acknowledged and acknowledged_at is not None:
        _fail("acknowledged_timestamp_forbidden", "acknowledged_at")
    if state in _TERMINAL_RESULT_STATES | {CancellationState.PAUSED}:
        if finished_at is None:
            _fail("finished_timestamp_required", "finished_at")
    elif finished_at is not None:
        _fail("finished_timestamp_forbidden", "finished_at")

    ordered = [
        value
        for value in (requested_at, accepted_at, acknowledged_at, finished_at)
        if value is not None
    ]
    if any(later < earlier for earlier, later in zip(ordered, ordered[1:])):
        _fail("timestamp_order_invalid", "requested_at")


def _validate_result_truthfulness(
    *,
    state: CancellationState,
    target_state: CancellationTargetState,
    signal_delivered: bool,
    target_acknowledged: bool,
    effect_observed: bool,
    unsupported_capability: CancellationCapability | None,
) -> None:
    if effect_observed and not target_acknowledged:
        _fail("effect_requires_acknowledgement", "effect_observed")
    if (
        target_acknowledged
        and not signal_delivered
        and state is not CancellationState.COMPLETED_BEFORE_CANCEL
    ):
        _fail("acknowledgement_requires_signal", "target_acknowledged")
    if state is CancellationState.CANCELLED:
        if not (signal_delivered and target_acknowledged and effect_observed):
            _fail("cancelled_requires_observed_effect", "state")
        if target_state is not CancellationTargetState.CANCELLED:
            _fail("cancelled_target_state_required", "target_state")
    if state is CancellationState.PAUSED:
        if not (signal_delivered and target_acknowledged and effect_observed):
            _fail("paused_requires_observed_effect", "state")
        if target_state is not CancellationTargetState.PAUSED:
            _fail("paused_target_state_required", "target_state")
    if state is CancellationState.ACCEPTED and (
        target_acknowledged or effect_observed
    ):
        _fail("accepted_cannot_claim_effect", "state")
    if state is CancellationState.COMPLETED_BEFORE_CANCEL:
        if signal_delivered or effect_observed:
            _fail("completed_before_cannot_claim_signal", "state")
        if target_state is not CancellationTargetState.COMPLETED:
            _fail("completed_target_state_required", "target_state")
    if state in {
        CancellationState.UNSUPPORTED,
        CancellationState.REJECTED,
        CancellationState.TIMED_OUT,
        CancellationState.FAILED,
    } and effect_observed:
        _fail("failure_state_cannot_claim_effect", "state")
    if state is CancellationState.UNSUPPORTED:
        if signal_delivered or target_acknowledged:
            _fail("unsupported_cannot_claim_signal", "state")
        if unsupported_capability is None:
            _fail(
                "unsupported_capability_required", "unsupported_capability"
            )
        if target_state is not CancellationTargetState.UNSUPPORTED:
            _fail("unsupported_target_state_required", "target_state")
    elif unsupported_capability is not None:
        _fail(
            "unsupported_capability_forbidden", "unsupported_capability"
        )
    if state is CancellationState.REJECTED and (
        signal_delivered or target_acknowledged
    ):
        _fail("rejected_cannot_claim_signal", "state")
    if state in {
        CancellationState.REQUESTED,
        CancellationState.RESOLVING_TARGET,
    } and (signal_delivered or target_acknowledged or effect_observed):
        _fail("pre_acceptance_cannot_claim_signal", "state")


_E = TypeVar("_E", bound=Enum)


def _fail(code: str, field: str | None = None) -> None:
    raise CancellationContractError(code, field)


def _identifier(
    name: str,
    value: object,
    *,
    limit: int = MAX_IDENTIFIER_LENGTH,
) -> str:
    if not isinstance(value, str):
        _fail("identifier_type_invalid", name)
    if not value or len(value) > limit:
        _fail("identifier_length_invalid", name)
    if value != value.strip() or not _OPAQUE_IDENTIFIER_RE.fullmatch(value):
        _fail("identifier_format_invalid", name)
    return value


def _optional_identifier(name: str, value: object | None) -> str | None:
    return None if value is None else _identifier(name, value)


def _enum(name: str, enum_type: type[_E], value: object) -> _E:
    if isinstance(value, enum_type):
        return value
    try:
        return enum_type(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        _fail("enum_value_invalid", name)


def _optional_enum(
    name: str, enum_type: type[_E], value: object | None
) -> _E | None:
    return None if value is None else _enum(name, enum_type, value)


def _bool(name: str, value: object) -> bool:
    if not isinstance(value, bool):
        _fail("boolean_type_invalid", name)
    return value


def _non_negative_int(name: str, value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        _fail("non_negative_integer_required", name)
    return value


def _optional_non_negative_int(
    name: str, value: object | None
) -> int | None:
    return None if value is None else _non_negative_int(name, value)


def _optional_positive_bounded_int(
    name: str, value: object | None, maximum: int
) -> int | None:
    if value is None:
        return None
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or value <= 0
        or value > maximum
    ):
        _fail("positive_bounded_integer_required", name)
    return value


def _utc_datetime(name: str, value: object) -> datetime:
    if not isinstance(value, datetime):
        _fail("utc_datetime_required", name)
    try:
        offset = value.utcoffset()
    except Exception:
        _fail("utc_datetime_required", name)
    if value.tzinfo is None or offset != timedelta(0):
        _fail("utc_datetime_required", name)
    return value.astimezone(timezone.utc)


def _optional_utc_datetime(
    name: str, value: object | None
) -> datetime | None:
    return None if value is None else _utc_datetime(name, value)


def _datetime_from_json(name: str, value: object) -> datetime:
    if not isinstance(value, str) or len(value) > 40:
        _fail("utc_datetime_required", name)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        _fail("utc_datetime_required", name)
    return _utc_datetime(name, parsed)


def _datetime_value(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat()


def _enum_value(value: Enum | None) -> str | None:
    return None if value is None else str(value.value)


def _mapping(
    name: str, value: object, allowed_fields: set[str]
) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        _fail("mapping_required", name)
    try:
        if len(value) > len(allowed_fields):
            _fail("mapping_too_large", name)
        data = dict(value)
    except CancellationContractError:
        raise
    except Exception:
        _fail("mapping_invalid", name)
    if not all(isinstance(key, str) for key in data):
        _fail("mapping_key_invalid", name)
    if set(data) - allowed_fields:
        _fail("unknown_field", name)
    return data


def _identifier_collection(
    name: str, values: object, maximum: int
) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)):
        _fail("collection_type_invalid", name)
    try:
        items = tuple(values)  # type: ignore[arg-type]
    except TypeError:
        _fail("collection_type_invalid", name)
    if len(items) > maximum:
        _fail("collection_too_large", name)
    return tuple(sorted({_identifier(name, item) for item in items}))


def _enum_collection(
    name: str,
    enum_type: type[_E],
    values: object,
    maximum: int,
) -> tuple[_E, ...]:
    if isinstance(values, (str, bytes)):
        _fail("collection_type_invalid", name)
    try:
        items = tuple(values)  # type: ignore[arg-type]
    except TypeError:
        _fail("collection_type_invalid", name)
    if len(items) > maximum:
        _fail("collection_too_large", name)
    normalized = {_enum(name, enum_type, item) for item in items}
    return tuple(sorted(normalized, key=lambda item: str(item.value)))


def _json(value: Mapping[str, Any]) -> str:
    return json.dumps(
        value,
        ensure_ascii=True,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    )


__all__ = [
    "AdapterControlResult",
    "CANCELLATION_SCHEMA_VERSION",
    "CancellationAction",
    "CancellationCapability",
    "CancellationContractError",
    "CancellationContractValidationError",
    "CancellationCorrelationHint",
    "CancellationDiagnosticCode",
    "CancellationOwnerScope",
    "CancellationRequest",
    "CancellationRequestReasonCode",
    "CancellationResult",
    "CancellationResultReasonCode",
    "CancellationScope",
    "CancellationSource",
    "CancellationState",
    "CancellationTarget",
    "CancellationTargetSelector",
    "CancellationTargetState",
    "CancellationValidationError",
    "MAX_DEADLINE_MS",
    "MAX_DIAGNOSTIC_CODES",
    "MAX_IDENTIFIER_LENGTH",
    "MAX_PUBLIC_REFERENCE_LENGTH",
    "MAX_RESOLVED_OPERATION_IDS",
    "MAX_RETRY_AFTER_MS",
    "OperationCapabilities",
    "OperationCorrelation",
    "SessionKind",
]
