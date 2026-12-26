# SPDX-License-Identifier: MPL-2.0
"""JSON-safe checkpoint metadata for cooperative task preemption."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from schemas.task_runtime_contract import (
    OwnedBrowserTab,
    OwnedFile,
    OwnedModel,
    OwnedProcess,
    TaskProgress,
    TaskRuntimeStatus,
    json_safe,
)


class CheckpointValidationError(ValueError):
    """Raised when checkpoint metadata is incomplete or inconsistent."""


class PreemptionStatus(str, Enum):
    PAUSE_REQUESTED = "PAUSE_REQUESTED"
    WAITING_FOR_SAFE_POINT = "WAITING_FOR_SAFE_POINT"
    SAFE_PAUSE_POINT = "SAFE_PAUSE_POINT"
    CHECKPOINT_CREATED = "CHECKPOINT_CREATED"
    RESOURCES_RELEASED = "RESOURCES_RELEASED"
    PAUSED = "PAUSED"
    RESUMED = "RESUMED"
    NOT_PAUSABLE = "NOT_PAUSABLE"
    TIMEOUT = "TIMEOUT"
    ESCALATION_RECOMMENDED = "ESCALATION_RECOMMENDED"
    INVALID_STATE = "INVALID_STATE"
    FAILED = "FAILED"


def _required(name: str, value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CheckpointValidationError(f"{name} must not be empty")
    return value.strip()


@dataclass(frozen=True)
class CheckpointMetadata:
    checkpoint_id: str
    task_id: str
    timestamp: datetime
    runtime_status: TaskRuntimeStatus
    progress: TaskProgress
    safe_pause_point: bool
    owned_processes: tuple[OwnedProcess, ...] = ()
    owned_files: tuple[OwnedFile, ...] = ()
    owned_browser_tabs: tuple[OwnedBrowserTab, ...] = ()
    owned_models: tuple[OwnedModel, ...] = ()
    released_resources: tuple[str, ...] = ()
    resume_metadata: dict[str, Any] = field(default_factory=dict)
    notes: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "checkpoint_id", _required("checkpoint_id", self.checkpoint_id))
        object.__setattr__(self, "task_id", _required("task_id", self.task_id))
        if not isinstance(self.timestamp, datetime):
            raise CheckpointValidationError("timestamp must be a datetime")
        timestamp = self.timestamp
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=timezone.utc)
        object.__setattr__(self, "timestamp", timestamp.astimezone(timezone.utc))
        object.__setattr__(self, "runtime_status", TaskRuntimeStatus(self.runtime_status))
        if not isinstance(self.progress, TaskProgress):
            raise CheckpointValidationError("progress must be TaskProgress")
        if not self.safe_pause_point:
            raise CheckpointValidationError("checkpoint requires an explicit safe pause point")
        json_safe(self.resume_metadata)

    def to_dict(self) -> dict[str, Any]:
        return json_safe(self)


@dataclass(frozen=True)
class PreemptionResult:
    task_id: str
    operation: str
    status: PreemptionStatus
    message: str
    checkpoint: CheckpointMetadata | None = None
    queue_notification: dict[str, Any] | None = None
    escalation_recommended: bool = False
    details: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "task_id", _required("task_id", self.task_id))
        object.__setattr__(self, "operation", _required("operation", self.operation))
        object.__setattr__(self, "status", PreemptionStatus(self.status))
        json_safe(self.details)

    @property
    def ok(self) -> bool:
        return self.status not in {
            PreemptionStatus.NOT_PAUSABLE,
            PreemptionStatus.TIMEOUT,
            PreemptionStatus.ESCALATION_RECOMMENDED,
            PreemptionStatus.INVALID_STATE,
            PreemptionStatus.FAILED,
        }

    def to_dict(self) -> dict[str, Any]:
        data = json_safe(self)
        data["ok"] = self.ok
        return data
