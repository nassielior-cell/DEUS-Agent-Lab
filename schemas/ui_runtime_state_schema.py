# SPDX-License-Identifier: MPL-2.0
"""Read-only, JSON-safe point-in-time state contract for a future desktop UI."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields, is_dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from schemas.cancellation_contract import CancellationState
from schemas.hardware_profile_schema import CapabilityTier, PowerSource
from schemas.runtime_feedback_schema import CancellationFeedbackCategory
from schemas.runtime_state_schema import RuntimeStateId


SCHEMA_VERSION = "1.0"
MAX_UI_CANCELLATION_STATUSES = 32
_SAFE_CANCELLATION_MESSAGES = frozenset(
    {
        "Speech stopped.",
        "Workflow cancelled.",
        "Action cancelled.",
        "Speech stop request received.",
        "Cancellation request received.",
        "Speech stop requested.",
        "Cancellation requested.",
        "Pause requested.",
        "Pause completed.",
        "Resume requested.",
        "Resume completed.",
        "Nothing is speaking.",
        "Nothing active.",
        "The action had already completed.",
        "This cancellation is unsupported.",
        "Cancellation was rejected.",
        "Cancellation timed out.",
        "Cancellation was only partially completed.",
        "Cancellation failed.",
    }
)


@dataclass(frozen=True)
class UiHardwareSummary:
    capability_tier: CapabilityTier | str | None = None
    cpu_summary: str | None = None
    total_ram_mb: float | None = None
    available_ram_mb: float | None = None
    gpu_summary: str | None = None
    total_vram_mb: float | None = None
    available_vram_mb: float | None = None
    power_source: PowerSource | str | None = None
    battery_percent: float | None = None


@dataclass(frozen=True)
class UiCapabilityHeadroom:
    hardware_capability_score: float | None = None
    current_headroom_score: float | None = None
    estimated_concurrency: int | None = None
    enabled_feature_costs: dict[str, float] = field(default_factory=dict)
    recommendations: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class UiRuntimeStateSummary:
    primary_state: RuntimeStateId | str | None = None
    concurrent_pressure_states: list[RuntimeStateId | str] = field(default_factory=list)
    confidence: float | None = None
    reasons: list[str] = field(default_factory=list)
    safety_margins: dict[str, float | None] = field(default_factory=dict)
    next_evaluation_at: str | None = None


@dataclass(frozen=True)
class UiResourceSummary:
    cpu_usage_percent: float | None = None
    ram_usage_percent: float | None = None
    available_ram_mb: float | None = None
    gpu_usage_percent: float | None = None
    vram_usage_percent: float | None = None
    assistant_cpu_percent: float | None = None
    assistant_ram_mb: float | None = None
    active_worker_count: int | None = None
    current_budget_summary: str | None = None


@dataclass(frozen=True)
class UiTaskSummary:
    task_id: str
    display_name: str
    runtime_status: str
    priority: str | None = None
    progress_percent: float | None = None
    quality_state: str | None = None
    can_pause: bool = False
    can_resume: bool = False


@dataclass(frozen=True)
class UiVoiceState:
    voice_enabled: bool = False
    canonical_addressing_required: bool = True
    canonical_address: str = "DEUS"
    continuous_listening: bool = False
    speech_recognition_state: str | None = None
    tts_state: str | None = None
    current_quality: str | None = None
    loaded_model_summary: str | None = None
    text_only_mode: bool = True


@dataclass(frozen=True)
class UiVisionState:
    enabled: bool = False
    current_mode: str | None = None
    current_quality: str | None = None
    paused: bool = False
    model_loaded: bool = False
    activity_summary: str | None = None


@dataclass(frozen=True)
class UiModelSummary:
    display_name: str
    purpose: str
    size_tier: str | None = None
    backend: str | None = None
    active_reference_count: int | None = None
    lifecycle_status: str | None = None
    last_used_summary: str | None = None


@dataclass(frozen=True)
class UiCommunicationState:
    current_modality: str | None = None
    reason: str | None = None
    overlay_enabled: bool = False
    voice_active: bool = False
    text_active: bool = True
    silent_mode: bool = False


@dataclass(frozen=True)
class UiPermissionsSecuritySummary:
    permission_categories: dict[str, str] = field(default_factory=dict)
    confirmation_requirements: dict[str, str] = field(default_factory=dict)
    download_confirmation_policy: str | None = None
    delete_confirmation_policy: str | None = None
    cloud_permission_state: str | None = None
    local_only_mode: bool = True
    security_phrase_configured: bool = False


@dataclass(frozen=True, slots=True)
class UiCancellationStatus:
    """Display-only cancellation status with a public reference only."""

    public_reference: str
    category: str
    state: str
    message: str
    terminal: bool
    updated_at: str

    def __post_init__(self) -> None:
        values = {
            "public_reference": (self.public_reference, 48),
            "category": (self.category, 40),
            "state": (self.state, 40),
            "message": (self.message, 160),
            "updated_at": (self.updated_at, 40),
        }
        for name, (value, limit) in values.items():
            if not isinstance(value, str) or not value or len(value) > limit:
                raise ValueError(f"invalid cancellation status {name}")
        if (
            not self.public_reference.isascii()
            or not self.public_reference[0].isalnum()
            or not all(character.isalnum() or character in "_:-" for character in self.public_reference)
        ):
            raise ValueError("invalid cancellation status public_reference")
        try:
            CancellationFeedbackCategory(self.category)
            CancellationState(self.state)
        except ValueError:
            raise ValueError("invalid cancellation status category or state") from None
        if self.message not in _SAFE_CANCELLATION_MESSAGES:
            raise ValueError("invalid cancellation status message")
        try:
            updated = datetime.fromisoformat(self.updated_at.replace("Z", "+00:00"))
        except ValueError:
            raise ValueError("invalid cancellation status updated_at") from None
        if updated.tzinfo is None or updated.utcoffset() != timezone.utc.utcoffset(updated):
            raise ValueError("invalid cancellation status updated_at")
        if not isinstance(self.terminal, bool):
            raise ValueError("invalid cancellation status terminal flag")


@dataclass(frozen=True)
class UiRuntimeStateSnapshot:
    """A display-safe state snapshot; it never accepts commands from a UI."""

    schema_version: str = SCHEMA_VERSION
    generated_at: str = ""
    snapshot_id: str | None = None
    is_stale: bool = False
    freshness_seconds: float | None = None
    warnings: list[str] = field(default_factory=list)
    hardware: UiHardwareSummary = field(default_factory=UiHardwareSummary)
    capability_headroom: UiCapabilityHeadroom = field(default_factory=UiCapabilityHeadroom)
    runtime_state: UiRuntimeStateSummary = field(default_factory=UiRuntimeStateSummary)
    resources: UiResourceSummary = field(default_factory=UiResourceSummary)
    active_tasks: list[UiTaskSummary] = field(default_factory=list)
    queued_tasks: list[UiTaskSummary] = field(default_factory=list)
    paused_tasks: list[UiTaskSummary] = field(default_factory=list)
    voice: UiVoiceState = field(default_factory=UiVoiceState)
    vision: UiVisionState = field(default_factory=UiVisionState)
    models: list[UiModelSummary] = field(default_factory=list)
    communication: UiCommunicationState = field(default_factory=UiCommunicationState)
    settings_summary: dict[str, Any] = field(default_factory=dict)
    permissions_security: UiPermissionsSecuritySummary = field(default_factory=UiPermissionsSecuritySummary)
    cancellation_statuses: list[UiCancellationStatus] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.schema_version != SCHEMA_VERSION:
            raise ValueError("unsupported schema_version")
        if not isinstance(self.generated_at, str) or not self.generated_at.strip():
            raise ValueError("generated_at is required")
        if not isinstance(self.is_stale, bool):
            raise ValueError("is_stale must be a boolean")
        for name, kind in (("hardware", UiHardwareSummary), ("capability_headroom", UiCapabilityHeadroom), ("runtime_state", UiRuntimeStateSummary), ("resources", UiResourceSummary), ("voice", UiVoiceState), ("vision", UiVisionState), ("communication", UiCommunicationState), ("permissions_security", UiPermissionsSecuritySummary)):
            value = getattr(self, name)
            if isinstance(value, dict): object.__setattr__(self, name, kind(**value))
            elif not isinstance(value, kind): raise ValueError(f"invalid {name}")
        for name in ("active_tasks", "queued_tasks", "paused_tasks"):
            value = getattr(self, name)
            if not isinstance(value, list): raise ValueError(f"{name} must be a list")
            object.__setattr__(self, name, [item if isinstance(item, UiTaskSummary) else UiTaskSummary(**item) for item in value])
        if not isinstance(self.models, list): raise ValueError("models must be a list")
        object.__setattr__(self, "models", [item if isinstance(item, UiModelSummary) else UiModelSummary(**item) for item in self.models])
        if not isinstance(self.cancellation_statuses, list) or len(self.cancellation_statuses) > MAX_UI_CANCELLATION_STATUSES:
            raise ValueError("cancellation_statuses must be a bounded list")
        object.__setattr__(
            self,
            "cancellation_statuses",
            [
                item if isinstance(item, UiCancellationStatus) else UiCancellationStatus(**item)
                for item in self.cancellation_statuses
            ],
        )
        for forbidden in ("security_phrase", "security_phrases", "derived_hash", "password", "token", "api_key", "secret"):
            if forbidden in self.settings_summary:
                raise ValueError("settings_summary contains a private field")

    def to_dict(self) -> dict[str, Any]:
        return _json_safe(asdict(self))

    def to_json(self, *, indent: int | None = None) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=True, indent=indent)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "UiRuntimeStateSnapshot":
        if not isinstance(data, dict):
            raise ValueError("UI runtime state snapshot must be an object")
        known = {item.name for item in fields(cls)}
        return cls(**{key: value for key, value in data.items() if key in known})


def _json_safe(value: Any) -> Any:
    if isinstance(value, Enum): return value.value
    if is_dataclass(value): return _json_safe(asdict(value))
    if isinstance(value, dict): return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, list): return [_json_safe(item) for item in value]
    return value
