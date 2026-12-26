# SPDX-License-Identifier: MPL-2.0
"""Strict, privacy-safe contracts for deterministic Living Presence state."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
import math
import re
from typing import Any, Mapping


LIVING_PRESENCE_SCHEMA_VERSION = "1.0"
MAX_IDENTIFIER_LENGTH = 128
MAX_DIMENSION = 16_384
MAX_GEOMETRY_GENERATION = 1_000_000
_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_:-]{0,127}$")
_SOURCE_TOKEN = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


class PresenceValidationError(ValueError):
    """Validation failure that exposes only a stable code and field label."""

    def __init__(self, code: str, field: str | None = None) -> None:
        self.code = code
        self.field = field
        super().__init__("presence validation failed: " + code + (" (" + field + ")" if field else ""))


class LivingPresenceEventType(str, Enum):
    SPEECH_STARTED = "speech_started"
    SPEECH_AMPLITUDE_CHANGED = "speech_amplitude_changed"
    SPEECH_ENDED = "speech_ended"
    TASK_STARTED = "task_started"
    TASK_TARGET_CHANGED = "task_target_changed"
    PERMISSION_REQUESTED = "permission_requested"
    TASK_COMPLETED = "task_completed"
    TASK_FAILED = "task_failed"
    USER_INTERRUPTED = "user_interrupted"
    VISIBILITY_CHANGED = "visibility_changed"
    MONITOR_CHANGED = "monitor_changed"
    SIZE_CHANGED = "size_changed"


class PresenceActivity(str, Enum):
    IDLE = "IDLE"
    LISTENING = "LISTENING"
    THINKING = "THINKING"
    SPEAKING = "SPEAKING"
    EXECUTING = "EXECUTING"
    WAITING_FOR_CONFIRMATION = "WAITING_FOR_CONFIRMATION"
    PAUSED = "PAUSED"


class PresenceVisibility(str, Enum):
    VISIBLE = "VISIBLE"
    HIDDEN = "HIDDEN"


class PresenceAlert(str, Enum):
    NORMAL = "NORMAL"
    WARNING = "WARNING"
    ERROR = "ERROR"


class PresenceSourceClass(str, Enum):
    SPEECH = "speech"
    TASK = "task"
    PERMISSION = "permission"
    INTERACTION = "interaction"
    DISPLAY = "display"
    TEST = "test"


class TaskPhase(str, Enum):
    THINKING = "thinking"
    EXECUTING = "executing"


class TargetType(str, Enum):
    POINT = "point"
    ELEMENT = "element"
    REGION = "region"


class SafeReasonCode(str, Enum):
    COMPLETED = "completed"
    SPEECH_ENDED = "speech_ended"
    EXECUTION_FAILED = "execution_failed"
    RUNTIME_FAILED = "runtime_failed"
    INTERRUPTION_REQUESTED = "interruption_requested"
    INTERRUPTION_ACKNOWLEDGED = "interruption_acknowledged"


SUPPORTED_LIVING_PRESENCE_EVENT_TYPES = frozenset(item.value for item in LivingPresenceEventType)


def _fail(code: str, name: str | None = None) -> None:
    raise PresenceValidationError(code, name)


def _enum(name: str, enum_type: type[Enum], value: object) -> Enum:
    if isinstance(value, enum_type):
        return value
    try:
        return enum_type(value)
    except (TypeError, ValueError):
        _fail("enum_value_invalid", name)


def _identifier(name: str, value: object) -> str:
    if not isinstance(value, str) or _IDENTIFIER.fullmatch(value) is None:
        _fail("identifier_invalid", name)
    return value


def _finite(name: str, value: object, minimum: float = 0.0, maximum: float = 1.0) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        _fail("finite_number_required", name)
    number = float(value)
    if not math.isfinite(number) or not minimum <= number <= maximum:
        _fail("number_out_of_range", name)
    return number


def _positive_int(name: str, value: object, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 < value <= maximum:
        _fail("positive_integer_required", name)
    return value


def _utc_datetime(value: object) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() != timedelta(0):
        _fail("utc_datetime_required", "timestamp_utc")
    return value.astimezone(timezone.utc)


@dataclass(frozen=True)
class PresenceCorrelation:
    operation_id: str | None = None
    execution_id: str | None = None
    task_id: str | None = None
    workflow_id: str | None = None
    session_id: str | None = None

    def __post_init__(self) -> None:
        if all(value is None for value in self.__dict__.values()):
            _fail("correlation_empty", "correlation")
        for name, value in self.__dict__.items():
            if value is not None:
                object.__setattr__(self, name, _identifier(name, value))

    @classmethod
    def from_mapping(cls, value: object) -> "PresenceCorrelation":
        if isinstance(value, cls):
            return value
        if not isinstance(value, Mapping) or set(value) - set(cls.__dataclass_fields__) or not value:
            _fail("correlation_invalid", "correlation")
        return cls(**dict(value))

    def to_mapping(self) -> dict[str, str]:
        return {name: value for name, value in self.__dict__.items() if value is not None}


class PresenceEyelidGestureKind(str, Enum):
    # Add a later expression only after the first actual single-Eye visual gate.
    GENTLE_JOY = "GENTLE_JOY"


class PresenceCosmeticIdleSource(str, Enum):
    VERIFIED_LOCAL_OWNER = "VERIFIED_LOCAL_OWNER"
    SYNTHETIC_VALIDATION_ONLY = "SYNTHETIC_VALIDATION_ONLY"


class PresenceCosmeticRestPhase(str, Enum):
    AWAKE = "AWAKE"
    DROWSY = "DROWSY"
    ASLEEP = "ASLEEP"


@dataclass(frozen=True)
class PresenceCosmeticIdleFacts:
    """Content-free facts, authenticated by a borrowed existing-owner predicate.

    Aggregate GetLastInputInfo alone cannot establish user_idle_trusted. There
    is no default producer, input hook, microphone, transcript or renderer command.
    Every blocker is explicit; this contract changes no operational authority.
    """
    source: PresenceCosmeticIdleSource | str
    session_id: str
    session_generation: int
    producer_sequence: int
    idle_started_at: float
    observed_at: float
    expires_at: float
    user_idle_trusted: bool
    actual_work_idle: bool
    display_authorized: bool
    session_unlocked: bool
    system_suspended: bool
    queued_action: bool
    approval_pending: bool
    important_event_pending: bool
    speech_active: bool
    listening_active: bool
    viewing_active: bool
    quiet_mode: bool

    def __post_init__(self) -> None:
        object.__setattr__(self, "source", _enum("source", PresenceCosmeticIdleSource, self.source))
        object.__setattr__(self, "session_id", _identifier("session_id", self.session_id))
        if type(self.session_generation) is not int or not 0 <= self.session_generation <= 2**63 - 1:
            _fail("cosmetic_session_generation_invalid", "session_generation")
        _positive_int("producer_sequence", self.producer_sequence, 2**63 - 1)
        for name in ("idle_started_at", "observed_at", "expires_at"):
            object.__setattr__(self, name, _finite(name, getattr(self, name), 0., 1.e12))
        if not self.idle_started_at <= self.observed_at < self.expires_at <= self.observed_at + 5.:
            _fail("cosmetic_idle_freshness_invalid", "expires_at")
        for name in tuple(self.__dataclass_fields__)[7:]:
            if type(getattr(self, name)) is not bool:
                _fail("cosmetic_idle_boolean_required", name)

    @classmethod
    def from_mapping(cls, value: object) -> "PresenceCosmeticIdleFacts":
        if type(value) is not dict or set(value) != set(cls.__dataclass_fields__):
            _fail("cosmetic_idle_fields_invalid", "facts")
        return cls(**value)


@dataclass(frozen=True)
class PresenceCosmeticRestPresentation:
    """Owner-derived intent only; no sleep/wake graphics are admitted by this DTO."""
    phase: PresenceCosmeticRestPhase = PresenceCosmeticRestPhase.AWAKE
    closure: float = 0.0

    def __post_init__(self) -> None:
        object.__setattr__(self, "phase", _enum("phase", PresenceCosmeticRestPhase, self.phase))
        object.__setattr__(self, "closure", _finite("closure", self.closure))
        if (self.phase is PresenceCosmeticRestPhase.AWAKE and self.closure != 0.
                or self.phase is PresenceCosmeticRestPhase.ASLEEP and self.closure != 1.
                or self.phase is PresenceCosmeticRestPhase.DROWSY and self.closure >= 1.):
            _fail("cosmetic_rest_phase_closure_invalid", "closure")


class PresenceEyelidGestureSource(str, Enum):
    TRUSTED_TURN_PROPOSAL = "TRUSTED_TURN_PROPOSAL"
    SYNTHETIC_VALIDATION_ONLY = "SYNTHETIC_VALIDATION_ONLY"


@dataclass(frozen=True)
class PresenceEyelidGestureProposal:
    """Closed cosmetic proposal, never a task/permission/completion fact.

    The existing turn owner must verify correlation, session generation and
    sequence. Naming TRUSTED_TURN_PROPOSAL is not authentication. No transcript,
    free graphical parameter, class name, code or extra illustrated part exists.
    """
    proposal_id: str
    kind: PresenceEyelidGestureKind | str
    source: PresenceEyelidGestureSource | str
    correlation: PresenceCorrelation
    session_generation: int
    producer_sequence: int
    issued_at: float
    expires_at: float
    duration_seconds: float
    intensity: float
    segment_id: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "proposal_id", _identifier("proposal_id", self.proposal_id))
        object.__setattr__(self, "kind", _enum("kind", PresenceEyelidGestureKind, self.kind))
        object.__setattr__(self, "source", _enum("source", PresenceEyelidGestureSource, self.source))
        if (not isinstance(self.correlation, PresenceCorrelation)
                or self.correlation.session_id is None or self.correlation.operation_id is None):
            _fail("gesture_turn_correlation_required", "correlation")
        # Reuse ConversationSessionAgent's nonnegative generation convention.
        if type(self.session_generation) is not int or not 0 <= self.session_generation <= 2**63 - 1:
            _fail("gesture_generation_invalid", "session_generation")
        _positive_int("producer_sequence", self.producer_sequence, 2**63 - 1)
        for name, low, high in (("issued_at", 0., 1.e12), ("expires_at", 0., 1.e12),
                ("duration_seconds", .15, 1.2), ("intensity", .05, .35)):
            object.__setattr__(self, name, _finite(name, getattr(self, name), low, high))
        if not self.duration_seconds <= self.expires_at - self.issued_at <= 3.:
            _fail("gesture_expiry_invalid", "expires_at")
        if self.segment_id is not None:
            object.__setattr__(self, "segment_id", _identifier("segment_id", self.segment_id))

    @classmethod
    def from_mapping(cls, value: object) -> "PresenceEyelidGestureProposal":
        if type(value) is not dict or set(value) != set(cls.__dataclass_fields__):
            _fail("gesture_fields_invalid", "proposal")
        data = dict(value)
        data["correlation"] = PresenceCorrelation.from_mapping(data["correlation"])
        return cls(**data)


@dataclass(frozen=True)
class PresenceEyelidGesturePresentation:
    """Start resolved by the existing owner, not by a model creation time."""
    proposal: PresenceEyelidGestureProposal
    started_at: float

    def __post_init__(self) -> None:
        if not isinstance(self.proposal, PresenceEyelidGestureProposal):
            _fail("gesture_proposal_required", "proposal")
        object.__setattr__(self, "started_at", _finite("started_at", self.started_at, 0., 1.e12))
        if not self.proposal.issued_at <= self.started_at < self.proposal.expires_at:
            _fail("gesture_start_invalid", "started_at")

    @property
    def ends_at(self) -> float:
        return min(self.proposal.expires_at, self.started_at + self.proposal.duration_seconds)


@dataclass(frozen=True)
class PresenceTarget:
    screen_id: str
    normalized_x: float
    normalized_y: float
    target_type: TargetType
    confidence: float

    def __post_init__(self) -> None:
        object.__setattr__(self, "screen_id", _identifier("screen_id", self.screen_id))
        object.__setattr__(self, "normalized_x", _finite("normalized_x", self.normalized_x))
        object.__setattr__(self, "normalized_y", _finite("normalized_y", self.normalized_y))
        object.__setattr__(self, "target_type", _enum("target_type", TargetType, self.target_type))
        object.__setattr__(self, "confidence", _finite("confidence", self.confidence))


_PAYLOAD_FIELDS: dict[LivingPresenceEventType, frozenset[str]] = {
    LivingPresenceEventType.SPEECH_STARTED: frozenset({"speech_state"}),
    LivingPresenceEventType.SPEECH_AMPLITUDE_CHANGED: frozenset({"amplitude"}),
    LivingPresenceEventType.SPEECH_ENDED: frozenset({"reason_code"}),
    LivingPresenceEventType.TASK_STARTED: frozenset({"phase"}),
    LivingPresenceEventType.TASK_TARGET_CHANGED: frozenset({"screen_id", "normalized_x", "normalized_y", "target_type", "confidence"}),
    LivingPresenceEventType.PERMISSION_REQUESTED: frozenset({"confirmation_required"}),
    LivingPresenceEventType.TASK_COMPLETED: frozenset({"status"}),
    LivingPresenceEventType.TASK_FAILED: frozenset({"reason_code"}),
    LivingPresenceEventType.USER_INTERRUPTED: frozenset({"acknowledged", "reason_code"}),
    LivingPresenceEventType.VISIBILITY_CHANGED: frozenset({"visibility"}),
    LivingPresenceEventType.MONITOR_CHANGED: frozenset({"monitor_id", "geometry_generation"}),
    LivingPresenceEventType.SIZE_CHANGED: frozenset({"width", "height", "geometry_generation"}),
}


def _validate_payload(event_type: LivingPresenceEventType, payload: object) -> tuple[tuple[str, object], ...]:
    if not isinstance(payload, Mapping):
        _fail("payload_mapping_required", "payload")
    data = dict(payload)
    allowed = _PAYLOAD_FIELDS[event_type]
    if set(data) != allowed:
        _fail("payload_fields_invalid", "payload")
    if event_type is LivingPresenceEventType.SPEECH_STARTED:
        if data["speech_state"] != "started":
            _fail("payload_value_invalid", "speech_state")
    elif event_type is LivingPresenceEventType.SPEECH_AMPLITUDE_CHANGED:
        data["amplitude"] = _finite("amplitude", data["amplitude"])
    elif event_type in {LivingPresenceEventType.SPEECH_ENDED, LivingPresenceEventType.TASK_FAILED}:
        data["reason_code"] = _enum("reason_code", SafeReasonCode, data["reason_code"])
    elif event_type is LivingPresenceEventType.TASK_STARTED:
        data["phase"] = _enum("phase", TaskPhase, data["phase"])
    elif event_type is LivingPresenceEventType.TASK_TARGET_CHANGED:
        target = PresenceTarget(**data)
        data = {"target": target}
    elif event_type is LivingPresenceEventType.PERMISSION_REQUESTED:
        if data["confirmation_required"] is not True:
            _fail("payload_value_invalid", "confirmation_required")
    elif event_type is LivingPresenceEventType.TASK_COMPLETED:
        if data["status"] != "completed":
            _fail("payload_value_invalid", "status")
    elif event_type is LivingPresenceEventType.USER_INTERRUPTED:
        if not isinstance(data["acknowledged"], bool):
            _fail("boolean_required", "acknowledged")
        data["reason_code"] = _enum("reason_code", SafeReasonCode, data["reason_code"])
    elif event_type is LivingPresenceEventType.VISIBILITY_CHANGED:
        data["visibility"] = _enum("visibility", PresenceVisibility, data["visibility"])
    elif event_type is LivingPresenceEventType.MONITOR_CHANGED:
        data["monitor_id"] = _identifier("monitor_id", data["monitor_id"])
        data["geometry_generation"] = _positive_int("geometry_generation", data["geometry_generation"], MAX_GEOMETRY_GENERATION)
    elif event_type is LivingPresenceEventType.SIZE_CHANGED:
        data["width"] = _positive_int("width", data["width"], MAX_DIMENSION)
        data["height"] = _positive_int("height", data["height"], MAX_DIMENSION)
        data["geometry_generation"] = _positive_int("geometry_generation", data["geometry_generation"], MAX_GEOMETRY_GENERATION)
    return tuple(sorted(data.items(), key=lambda item: item[0]))


@dataclass(frozen=True)
class LivingPresenceEvent:
    event_id: str
    event_type: LivingPresenceEventType | str
    source_class: PresenceSourceClass | str
    timestamp_utc: datetime
    monotonic_timestamp: float
    payload: Mapping[str, Any]
    correlation: PresenceCorrelation | Mapping[str, Any] | None = None
    producer_sequence: int | None = None
    schema_version: str = LIVING_PRESENCE_SCHEMA_VERSION

    def __post_init__(self) -> None:
        object.__setattr__(self, "event_id", _identifier("event_id", self.event_id))
        object.__setattr__(self, "event_type", _enum("event_type", LivingPresenceEventType, self.event_type))
        object.__setattr__(self, "source_class", _enum("source_class", PresenceSourceClass, self.source_class))
        if self.schema_version != LIVING_PRESENCE_SCHEMA_VERSION:
            _fail("schema_version_invalid", "schema_version")
        object.__setattr__(self, "timestamp_utc", _utc_datetime(self.timestamp_utc))
        object.__setattr__(self, "monotonic_timestamp", _finite("monotonic_timestamp", self.monotonic_timestamp, 0.0, float("inf")))
        if self.producer_sequence is not None:
            object.__setattr__(self, "producer_sequence", _positive_int("producer_sequence", self.producer_sequence, 2**63 - 1))
        if self.correlation is not None:
            object.__setattr__(self, "correlation", PresenceCorrelation.from_mapping(self.correlation))
        if self.event_type in {LivingPresenceEventType.TASK_STARTED, LivingPresenceEventType.TASK_TARGET_CHANGED, LivingPresenceEventType.PERMISSION_REQUESTED, LivingPresenceEventType.TASK_COMPLETED, LivingPresenceEventType.TASK_FAILED, LivingPresenceEventType.USER_INTERRUPTED}:
            if self.correlation is None or self.correlation.execution_id is None or self.correlation.task_id is None:
                _fail("task_correlation_required", "correlation")
        object.__setattr__(self, "payload", _validate_payload(self.event_type, self.payload))

    def payload_value(self, name: str) -> object:
        return dict(self.payload)[name]

    def to_runtime_payload(self) -> dict[str, object]:
        payload: dict[str, object] = dict(self.payload)
        if "target" in payload:
            target = payload.pop("target")
            assert isinstance(target, PresenceTarget)
            payload.update({"screen_id": target.screen_id, "normalized_x": target.normalized_x, "normalized_y": target.normalized_y, "target_type": target.target_type.value, "confidence": target.confidence})
        for name, value in tuple(payload.items()):
            if isinstance(value, Enum):
                payload[name] = value.value
        return {"schema_version": self.schema_version, "event_id": self.event_id, "source_class": self.source_class.value, "timestamp_utc": self.timestamp_utc.isoformat(), "monotonic_timestamp": self.monotonic_timestamp, "producer_sequence": self.producer_sequence, "correlation": None if self.correlation is None else self.correlation.to_mapping(), "payload": payload}

    @classmethod
    def from_runtime_event(cls, event: object) -> "LivingPresenceEvent":
        from schemas.runtime_event_schema import RuntimeEvent
        if not isinstance(event, RuntimeEvent) or event.event_type not in SUPPORTED_LIVING_PRESENCE_EVENT_TYPES:
            _fail("runtime_event_invalid", "event")
        envelope = event.payload
        if not isinstance(envelope, Mapping) or set(envelope) != {"schema_version", "event_id", "source_class", "timestamp_utc", "monotonic_timestamp", "producer_sequence", "correlation", "payload"}:
            _fail("envelope_fields_invalid", "payload")
        if envelope["event_id"] != event.event_id:
            _fail("event_id_mismatch", "event_id")
        try:
            timestamp = datetime.fromisoformat(str(envelope["timestamp_utc"]).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            _fail("utc_datetime_required", "timestamp_utc")
        return cls(event_id=envelope["event_id"], event_type=event.event_type, source_class=envelope["source_class"], timestamp_utc=timestamp, monotonic_timestamp=envelope["monotonic_timestamp"], producer_sequence=envelope["producer_sequence"], correlation=envelope["correlation"], payload=envelope["payload"], schema_version=envelope["schema_version"])


def validate_living_presence_runtime_payload(event_type: object, payload: object) -> dict[str, object]:
    """Validate a RuntimeEvent envelope without retaining mutable input data."""
    from schemas.runtime_event_schema import RuntimeEvent
    if event_type not in SUPPORTED_LIVING_PRESENCE_EVENT_TYPES or not isinstance(payload, Mapping):
        _fail("runtime_event_invalid", "event")
    envelope = dict(payload)
    event = RuntimeEvent(event_id=envelope.get("event_id", "invalid"), event_type=str(event_type), timestamp=datetime.now(timezone.utc), source="presence", payload=envelope)
    return LivingPresenceEvent.from_runtime_event(event).to_runtime_payload()


@dataclass(frozen=True)
class PresenceVoiceReactivityState:
    """Independent bounded voice state consumed by Living Presence visuals."""

    schema_version: str
    utterance_id: str
    output_sequence: int
    source: str
    quality_profile: str
    phase: str
    amplitude: float
    frequency_bands: tuple[float, ...]
    speaking: bool
    terminal: bool
    terminal_reason: str | None
    synthetic: bool
    monotonic_timestamp: float
    publication_reason: str
    replaced_utterance_id: str | None = None

    @classmethod
    def from_runtime_payload(cls, payload: object) -> "PresenceVoiceReactivityState":
        from schemas.runtime_event_schema import (
            RuntimeEventType,
            validate_presence_voice_reactivity_event_payload,
        )

        data = validate_presence_voice_reactivity_event_payload(
            RuntimeEventType.PRESENCE_VOICE_REACTIVITY_UPDATED, payload
        )
        data["frequency_bands"] = tuple(data["frequency_bands"])
        return cls(**data)

    @property
    def visual_intensity(self) -> float:
        return 0.0 if self.terminal else self.amplitude


__all__ = ["LIVING_PRESENCE_SCHEMA_VERSION", "LivingPresenceEvent", "LivingPresenceEventType", "MAX_DIMENSION", "PresenceActivity", "PresenceAlert", "PresenceCorrelation", "PresenceSourceClass", "PresenceTarget", "PresenceValidationError", "PresenceVisibility", "PresenceVoiceReactivityState", "SafeReasonCode", "SUPPORTED_LIVING_PRESENCE_EVENT_TYPES", "TargetType", "TaskPhase", "validate_living_presence_runtime_payload"]
