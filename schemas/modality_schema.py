# SPDX-License-Identifier: MPL-2.0
"""Typed, JSON-safe contracts for communication modality recommendations."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, is_dataclass
from enum import Enum
from typing import Any

from schemas.runtime_state_schema import RuntimeStateId

SCHEMA_VERSION = "1.0"


class CommunicationModality(str, Enum):
    FULL_VOICE = "FULL_VOICE"
    SHORT_VOICE = "SHORT_VOICE"
    TEXT_OVERLAY = "TEXT_OVERLAY"
    TEXT_PANEL = "TEXT_PANEL"
    NOTIFICATION = "NOTIFICATION"
    SILENT_UNTIL_COMPLETE = "SILENT_UNTIL_COMPLETE"
    ASK_USER = "ASK_USER"


class ForegroundActivityType(str, Enum):
    UNKNOWN = "UNKNOWN"
    NORMAL = "NORMAL"
    GAMING = "GAMING"
    CREATIVE_WORK = "CREATIVE_WORK"
    DEVELOPMENT = "DEVELOPMENT"
    MEDIA_PLAYBACK = "MEDIA_PLAYBACK"
    PRESENTATION = "PRESENTATION"
    PROTECTED_APPLICATION = "PROTECTED_APPLICATION"


class ResourcePressure(str, Enum):
    NONE = "NONE"
    LOW = "LOW"
    MODERATE = "MODERATE"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class ResponseUrgency(str, Enum):
    LOW = "LOW"
    NORMAL = "NORMAL"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class ResponseLength(str, Enum):
    SHORT = "SHORT"
    MEDIUM = "MEDIUM"
    LONG = "LONG"


class DecisionConfidence(str, Enum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


@dataclass(frozen=True)
class AccessibilityPreferences:
    """Communication accessibility needs; omitted preferences use safe defaults."""

    requires_spoken_output: bool = False
    prefers_spoken_output: bool = False
    requires_visual_output: bool = False
    prefers_visual_output: bool = False
    allow_notifications: bool = True

    def __post_init__(self) -> None:
        defaults = {"requires_spoken_output": False, "prefers_spoken_output": False, "requires_visual_output": False, "prefers_visual_output": False, "allow_notifications": True}
        for name, default in defaults.items():
            object.__setattr__(self, name, _bool(getattr(self, name), default))


@dataclass(frozen=True)
class ModalitySelectionRequest:
    """Normalized input to the deterministic communication modality selector."""

    voice_enabled: bool = True
    tts_enabled: bool = True
    text_only_mode: bool = False
    silent_mode: bool = False
    overlay_enabled: bool = False
    user_preferred_modality: CommunicationModality | str | None = None
    foreground_activity_type: ForegroundActivityType | str = ForegroundActivityType.UNKNOWN
    is_fullscreen: bool = False
    runtime_state: RuntimeStateId | str = RuntimeStateId.NORMAL
    resource_pressure: ResourcePressure | str = ResourcePressure.NONE
    response_urgency: ResponseUrgency | str = ResponseUrgency.NORMAL
    response_length: ResponseLength | str = ResponseLength.MEDIUM
    response_requires_user_action: bool = False
    response_is_security_related: bool = False
    response_is_permission_related: bool = False
    task_is_complete: bool = True
    accessibility_preferences: AccessibilityPreferences | dict[str, Any] | None = None
    estimated_tts_cost: float = 0.0
    automatic_modality_switch_allowed: bool = True

    def __post_init__(self) -> None:
        defaults = {"voice_enabled": True, "tts_enabled": True, "text_only_mode": False, "silent_mode": False, "overlay_enabled": False, "is_fullscreen": False, "response_requires_user_action": False, "response_is_security_related": False, "response_is_permission_related": False, "task_is_complete": True, "automatic_modality_switch_allowed": True}
        for name, default in defaults.items():
            object.__setattr__(self, name, _bool(getattr(self, name), default))
        object.__setattr__(self, "foreground_activity_type", _safe_enum(ForegroundActivityType, self.foreground_activity_type, ForegroundActivityType.UNKNOWN))
        object.__setattr__(self, "runtime_state", _safe_enum(RuntimeStateId, self.runtime_state, RuntimeStateId.NORMAL))
        object.__setattr__(self, "resource_pressure", _safe_enum(ResourcePressure, self.resource_pressure, ResourcePressure.NONE))
        object.__setattr__(self, "response_urgency", _safe_enum(ResponseUrgency, self.response_urgency, ResponseUrgency.NORMAL))
        object.__setattr__(self, "response_length", _safe_enum(ResponseLength, self.response_length, ResponseLength.MEDIUM))
        object.__setattr__(self, "user_preferred_modality", _optional_enum(CommunicationModality, self.user_preferred_modality))
        preferences = self.accessibility_preferences
        if isinstance(preferences, dict):
            preferences = AccessibilityPreferences(**{key: value for key, value in preferences.items() if key in AccessibilityPreferences.__dataclass_fields__})
        object.__setattr__(self, "accessibility_preferences", preferences if isinstance(preferences, AccessibilityPreferences) else AccessibilityPreferences())
        try:
            cost = max(0.0, float(self.estimated_tts_cost))
        except (TypeError, ValueError):
            cost = 0.0
        object.__setattr__(self, "estimated_tts_cost", cost)


@dataclass(frozen=True)
class ModalityDecision:
    """A recommendation only; consumers decide whether and how to communicate."""

    selected_modality: CommunicationModality
    confidence: DecisionConfidence
    reasons: list[str]
    user_explanation: str
    voice_output_allowed: bool
    visual_output_required: bool
    requires_user_action: bool
    keep_voice_models_unloaded: bool
    suggested_tts_length_limit: ResponseLength | None
    overlay_recommended: bool
    notification_recommended: bool
    reevaluate_on: list[str] = field(default_factory=list)
    fallback_modalities: list[CommunicationModality] = field(default_factory=list)
    overridden_user_preference: bool = False
    override_reason: str | None = None
    schema_version: str = SCHEMA_VERSION
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "selected_modality", _safe_enum(CommunicationModality, self.selected_modality, CommunicationModality.TEXT_PANEL))
        object.__setattr__(self, "confidence", _safe_enum(DecisionConfidence, self.confidence, DecisionConfidence.LOW))
        if not self.reasons or any(not isinstance(reason, str) or not reason for reason in self.reasons):
            raise ValueError("reasons must be a non-empty list of strings")
        if not isinstance(self.user_explanation, str) or not self.user_explanation.strip():
            raise ValueError("user_explanation must be a non-empty string")
        object.__setattr__(self, "suggested_tts_length_limit", _optional_enum(ResponseLength, self.suggested_tts_length_limit))
        object.__setattr__(self, "fallback_modalities", [_safe_enum(CommunicationModality, value, CommunicationModality.TEXT_PANEL) for value in self.fallback_modalities])

    def to_dict(self) -> dict[str, Any]:
        return _json_safe(asdict(self))

    def to_json(self, *, indent: int | None = None) -> str:
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=True)


def _safe_enum(enum_type: type[Enum], value: Any, default: Any) -> Any:
    if isinstance(value, enum_type):
        return value
    try:
        return enum_type(str(value).upper())
    except (TypeError, ValueError):
        return default


def _optional_enum(enum_type: type[Enum], value: Any) -> Any:
    if value is None:
        return None
    try:
        return _safe_enum(enum_type, value, None)
    except (TypeError, ValueError):
        return None


def _bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in {"true", "yes", "1"}:
        return True
    if isinstance(value, str) and value.strip().lower() in {"false", "no", "0"}:
        return False
    return default


def _json_safe(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value):
        return _json_safe(asdict(value))
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value
