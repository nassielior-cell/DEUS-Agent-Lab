# SPDX-License-Identifier: MPL-2.0
"""Validated, JSON-friendly contracts for dynamic priority decisions.

Naive datetimes are interpreted as UTC.  The schema deliberately models a
calculation only; a priority decision is never permission to execute a task.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, is_dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any


SCHEMA_VERSION = "1.0"


class PriorityValidationError(ValueError):
    """Raised when priority input or output does not meet this schema."""


class PriorityClass(str, Enum):
    CRITICAL_SYSTEM = "CRITICAL_SYSTEM"
    SECURITY = "SECURITY"
    USER_INTERACTIVE = "USER_INTERACTIVE"
    FOREGROUND_TASK = "FOREGROUND_TASK"
    BACKGROUND_TASK = "BACKGROUND_TASK"
    MAINTENANCE = "MAINTENANCE"
    OPTIONAL = "OPTIONAL"


class PriorityChangeReason(str, Enum):
    BASE_PRIORITY = "BASE_PRIORITY"
    USER_WAITING = "USER_WAITING"
    USER_IMPORTANCE = "USER_IMPORTANCE"
    SECURITY_PROTECTION = "SECURITY_PROTECTION"
    DEPENDENCY_BLOCKING = "DEPENDENCY_BLOCKING"
    DEADLINE_APPROACHING = "DEADLINE_APPROACHING"
    TIMEOUT_EXPIRED = "TIMEOUT_EXPIRED"
    TASK_AGING = "TASK_AGING"
    STARVATION_PROTECTION = "STARVATION_PROTECTION"
    PAUSED_TOO_LONG = "PAUSED_TOO_LONG"
    GAMING_DEPRIORITIZATION = "GAMING_DEPRIORITIZATION"
    RESOURCE_PRESSURE = "RESOURCE_PRESSURE"
    HIGH_RESOURCE_COST = "HIGH_RESOURCE_COST"
    CRITICAL_SYSTEM_PROTECTION = "CRITICAL_SYSTEM_PROTECTION"
    MANUAL_OVERRIDE = "MANUAL_OVERRIDE"
    NO_CHANGE = "NO_CHANGE"


@dataclass(frozen=True)
class TaskPriorityInput:
    task_id: str
    base_priority: PriorityClass
    created_at: datetime
    current_priority: PriorityClass | None = None
    user_waiting: bool = False
    user_importance: int = 0
    runtime_state: str = "NORMAL"
    dependency_count: int = 0
    blocks_other_tasks: bool = False
    is_security_related: bool = False
    deadline_at: datetime | None = None
    timeout_at: datetime | None = None
    is_paused: bool = False
    paused_since: datetime | None = None
    estimated_cpu: float | None = None
    estimated_ram_mb: int | None = None
    estimated_gpu: float | None = None
    estimated_vram_mb: int | None = None
    pausable: bool = False
    permissions_approved: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.task_id, str) or not self.task_id.strip():
            raise PriorityValidationError("task_id must not be empty")
        object.__setattr__(self, "base_priority", _enum(PriorityClass, self.base_priority))
        if self.current_priority is not None:
            object.__setattr__(self, "current_priority", _enum(PriorityClass, self.current_priority))
        object.__setattr__(self, "created_at", _utc_datetime("created_at", self.created_at))
        for name in ("deadline_at", "timeout_at", "paused_since"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, _utc_datetime(name, value))
        if not isinstance(self.user_importance, int) or isinstance(self.user_importance, bool) or not 0 <= self.user_importance <= 100:
            raise PriorityValidationError("user_importance must be an integer between 0 and 100")
        if not isinstance(self.dependency_count, int) or isinstance(self.dependency_count, bool) or self.dependency_count < 0:
            raise PriorityValidationError("dependency_count must be a non-negative integer")
        if not isinstance(self.runtime_state, str):
            raise PriorityValidationError("runtime_state must be a string")
        object.__setattr__(self, "runtime_state", self.runtime_state.strip().upper() or "NORMAL")
        for name in ("estimated_cpu", "estimated_ram_mb", "estimated_gpu", "estimated_vram_mb"):
            value = getattr(self, name)
            if value is not None:
                if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
                    raise PriorityValidationError(f"{name} must be a non-negative number")
        if not isinstance(self.metadata, dict):
            raise PriorityValidationError("metadata must be a dictionary")


@dataclass(frozen=True)
class PriorityReason:
    code: PriorityChangeReason
    message: str
    score_delta: int = 0
    details: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "code", _enum(PriorityChangeReason, self.code))
        if not isinstance(self.message, str) or not self.message:
            raise PriorityValidationError("PriorityReason.message must not be empty")
        if not isinstance(self.score_delta, int) or isinstance(self.score_delta, bool):
            raise PriorityValidationError("PriorityReason.score_delta must be an integer")
        if not isinstance(self.details, dict):
            raise PriorityValidationError("PriorityReason.details must be a dictionary")


@dataclass(frozen=True)
class PriorityDecision:
    task_id: str
    base_priority: PriorityClass
    previous_priority: PriorityClass | None
    assigned_priority: PriorityClass
    numeric_score: int
    changed: bool
    reasons: list[PriorityReason]
    evaluated_at: datetime
    next_evaluation_at: datetime
    starvation_protection_applied: bool
    permission_required: bool
    schema_version: str = SCHEMA_VERSION
    priority_does_not_grant_permission: bool = True

    def __post_init__(self) -> None:
        if not self.task_id:
            raise PriorityValidationError("task_id must not be empty")
        for name in ("base_priority", "assigned_priority"):
            object.__setattr__(self, name, _enum(PriorityClass, getattr(self, name)))
        if self.previous_priority is not None:
            object.__setattr__(self, "previous_priority", _enum(PriorityClass, self.previous_priority))
        object.__setattr__(self, "evaluated_at", _utc_datetime("evaluated_at", self.evaluated_at))
        object.__setattr__(self, "next_evaluation_at", _utc_datetime("next_evaluation_at", self.next_evaluation_at))

    def to_dict(self) -> dict[str, Any]:
        return _json_safe(asdict(self))


def _enum(enum_type: type[Enum], value: Any) -> Any:
    if isinstance(value, enum_type):
        return value
    try:
        return enum_type(str(value))
    except ValueError as exc:
        allowed = ", ".join(item.value for item in enum_type)
        raise PriorityValidationError(f"invalid {enum_type.__name__}: {value!r}; expected: {allowed}") from exc


def _utc_datetime(name: str, value: Any) -> datetime:
    if not isinstance(value, datetime):
        raise PriorityValidationError(f"{name} must be a datetime")
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _json_safe(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        return value.isoformat()
    if is_dataclass(value):
        return _json_safe(asdict(value))
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value
