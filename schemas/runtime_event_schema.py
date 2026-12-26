# SPDX-License-Identifier: MPL-2.0
"""Structured, decision-free contracts for runtime event transport."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from enum import Enum
import math
import re
from typing import Any, Mapping
from uuid import uuid4

from schemas.cancellation_contract import (
    CancellationAction,
    CancellationDiagnosticCode,
    CancellationResultReasonCode,
    CancellationScope,
    CancellationState,
)
from schemas.presence_voice_reactivity_schema import (
    MAX_BANDS_HARD_LIMIT,
    MAX_SEQUENCE,
    PRESENCE_VOICE_REACTIVITY_SCHEMA_VERSION,
    ReactivityPhase,
    ReactivityQualityProfile,
    ReactivitySource,
    TerminalReason,
    validate_utterance_id,
)


CANCELLATION_EVENT_SCHEMA_VERSION = "1.0"
MAX_CANCELLATION_EVENT_DIAGNOSTICS = 16
MAX_CANCELLATION_EVENT_TARGETS = 64
_SAFE_CANCELLATION_TOKEN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_:-]{0,127}$")
_CANCELLATION_SOURCE_CLASSES = frozenset(
    {
        "coordinator",
        "task_bridge",
        "workflow_bridge",
        "immediate_runtime",
        "resource_adapter",
        "shutdown",
        "api",
    }
)
_CANCELLATION_TARGET_CATEGORIES = frozenset(
    {"speech", "foreground", "task", "workflow", "background", "all_localagent", "shutdown"}
)


class RuntimeEventType(str, Enum):
    TELEMETRY_UPDATED = "telemetry_updated"
    RUNTIME_STATE_CHANGED = "runtime_state_changed"
    TASK_ADMISSION_DECIDED = "task_admission_decided"
    TASK_PAUSED = "task_paused"
    TASK_RESUMED = "task_resumed"
    QUALITY_CHANGED = "quality_changed"
    MODALITY_CHANGED = "modality_changed"
    MODEL_LOADED = "model_loaded"
    MODEL_UNLOADED = "model_unloaded"
    MEMORY_PRESSURE = "memory_pressure"
    RESOURCE_RECOVERED = "resource_recovered"
    CAPABILITY_SCORE_CHANGED = "capability_score_changed"
    CANCELLATION_REQUESTED = "cancellation_requested"
    CANCELLATION_ACCEPTED = "cancellation_accepted"
    CANCELLATION_SIGNAL_DELIVERED = "cancellation_signal_delivered"
    CANCELLATION_ACKNOWLEDGED = "cancellation_acknowledged"
    CANCELLATION_EFFECT_OBSERVED = "cancellation_effect_observed"
    CANCELLATION_COMPLETED = "cancellation_completed"
    CANCELLATION_UNSUPPORTED = "cancellation_unsupported"
    CANCELLATION_REJECTED = "cancellation_rejected"
    CANCELLATION_TIMED_OUT = "cancellation_timed_out"
    CANCELLATION_FAILED = "cancellation_failed"
    CANCELLATION_LATE_ACKNOWLEDGEMENT = "cancellation_late_acknowledgement"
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
    PRESENCE_VOICE_REACTIVITY_UPDATED = "presence_voice_reactivity_updated"


SUPPORTED_EVENT_TYPES = frozenset(item.value for item in RuntimeEventType)
CANCELLATION_EVENT_TYPES = frozenset(
    item.value for item in RuntimeEventType if item.name.startswith("CANCELLATION_")
)
LIVING_PRESENCE_EVENT_TYPES = frozenset(
    {
        RuntimeEventType.SPEECH_STARTED.value,
        RuntimeEventType.SPEECH_AMPLITUDE_CHANGED.value,
        RuntimeEventType.SPEECH_ENDED.value,
        RuntimeEventType.TASK_STARTED.value,
        RuntimeEventType.TASK_TARGET_CHANGED.value,
        RuntimeEventType.PERMISSION_REQUESTED.value,
        RuntimeEventType.TASK_COMPLETED.value,
        RuntimeEventType.TASK_FAILED.value,
        RuntimeEventType.USER_INTERRUPTED.value,
        RuntimeEventType.VISIBILITY_CHANGED.value,
        RuntimeEventType.MONITOR_CHANGED.value,
        RuntimeEventType.SIZE_CHANGED.value,
    }
)
PRESENCE_VOICE_REACTIVITY_EVENT_TYPES = frozenset(
    {RuntimeEventType.PRESENCE_VOICE_REACTIVITY_UPDATED.value}
)
PRESENCE_VOICE_REACTIVITY_PAYLOAD_FIELDS = frozenset(
    {
        "schema_version",
        "utterance_id",
        "output_sequence",
        "source",
        "quality_profile",
        "phase",
        "amplitude",
        "frequency_bands",
        "speaking",
        "terminal",
        "terminal_reason",
        "synthetic",
        "monotonic_timestamp",
        "publication_reason",
        "replaced_utterance_id",
    }
)
_VOICE_REACTIVITY_PUBLICATION_REASONS = frozenset(
    {"START", "UPDATE", "TERMINAL", "QUALITY", "SHUTDOWN"}
)
CANCELLATION_EVENT_PAYLOAD_FIELDS = frozenset(
    {
        "schema_version",
        "event_id",
        "public_reference",
        "action",
        "scope",
        "state",
        "target_count",
        "signal_delivered",
        "acknowledged",
        "effect_observed",
        "reason_code",
        "diagnostic_codes",
        "source_class",
        "timestamp",
        "transition_sequence",
        "target_category",
    }
)


def is_cancellation_event_type(event_type: Any) -> bool:
    value = event_type.value if isinstance(event_type, Enum) else event_type
    return isinstance(value, str) and value in CANCELLATION_EVENT_TYPES


def is_living_presence_event_type(event_type: Any) -> bool:
    value = event_type.value if isinstance(event_type, Enum) else event_type
    return isinstance(value, str) and value in LIVING_PRESENCE_EVENT_TYPES


def is_presence_voice_reactivity_event_type(event_type: Any) -> bool:
    value = event_type.value if isinstance(event_type, Enum) else event_type
    return isinstance(value, str) and value in PRESENCE_VOICE_REACTIVITY_EVENT_TYPES


def validate_presence_voice_reactivity_event_payload(
    event_type: str | RuntimeEventType,
    payload: Mapping[str, Any],
) -> dict[str, Any]:
    """Validate one bounded, normalized, content-free reactivity fact."""
    value = event_type.value if isinstance(event_type, RuntimeEventType) else event_type
    if value not in PRESENCE_VOICE_REACTIVITY_EVENT_TYPES:
        raise ValueError("unsupported presence voice reactivity event type")
    if not isinstance(payload, Mapping):
        raise ValueError("presence voice reactivity payload must be a mapping")
    data = dict(payload)
    if set(data) != PRESENCE_VOICE_REACTIVITY_PAYLOAD_FIELDS:
        raise ValueError("presence voice reactivity payload fields are invalid")
    if data["schema_version"] != PRESENCE_VOICE_REACTIVITY_SCHEMA_VERSION:
        raise ValueError("presence voice reactivity schema version is invalid")
    data["utterance_id"] = validate_utterance_id(data["utterance_id"])
    replaced = data["replaced_utterance_id"]
    if replaced is not None:
        data["replaced_utterance_id"] = validate_utterance_id(replaced)
        if data["replaced_utterance_id"] == data["utterance_id"]:
            raise ValueError("replacement identifier must differ")
    sequence = data["output_sequence"]
    if isinstance(sequence, bool) or not isinstance(sequence, int) or not 0 <= sequence <= MAX_SEQUENCE:
        raise ValueError("presence voice reactivity output sequence is invalid")
    try:
        source = ReactivitySource(data["source"])
        quality = ReactivityQualityProfile(data["quality_profile"])
        phase = ReactivityPhase(data["phase"])
    except (TypeError, ValueError):
        raise ValueError("presence voice reactivity enum is invalid") from None
    amplitude = data["amplitude"]
    timestamp = data["monotonic_timestamp"]
    for name, number, minimum, maximum in (
        ("amplitude", amplitude, 0.0, 1.0),
        ("monotonic_timestamp", timestamp, 0.0, float("inf")),
    ):
        if isinstance(number, bool) or not isinstance(number, (int, float)):
            raise ValueError(f"presence voice reactivity {name} is invalid")
        number = float(number)
        if not math.isfinite(number) or not minimum <= number <= maximum:
            raise ValueError(f"presence voice reactivity {name} is invalid")
        data[name] = number
    bands = data["frequency_bands"]
    if not isinstance(bands, (list, tuple)) or len(bands) > MAX_BANDS_HARD_LIMIT:
        raise ValueError("presence voice reactivity bands are invalid")
    normalized_bands: list[float] = []
    for band in bands:
        if isinstance(band, bool) or not isinstance(band, (int, float)):
            raise ValueError("presence voice reactivity band is invalid")
        band = float(band)
        if not math.isfinite(band) or not 0.0 <= band <= 1.0:
            raise ValueError("presence voice reactivity band is invalid")
        normalized_bands.append(band)
    data["frequency_bands"] = normalized_bands
    for name in ("speaking", "terminal", "synthetic"):
        if not isinstance(data[name], bool):
            raise ValueError(f"presence voice reactivity {name} is invalid")
    reason = data["terminal_reason"]
    if reason is not None:
        try:
            data["terminal_reason"] = TerminalReason(reason).value
        except (TypeError, ValueError):
            raise ValueError("presence voice reactivity terminal reason is invalid") from None
    if data["terminal"] != (data["terminal_reason"] is not None):
        raise ValueError("presence voice reactivity terminal fields conflict")
    if data["terminal"] and (data["speaking"] or data["amplitude"] != 0.0):
        raise ValueError("presence voice reactivity terminal must be released")
    if data["synthetic"] != (source is ReactivitySource.LIFECYCLE_SYNTHETIC):
        raise ValueError("presence voice reactivity synthetic source mismatch")
    if source in {ReactivitySource.LIFECYCLE_SYNTHETIC, ReactivitySource.STATIC, ReactivitySource.DISABLED} and normalized_bands:
        raise ValueError("presence voice reactivity source cannot carry bands")
    if source is ReactivitySource.DISABLED and (
        data["amplitude"] != 0.0 or data["speaking"] or normalized_bands
    ):
        raise ValueError("presence voice reactivity disabled frame is not zero")
    if phase in {ReactivityPhase.IDLE, ReactivityPhase.TERMINAL, ReactivityPhase.DISABLED} and data["speaking"]:
        raise ValueError("presence voice reactivity speaking phase conflicts")
    if data["terminal"] and phase is not ReactivityPhase.TERMINAL:
        raise ValueError("presence voice reactivity terminal phase is invalid")
    publication_reason = data["publication_reason"]
    if publication_reason not in _VOICE_REACTIVITY_PUBLICATION_REASONS:
        raise ValueError("presence voice reactivity publication reason is invalid")
    if publication_reason == "TERMINAL" and not data["terminal"]:
        raise ValueError("presence voice reactivity terminal publication is invalid")
    if publication_reason == "SHUTDOWN" and data["terminal_reason"] != TerminalReason.SHUTDOWN.value:
        raise ValueError("presence voice reactivity shutdown publication is invalid")
    data["source"] = source.value
    data["quality_profile"] = quality.value
    data["phase"] = phase.value
    return deepcopy(data)


def validate_cancellation_event_payload(
    event_type: str | RuntimeEventType,
    payload: Mapping[str, Any],
) -> dict[str, Any]:
    """Validate the fixed, content-free cancellation event allow-list."""

    value = event_type.value if isinstance(event_type, RuntimeEventType) else event_type
    if value not in CANCELLATION_EVENT_TYPES:
        raise ValueError("unsupported cancellation event type")
    if not isinstance(payload, Mapping):
        raise ValueError("cancellation event payload must be a mapping")
    data = dict(payload)
    required = CANCELLATION_EVENT_PAYLOAD_FIELDS - {"target_category"}
    if not required.issubset(data) or set(data) - CANCELLATION_EVENT_PAYLOAD_FIELDS:
        raise ValueError("cancellation event payload fields are invalid")
    if data["schema_version"] != CANCELLATION_EVENT_SCHEMA_VERSION:
        raise ValueError("unsupported cancellation event schema version")
    for name, limit in (("event_id", 128), ("public_reference", 48)):
        item = data[name]
        if not isinstance(item, str) or len(item) > limit or _SAFE_CANCELLATION_TOKEN.fullmatch(item) is None:
            raise ValueError(f"invalid cancellation event {name}")
    enum_fields = (
        ("action", CancellationAction),
        ("scope", CancellationScope),
        ("state", CancellationState),
        ("reason_code", CancellationResultReasonCode),
    )
    for name, enum_type in enum_fields:
        try:
            enum_type(data[name])
        except (TypeError, ValueError):
            raise ValueError(f"invalid cancellation event {name}") from None
    target_count = data["target_count"]
    if isinstance(target_count, bool) or not isinstance(target_count, int) or not 0 <= target_count <= MAX_CANCELLATION_EVENT_TARGETS:
        raise ValueError("invalid cancellation event target_count")
    sequence = data["transition_sequence"]
    if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence <= 0:
        raise ValueError("invalid cancellation event transition_sequence")
    for name in ("signal_delivered", "acknowledged", "effect_observed"):
        if not isinstance(data[name], bool):
            raise ValueError(f"invalid cancellation event {name}")
    diagnostics = data["diagnostic_codes"]
    if not isinstance(diagnostics, (list, tuple)) or len(diagnostics) > MAX_CANCELLATION_EVENT_DIAGNOSTICS:
        raise ValueError("invalid cancellation event diagnostic_codes")
    try:
        normalized_diagnostics = tuple(CancellationDiagnosticCode(item).value for item in diagnostics)
    except (TypeError, ValueError):
        raise ValueError("invalid cancellation event diagnostic_codes") from None
    if len(set(normalized_diagnostics)) != len(normalized_diagnostics):
        raise ValueError("duplicate cancellation event diagnostic_codes")
    if data["source_class"] not in _CANCELLATION_SOURCE_CLASSES:
        raise ValueError("invalid cancellation event source_class")
    category = data.get("target_category")
    if category is not None and category not in _CANCELLATION_TARGET_CATEGORIES:
        raise ValueError("invalid cancellation event target_category")
    timestamp = data["timestamp"]
    if not isinstance(timestamp, str) or len(timestamp) > 40:
        raise ValueError("invalid cancellation event timestamp")
    try:
        parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("invalid cancellation event timestamp") from None
    if parsed.tzinfo is None or parsed.utcoffset() != timezone.utc.utcoffset(parsed):
        raise ValueError("invalid cancellation event timestamp")
    return deepcopy(data)


@dataclass(frozen=True)
class RuntimeEvent:
    """A JSON-friendly runtime fact; it grants no authority to take action."""

    event_id: str
    event_type: str | RuntimeEventType
    timestamp: datetime
    source: str
    payload: dict[str, Any] = field(default_factory=dict)
    priority: int = 0
    sequence_number: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.event_id, str) or not self.event_id.strip():
            raise ValueError("event_id must be a non-empty string")
        event_type = self.event_type.value if isinstance(self.event_type, RuntimeEventType) else self.event_type
        if not isinstance(event_type, str) or not event_type.strip():
            raise ValueError("event_type must be a non-empty string")
        object.__setattr__(self, "event_type", event_type.strip())
        if not isinstance(self.timestamp, datetime):
            raise ValueError("timestamp must be a datetime")
        timestamp = self.timestamp.replace(tzinfo=timezone.utc) if self.timestamp.tzinfo is None else self.timestamp.astimezone(timezone.utc)
        object.__setattr__(self, "timestamp", timestamp)
        if not isinstance(self.source, str) or not self.source.strip():
            raise ValueError("source must be a non-empty string")
        if not isinstance(self.payload, Mapping):
            raise ValueError("payload must be a mapping")
        object.__setattr__(self, "payload", deepcopy(dict(self.payload)))
        for name in ("priority", "sequence_number"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} must be a non-negative integer")

    @classmethod
    def create(
        cls,
        event_type: str | RuntimeEventType,
        source: str,
        payload: Mapping[str, Any] | None = None,
        *,
        priority: int = 0,
        event_id: str | None = None,
        timestamp: datetime | None = None,
    ) -> "RuntimeEvent":
        return cls(
            event_id=event_id or str(uuid4()),
            event_type=event_type,
            timestamp=timestamp or datetime.now(timezone.utc),
            source=source,
            payload=dict(payload or {}),
            priority=priority,
        )

    def with_sequence(self, sequence_number: int) -> "RuntimeEvent":
        return replace(self, sequence_number=sequence_number)

    def to_dict(self) -> dict[str, Any]:
        value = asdict(self)
        value["timestamp"] = self.timestamp.isoformat()
        return value
