# SPDX-License-Identifier: MPL-2.0
"""Strict, private contracts for deterministic presence voice reactivity.

This module accepts normalized control values only.  It deliberately contains no
audio data, user text, device information, filesystem paths, or integration
imports.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import math
import re
from typing import Callable


PRESENCE_VOICE_REACTIVITY_SCHEMA_VERSION = "1.0"
MAX_SEQUENCE = 2**63 - 1
MAX_BANDS_HARD_LIMIT = 64
MAX_UTTERANCE_ID_HARD_LIMIT = 128
MAX_DIAGNOSTIC_HISTORY_HARD_LIMIT = 256
MAX_UPDATE_RATE_HARD_LIMIT = 240
MAX_DURATION_SECONDS = 3600.0
_UTTERANCE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_:-]{0,127}$")


class ReactivityValidationError(ValueError):
    """A validation failure with a stable, bounded code only."""

    def __init__(self, code: str, field: str | None = None) -> None:
        self.code = code
        self.field = field
        super().__init__("presence voice reactivity validation failed: " + code + (" (" + field + ")" if field else ""))


class ReactivitySource(str, Enum):
    PCM = "PCM"
    CHUNK_ENERGY = "CHUNK_ENERGY"
    LIFECYCLE_SYNTHETIC = "LIFECYCLE_SYNTHETIC"
    STATIC = "STATIC"
    DISABLED = "DISABLED"


class ReactivityQualityProfile(str, Enum):
    FULL = "FULL"
    BALANCED = "BALANCED"
    LOW_CPU = "LOW_CPU"
    LIFECYCLE_ONLY = "LIFECYCLE_ONLY"
    DISABLED = "DISABLED"


class ReactivityPhase(str, Enum):
    IDLE = "IDLE"
    ATTACK = "ATTACK"
    ACTIVE = "ACTIVE"
    RELEASE = "RELEASE"
    SILENT = "SILENT"
    TERMINAL = "TERMINAL"
    DISABLED = "DISABLED"


class TerminalReason(str, Enum):
    COMPLETED = "COMPLETED"
    STOPPED = "STOPPED"
    CANCELLED = "CANCELLED"
    FAILED = "FAILED"
    REPLACED = "REPLACED"
    SHUTDOWN = "SHUTDOWN"
    RESET = "RESET"


class RejectionReason(str, Enum):
    NO_ACTIVE_UTTERANCE = "NO_ACTIVE_UTTERANCE"
    INVALID_UTTERANCE_ID = "INVALID_UTTERANCE_ID"
    UTTERANCE_MISMATCH = "UTTERANCE_MISMATCH"
    STALE_SEQUENCE = "STALE_SEQUENCE"
    DUPLICATE_SEQUENCE = "DUPLICATE_SEQUENCE"
    ALREADY_TERMINAL = "ALREADY_TERMINAL"
    INVALID_TIMESTAMP = "INVALID_TIMESTAMP"
    INVALID_AMPLITUDE = "INVALID_AMPLITUDE"
    INVALID_BANDS = "INVALID_BANDS"
    PROFILE_DISABLED = "PROFILE_DISABLED"
    PROCESSOR_CLOSED = "PROCESSOR_CLOSED"
    INVALID_SOURCE = "INVALID_SOURCE"
    INVALID_PROFILE = "INVALID_PROFILE"
    INVALID_TERMINAL_REASON = "INVALID_TERMINAL_REASON"
    OUTPUT_SEQUENCE_EXHAUSTED = "OUTPUT_SEQUENCE_EXHAUSTED"


class OperationStatus(str, Enum):
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    NO_OP = "NO_OP"


def _fail(code: str, field: str | None = None) -> None:
    raise ReactivityValidationError(code, field)


def _enum(field: str, enum_type: type[Enum] | tuple[type[Enum], ...], value: object) -> Enum:
    if isinstance(value, enum_type):
        return value
    try:
        if isinstance(enum_type, tuple):
            for candidate in enum_type:
                try:
                    return candidate(value)
                except (TypeError, ValueError):
                    continue
            _fail("enum_value_invalid", field)
        return enum_type(value)
    except (TypeError, ValueError):
        _fail("enum_value_invalid", field)


def _finite(field: str, value: object, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        _fail("finite_number_required", field)
    number = float(value)
    if not math.isfinite(number) or number < minimum or number > maximum:
        _fail("number_out_of_range", field)
    return number


def _integer(field: str, value: object, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum or value > maximum:
        _fail("integer_out_of_range", field)
    return value


def validate_utterance_id(value: object, maximum_length: int = MAX_UTTERANCE_ID_HARD_LIMIT) -> str:
    """Return a bounded, non-sensitive utterance correlation identifier."""
    _integer("maximum_length", maximum_length, 1, MAX_UTTERANCE_ID_HARD_LIMIT)
    if not isinstance(value, str) or len(value) > maximum_length or _UTTERANCE_ID.fullmatch(value) is None:
        _fail("utterance_id_invalid", "utterance_id")
    return value


@dataclass(frozen=True)
class PresenceVoiceReactivityConfig:
    config_version: str = PRESENCE_VOICE_REACTIVITY_SCHEMA_VERSION
    attack_seconds: float = 0.12
    release_seconds: float = 0.20
    silence_threshold: float = 0.03
    silence_hold_seconds: float = 0.25
    max_frequency_bands: int = 8
    max_utterance_id_length: int = 64
    max_diagnostic_history: int = 16
    max_update_rate_hz: int = 30
    inactivity_reset_seconds: float | None = 30.0
    quality_profile: ReactivityQualityProfile | str = ReactivityQualityProfile.BALANCED

    def __post_init__(self) -> None:
        if self.config_version != PRESENCE_VOICE_REACTIVITY_SCHEMA_VERSION:
            _fail("config_version_invalid", "config_version")
        object.__setattr__(self, "attack_seconds", _finite("attack_seconds", self.attack_seconds, 0.0, MAX_DURATION_SECONDS))
        object.__setattr__(self, "release_seconds", _finite("release_seconds", self.release_seconds, 0.0, MAX_DURATION_SECONDS))
        object.__setattr__(self, "silence_threshold", _finite("silence_threshold", self.silence_threshold, 0.0, 1.0))
        object.__setattr__(self, "silence_hold_seconds", _finite("silence_hold_seconds", self.silence_hold_seconds, 0.0, MAX_DURATION_SECONDS))
        object.__setattr__(self, "max_frequency_bands", _integer("max_frequency_bands", self.max_frequency_bands, 0, MAX_BANDS_HARD_LIMIT))
        object.__setattr__(self, "max_utterance_id_length", _integer("max_utterance_id_length", self.max_utterance_id_length, 1, MAX_UTTERANCE_ID_HARD_LIMIT))
        object.__setattr__(self, "max_diagnostic_history", _integer("max_diagnostic_history", self.max_diagnostic_history, 0, MAX_DIAGNOSTIC_HISTORY_HARD_LIMIT))
        object.__setattr__(self, "max_update_rate_hz", _integer("max_update_rate_hz", self.max_update_rate_hz, 1, MAX_UPDATE_RATE_HARD_LIMIT))
        if self.inactivity_reset_seconds is not None:
            object.__setattr__(self, "inactivity_reset_seconds", _finite("inactivity_reset_seconds", self.inactivity_reset_seconds, 0.0, MAX_DURATION_SECONDS))
        object.__setattr__(self, "quality_profile", _enum("quality_profile", ReactivityQualityProfile, self.quality_profile))


@dataclass(frozen=True)
class ReactivityInputFrame:
    utterance_id: str
    sequence: int
    source: ReactivitySource | str
    timestamp: float
    amplitude: float | None = None
    frequency_bands: tuple[float, ...] | list[float] | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "utterance_id", validate_utterance_id(self.utterance_id))
        object.__setattr__(self, "sequence", _integer("sequence", self.sequence, 0, MAX_SEQUENCE))
        object.__setattr__(self, "source", _enum("source", ReactivitySource, self.source))
        object.__setattr__(self, "timestamp", _finite("timestamp", self.timestamp, 0.0, float("inf")))
        if self.amplitude is not None:
            object.__setattr__(self, "amplitude", _finite("amplitude", self.amplitude, 0.0, 1.0))
        if self.frequency_bands is not None:
            if not isinstance(self.frequency_bands, (tuple, list)) or len(self.frequency_bands) > MAX_BANDS_HARD_LIMIT:
                _fail("bands_invalid", "frequency_bands")
            object.__setattr__(self, "frequency_bands", tuple(_finite("frequency_bands", item, 0.0, 1.0) for item in self.frequency_bands))
        if self.source in {ReactivitySource.PCM, ReactivitySource.CHUNK_ENERGY} and self.amplitude is None:
            _fail("amplitude_required", "amplitude")
        if self.source is ReactivitySource.CHUNK_ENERGY and self.frequency_bands is not None:
            _fail("bands_not_supported", "frequency_bands")
        if self.source in {ReactivitySource.LIFECYCLE_SYNTHETIC, ReactivitySource.STATIC, ReactivitySource.DISABLED}:
            if self.frequency_bands is not None:
                _fail("bands_not_supported", "frequency_bands")
            if self.amplitude is not None:
                _fail("amplitude_not_supported", "amplitude")


@dataclass(frozen=True)
class ReactivityOutputFrame:
    utterance_id: str | None
    output_sequence: int
    source: ReactivitySource | str
    quality_profile: ReactivityQualityProfile | str
    phase: ReactivityPhase | str
    amplitude: float
    frequency_bands: tuple[float, ...] | list[float] | None
    speaking: bool
    terminal: bool
    terminal_reason: TerminalReason | str | None
    timestamp: float
    synthetic: bool

    def __post_init__(self) -> None:
        if self.utterance_id is not None:
            object.__setattr__(self, "utterance_id", validate_utterance_id(self.utterance_id))
        object.__setattr__(self, "output_sequence", _integer("output_sequence", self.output_sequence, 0, MAX_SEQUENCE))
        object.__setattr__(self, "source", _enum("source", ReactivitySource, self.source))
        object.__setattr__(self, "quality_profile", _enum("quality_profile", ReactivityQualityProfile, self.quality_profile))
        object.__setattr__(self, "phase", _enum("phase", ReactivityPhase, self.phase))
        object.__setattr__(self, "amplitude", _finite("amplitude", self.amplitude, 0.0, 1.0))
        object.__setattr__(self, "timestamp", _finite("timestamp", self.timestamp, 0.0, float("inf")))
        if not isinstance(self.speaking, bool) or not isinstance(self.terminal, bool) or not isinstance(self.synthetic, bool):
            _fail("boolean_required")
        if self.frequency_bands is None:
            object.__setattr__(self, "frequency_bands", ())
        elif not isinstance(self.frequency_bands, (tuple, list)) or len(self.frequency_bands) > MAX_BANDS_HARD_LIMIT:
            _fail("bands_invalid", "frequency_bands")
        else:
            object.__setattr__(self, "frequency_bands", tuple(_finite("frequency_bands", item, 0.0, 1.0) for item in self.frequency_bands))
        if self.terminal_reason is not None:
            object.__setattr__(self, "terminal_reason", _enum("terminal_reason", TerminalReason, self.terminal_reason))
        if self.synthetic != (self.source is ReactivitySource.LIFECYCLE_SYNTHETIC):
            _fail("synthetic_source_mismatch")
        if self.source in {ReactivitySource.LIFECYCLE_SYNTHETIC, ReactivitySource.STATIC, ReactivitySource.DISABLED} and self.frequency_bands:
            _fail("bands_not_supported", "frequency_bands")
        if self.source is ReactivitySource.DISABLED and (
            self.amplitude != 0.0 or self.speaking or self.frequency_bands or self.phase is not ReactivityPhase.DISABLED
        ):
            _fail("disabled_frame_not_zero")
        if self.phase is ReactivityPhase.DISABLED and self.source is not ReactivitySource.DISABLED:
            _fail("disabled_phase_source_mismatch")
        if self.terminal_reason is not None and not self.terminal:
            _fail("terminal_reason_without_terminal")
        if self.terminal and self.terminal_reason is None:
            _fail("terminal_reason_required")
        if self.terminal and self.speaking:
            _fail("terminal_speaking_conflict")
        if self.speaking and self.phase in {ReactivityPhase.IDLE, ReactivityPhase.TERMINAL, ReactivityPhase.DISABLED}:
            _fail("speaking_phase_conflict")
        if self.phase is ReactivityPhase.TERMINAL and not self.terminal:
            _fail("terminal_phase_without_terminal")
        if self.source is not ReactivitySource.DISABLED and self.utterance_id is None:
            _fail("active_source_identifier_required", "utterance_id")
        if self.speaking and self.utterance_id is None:
            _fail("speaking_identifier_required", "utterance_id")


@dataclass(frozen=True)
class ReactivityPriorTransition:
    """One bounded terminal fact emitted when an active utterance is replaced."""

    utterance_id: str
    terminal_reason: TerminalReason | str
    terminal: bool
    timestamp: float

    def __post_init__(self) -> None:
        object.__setattr__(self, "utterance_id", validate_utterance_id(self.utterance_id))
        object.__setattr__(self, "terminal_reason", _enum("terminal_reason", TerminalReason, self.terminal_reason))
        if self.terminal_reason is not TerminalReason.REPLACED:
            _fail("prior_transition_reason_invalid", "terminal_reason")
        if self.terminal is not True:
            _fail("prior_transition_terminal_required", "terminal")
        object.__setattr__(self, "timestamp", _finite("timestamp", self.timestamp, 0.0, float("inf")))


@dataclass(frozen=True)
class ReactivityDiagnostic:
    code: RejectionReason | TerminalReason
    timestamp: float

    def __post_init__(self) -> None:
        object.__setattr__(self, "code", _enum("code", (RejectionReason, TerminalReason), self.code))
        object.__setattr__(self, "timestamp", _finite("timestamp", self.timestamp, 0.0, float("inf")))


@dataclass(frozen=True)
class ReactivityResult:
    status: OperationStatus | str
    frame: ReactivityOutputFrame | None
    rejection_reason: RejectionReason | str | None = None
    diagnostics: tuple[ReactivityDiagnostic, ...] = ()
    prior_transition: ReactivityPriorTransition | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "status", _enum("status", OperationStatus, self.status))
        if self.frame is not None and not isinstance(self.frame, ReactivityOutputFrame):
            _fail("frame_invalid", "frame")
        if self.rejection_reason is not None:
            object.__setattr__(self, "rejection_reason", _enum("rejection_reason", RejectionReason, self.rejection_reason))
        if not isinstance(self.diagnostics, tuple) or not all(isinstance(item, ReactivityDiagnostic) for item in self.diagnostics):
            _fail("diagnostics_invalid", "diagnostics")
        if self.status is OperationStatus.REJECTED and self.rejection_reason is None:
            _fail("rejection_reason_required")
        if self.status is not OperationStatus.REJECTED and self.rejection_reason is not None:
            _fail("rejection_reason_unexpected")
        if self.frame is None and self.rejection_reason is not RejectionReason.OUTPUT_SEQUENCE_EXHAUSTED:
            _fail("frame_required", "frame")
        if self.prior_transition is not None:
            if not isinstance(self.prior_transition, ReactivityPriorTransition):
                _fail("prior_transition_invalid", "prior_transition")
            if self.status is not OperationStatus.ACCEPTED:
                _fail("prior_transition_status_invalid")

    @property
    def accepted(self) -> bool:
        return self.status is OperationStatus.ACCEPTED

    @property
    def rejected(self) -> bool:
        return self.status is OperationStatus.REJECTED

    @property
    def no_op(self) -> bool:
        return self.status is OperationStatus.NO_OP


MonotonicClock = Callable[[], float]


__all__ = [
    "MAX_BANDS_HARD_LIMIT", "MAX_DIAGNOSTIC_HISTORY_HARD_LIMIT", "MAX_SEQUENCE",
    "MAX_UPDATE_RATE_HARD_LIMIT", "MAX_UTTERANCE_ID_HARD_LIMIT", "MonotonicClock",
    "OperationStatus", "PRESENCE_VOICE_REACTIVITY_SCHEMA_VERSION", "PresenceVoiceReactivityConfig",
    "ReactivityDiagnostic", "ReactivityInputFrame", "ReactivityOutputFrame", "ReactivityPhase",
    "ReactivityPriorTransition",
    "ReactivityQualityProfile", "ReactivityResult", "ReactivitySource", "ReactivityValidationError",
    "RejectionReason", "TerminalReason", "validate_utterance_id",
]
