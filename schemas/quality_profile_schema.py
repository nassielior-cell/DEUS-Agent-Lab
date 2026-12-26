# SPDX-License-Identifier: MPL-2.0
"""JSON-safe contracts for Adaptive Quality Controller policy decisions."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, is_dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any

SCHEMA_VERSION = "1.0"


class QualityProfileValidationError(ValueError):
    """Raised when a quality profile is malformed."""


class QualityLevel(str, Enum):
    FULL = "FULL"
    BALANCED = "BALANCED"
    REDUCED = "REDUCED"
    MINIMAL = "MINIMAL"
    DISABLED = "DISABLED"


@dataclass(frozen=True)
class CapabilityQualityDecision:
    capability: str
    quality_level: QualityLevel
    settings: dict[str, Any] = field(default_factory=dict)
    reasons: list[str] = field(default_factory=list)
    constraints: list[str] = field(default_factory=list)
    previous_quality_level: QualityLevel | None = None
    changed: bool = False
    recoverable: bool = True
    source: str = "adaptive_quality_controller"

    def __post_init__(self) -> None:
        if not isinstance(self.capability, str) or not self.capability.strip():
            raise QualityProfileValidationError("capability must be a non-empty string")
        object.__setattr__(self, "capability", self.capability.strip())
        object.__setattr__(self, "quality_level", _quality(self.quality_level))
        if self.previous_quality_level is not None:
            object.__setattr__(self, "previous_quality_level", _quality(self.previous_quality_level))
        for name in ("settings",):
            if not isinstance(getattr(self, name), dict):
                raise QualityProfileValidationError(f"{name} must be a dictionary")
        for name in ("reasons", "constraints"):
            value = getattr(self, name)
            if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
                raise QualityProfileValidationError(f"{name} must be a list of strings")
        if not isinstance(self.changed, bool) or not isinstance(self.recoverable, bool):
            raise QualityProfileValidationError("changed and recoverable must be booleans")
        if not isinstance(self.source, str) or not self.source.strip():
            raise QualityProfileValidationError("source must be a non-empty string")

    def to_dict(self) -> dict[str, Any]:
        return _json_safe(asdict(self))

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CapabilityQualityDecision":
        if not isinstance(data, dict):
            raise QualityProfileValidationError("capability decision must be an object")
        return cls(**data)


@dataclass(frozen=True)
class AdaptiveQualityProfile:
    profile_id: str
    generated_at: datetime | str
    runtime_state: str
    admission_mode: str | None
    overall_quality_level: QualityLevel
    capabilities: dict[str, CapabilityQualityDecision]
    reasons: list[str] = field(default_factory=list)
    active_constraints: list[str] = field(default_factory=list)
    recovery_allowed: bool = True
    next_reevaluation_seconds: float = 10.0
    policy_version: str = SCHEMA_VERSION
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.profile_id, str) or not self.profile_id.strip():
            raise QualityProfileValidationError("profile_id must be a non-empty string")
        if isinstance(self.generated_at, str):
            try:
                parsed = datetime.fromisoformat(self.generated_at.replace("Z", "+00:00"))
            except ValueError as exc:
                raise QualityProfileValidationError("generated_at must be ISO-8601") from exc
        elif isinstance(self.generated_at, datetime):
            parsed = self.generated_at
        else:
            raise QualityProfileValidationError("generated_at must be a datetime or ISO string")
        object.__setattr__(self, "generated_at", parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc))
        if not isinstance(self.runtime_state, str) or not self.runtime_state.strip():
            raise QualityProfileValidationError("runtime_state must be a non-empty string")
        object.__setattr__(self, "runtime_state", self.runtime_state.strip().upper())
        if self.admission_mode is not None and not isinstance(self.admission_mode, str):
            raise QualityProfileValidationError("admission_mode must be a string or None")
        object.__setattr__(self, "overall_quality_level", _quality(self.overall_quality_level))
        if not isinstance(self.capabilities, dict) or not self.capabilities:
            raise QualityProfileValidationError("capabilities must be a non-empty dictionary")
        normalized = {str(key): value if isinstance(value, CapabilityQualityDecision) else CapabilityQualityDecision.from_dict(value)
                      for key, value in self.capabilities.items()}
        object.__setattr__(self, "capabilities", normalized)
        for name in ("reasons", "active_constraints"):
            value = getattr(self, name)
            if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
                raise QualityProfileValidationError(f"{name} must be a list of strings")
        if not isinstance(self.recovery_allowed, bool) or not isinstance(self.metadata, dict):
            raise QualityProfileValidationError("recovery_allowed must be boolean and metadata a dictionary")
        if float(self.next_reevaluation_seconds) <= 0:
            raise QualityProfileValidationError("next_reevaluation_seconds must be positive")
        object.__setattr__(self, "next_reevaluation_seconds", float(self.next_reevaluation_seconds))

    def to_dict(self) -> dict[str, Any]:
        return _json_safe(asdict(self))

    def to_json(self, *, indent: int | None = None) -> str:
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=True)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AdaptiveQualityProfile":
        if not isinstance(data, dict):
            raise QualityProfileValidationError("quality profile must be an object")
        return cls(**data)


def _quality(value: Any) -> QualityLevel:
    try:
        return value if isinstance(value, QualityLevel) else QualityLevel(str(value).upper())
    except ValueError as exc:
        raise QualityProfileValidationError(f"invalid quality level: {value!r}") from exc


def _json_safe(value: Any) -> Any:
    if isinstance(value, Enum): return value.value
    if isinstance(value, datetime): return value.isoformat()
    if is_dataclass(value): return _json_safe(asdict(value))
    if isinstance(value, dict): return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)): return [_json_safe(v) for v in value]
    return value
