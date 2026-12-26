# SPDX-License-Identifier: MPL-2.0
"""JSON-safe contract for Gaming / Heavy Foreground policy recommendations.

This schema intentionally describes assistant-only recommendations.  It grants
no authority to inspect, inject into, or alter a foreground application.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class GamingPolicyMode(str, Enum):
    NORMAL = "NORMAL"
    GAMING = "GAMING"
    GPU_PRESSURE = "GPU_PRESSURE"
    HEAVY_FOREGROUND = "HEAVY_FOREGROUND"
    RECOVERY = "RECOVERY"


@dataclass(frozen=True)
class GamingRuntimePolicyDecision:
    """An advisory, assistant-scoped policy decision."""

    mode: GamingPolicyMode | str
    assistant_priority: str
    background_tasks: str
    maintenance: str
    tts: str
    vision: str
    browser: str
    preferred_model: str
    interactive_assistance: str
    recovery: str
    active: bool
    recovery_step: int = 0
    pause_tasks: list[dict[str, Any]] = field(default_factory=list)
    model_actions: list[dict[str, Any]] = field(default_factory=list)
    quality_caps: dict[str, str] = field(default_factory=dict)
    capability_settings: dict[str, Any] = field(default_factory=dict)
    safeguards: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    schema_version: str = "1.0"

    def __post_init__(self) -> None:
        object.__setattr__(self, "mode", self.mode if isinstance(self.mode, GamingPolicyMode) else GamingPolicyMode(str(self.mode).upper()))
        for name in ("assistant_priority", "background_tasks", "maintenance", "tts", "vision", "browser", "preferred_model", "interactive_assistance", "recovery"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a non-empty string")
        if not isinstance(self.active, bool) or isinstance(self.recovery_step, bool) or self.recovery_step < 0:
            raise ValueError("active must be boolean and recovery_step must be non-negative")
        for name in ("pause_tasks", "model_actions"):
            value = getattr(self, name)
            if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
                raise ValueError(f"{name} must be a list of objects")
        for name in ("quality_caps", "capability_settings"):
            if not isinstance(getattr(self, name), dict):
                raise ValueError(f"{name} must be an object")
        for name in ("safeguards", "reasons"):
            value = getattr(self, name)
            if not isinstance(value, list) or any(not isinstance(item, str) or not item for item in value):
                raise ValueError(f"{name} must be a list of non-empty strings")

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["mode"] = self.mode.value
        return data

    def to_json(self, *, indent: int | None = None) -> str:
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=True, sort_keys=True)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "GamingRuntimePolicyDecision":
        return cls(**data)
