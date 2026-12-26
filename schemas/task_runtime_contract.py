# SPDX-License-Identifier: MPL-2.0
"""Typed, JSON-safe metadata for cooperative task runtime control."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, is_dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from schemas.priority_schema import PriorityClass


class RuntimeContractValidationError(ValueError):
    pass


class TaskRuntimeStatus(str, Enum):
    CREATED = "CREATED"; QUEUED = "QUEUED"; ADMITTED = "ADMITTED"; STARTING = "STARTING"
    RUNNING = "RUNNING"; PAUSE_REQUESTED = "PAUSE_REQUESTED"; WAITING_FOR_SAFE_POINT = "WAITING_FOR_SAFE_POINT"
    CHECKPOINTING = "CHECKPOINTING"; PAUSED = "PAUSED"; RESUMING = "RESUMING"
    DEGRADING = "DEGRADING"; DEGRADED = "DEGRADED"; CANCELLATION_REQUESTED = "CANCELLATION_REQUESTED"
    CANCELLING = "CANCELLING"; COMPLETED = "COMPLETED"; FAILED = "FAILED"; CANCELLED = "CANCELLED"
    SHUTTING_DOWN = "SHUTTING_DOWN"; SHUTDOWN = "SHUTDOWN"; UNRESPONSIVE = "UNRESPONSIVE"


TERMINAL_STATUSES = frozenset({TaskRuntimeStatus.COMPLETED, TaskRuntimeStatus.FAILED, TaskRuntimeStatus.CANCELLED, TaskRuntimeStatus.SHUTDOWN})


class RuntimeCommand(str, Enum):
    REQUEST_PAUSE = "request_pause"; PAUSE = "pause"; CHECKPOINT = "checkpoint"; RESUME = "resume"
    DEGRADE = "degrade"; CANCEL = "cancel"; SHUTDOWN = "shutdown"


class RuntimeCommandResultStatus(str, Enum):
    ACCEPTED = "ACCEPTED"; REJECTED = "REJECTED"; UNSUPPORTED = "UNSUPPORTED"; DEFERRED = "DEFERRED"
    ALREADY_IN_STATE = "ALREADY_IN_STATE"; INVALID_STATE = "INVALID_STATE"; WAITING_FOR_SAFE_POINT = "WAITING_FOR_SAFE_POINT"
    COMPLETED = "COMPLETED"; FAILED = "FAILED"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _dt(name: str, value: datetime | None) -> datetime | None:
    if value is None: return None
    if not isinstance(value, datetime): raise RuntimeContractValidationError(f"{name} must be a datetime")
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _required(name: str, value: str) -> str:
    if not isinstance(value, str) or not value.strip(): raise RuntimeContractValidationError(f"{name} must not be empty")
    return value.strip()


def json_safe(value: Any) -> Any:
    if isinstance(value, Enum): return value.value
    if isinstance(value, datetime): return value.isoformat()
    if is_dataclass(value): return json_safe(asdict(value))
    if hasattr(value, "to_dict") and callable(value.to_dict): return json_safe(value.to_dict())
    if isinstance(value, dict): return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)): return [json_safe(v) for v in value]
    if value is None or isinstance(value, (str, int, float, bool)): return value
    raise RuntimeContractValidationError(f"value of type {type(value).__name__} is not JSON-compatible")


@dataclass(frozen=True)
class RuntimeCapabilities:
    pausable: bool = False; resumable: bool = False; checkpointable: bool = False
    degradable: bool = False; cancelable: bool = False; shutdownable: bool = False


@dataclass(frozen=True)
class TaskProgress:
    percentage: float | None = None
    current_step: str | None = None
    completed_steps: int = 0
    total_steps: int | None = None
    summary: str = ""
    updated_at: datetime = field(default_factory=utc_now)
    def __post_init__(self) -> None:
        if self.percentage is not None and (isinstance(self.percentage, bool) or not 0 <= self.percentage <= 100): raise RuntimeContractValidationError("percentage must be between 0 and 100")
        if isinstance(self.completed_steps, bool) or self.completed_steps < 0: raise RuntimeContractValidationError("completed_steps must be non-negative")
        if self.total_steps is not None and (isinstance(self.total_steps, bool) or self.total_steps < 0): raise RuntimeContractValidationError("total_steps must be non-negative")
        if self.total_steps is not None and self.completed_steps > self.total_steps: raise RuntimeContractValidationError("completed_steps cannot exceed total_steps")
        object.__setattr__(self, "updated_at", _dt("updated_at", self.updated_at))


@dataclass(frozen=True)
class TaskHeartbeat:
    last_heartbeat: datetime | None = None
    sequence: int | None = None
    health: str | None = None
    def __post_init__(self) -> None:
        object.__setattr__(self, "last_heartbeat", _dt("last_heartbeat", self.last_heartbeat))
        if self.sequence is not None and (isinstance(self.sequence, bool) or self.sequence < 0): raise RuntimeContractValidationError("heartbeat sequence must be non-negative")


@dataclass(frozen=True)
class TaskCheckpointReference:
    checkpoint_id: str; task_id: str; created_at: datetime; checkpoint_type: str; location: str
    resumable: bool; safe_to_release_resources: bool; metadata: dict[str, Any] = field(default_factory=dict)
    def __post_init__(self) -> None:
        for name in ("checkpoint_id", "task_id", "checkpoint_type", "location"): object.__setattr__(self, name, _required(name, getattr(self, name)))
        object.__setattr__(self, "created_at", _dt("created_at", self.created_at)); json_safe(self.metadata)


@dataclass(frozen=True)
class OwnedProcess:
    process_id: int; process_name: str = ""; ownership_verified: bool = False; created_by_task: bool = False; start_time: datetime | None = None
    def __post_init__(self) -> None:
        if isinstance(self.process_id, bool) or not isinstance(self.process_id, int) or self.process_id <= 0: raise RuntimeContractValidationError("process_id must be a positive integer")
        object.__setattr__(self, "start_time", _dt("start_time", self.start_time))
@dataclass(frozen=True)
class OwnedFile:
    path: str; ownership_type: str = "UNKNOWN"; temporary: bool = False; safe_to_release: bool = False; created_by_task: bool = False; user_owned: bool = True
    def __post_init__(self) -> None: object.__setattr__(self, "path", _required("path", self.path))
@dataclass(frozen=True)
class OwnedBrowserTab:
    tab_id: str; browser_session_id: str = ""; created_by_assistant: bool = False; user_owned: bool = True; ownership_verified: bool = False
    def __post_init__(self) -> None: object.__setattr__(self, "tab_id", _required("tab_id", self.tab_id))
@dataclass(frozen=True)
class OwnedModel:
    model_id: str; backend: str = ""; reference_acquired_by_task: bool = False; ownership: str = "SHARED"; ownership_verified: bool = False
    def __post_init__(self) -> None: object.__setattr__(self, "model_id", _required("model_id", self.model_id))


@dataclass(frozen=True)
class TaskResourceOwnership:
    owned_processes: tuple[OwnedProcess, ...] = (); owned_files: tuple[OwnedFile, ...] = ()
    owned_browser_tabs: tuple[OwnedBrowserTab, ...] = (); owned_models: tuple[OwnedModel, ...] = ()


@dataclass(frozen=True)
class TaskRuntimeSnapshot:
    task_id: str
    runtime_status: TaskRuntimeStatus = TaskRuntimeStatus.CREATED
    priority: PriorityClass = PriorityClass.BACKGROUND_TASK
    resource_profile: Any = None
    progress: TaskProgress = field(default_factory=TaskProgress)
    current_checkpoint: TaskCheckpointReference | None = None
    capabilities: RuntimeCapabilities = field(default_factory=RuntimeCapabilities)
    safe_pause_point: bool = False
    heartbeat: TaskHeartbeat = field(default_factory=TaskHeartbeat)
    ownership: TaskResourceOwnership = field(default_factory=TaskResourceOwnership)
    degradation: dict[str, Any] | None = None
    def __post_init__(self) -> None:
        object.__setattr__(self, "task_id", _required("task_id", self.task_id))
        object.__setattr__(self, "runtime_status", TaskRuntimeStatus(self.runtime_status)); object.__setattr__(self, "priority", PriorityClass(self.priority))
        if self.current_checkpoint and self.current_checkpoint.task_id != self.task_id: raise RuntimeContractValidationError("checkpoint task_id does not match snapshot task_id")
    @property
    def last_heartbeat(self) -> datetime | None: return self.heartbeat.last_heartbeat
    @property
    def pausable(self) -> bool: return self.capabilities.pausable
    @property
    def resumable(self) -> bool: return self.capabilities.resumable
    @property
    def degradable(self) -> bool: return self.capabilities.degradable
    @property
    def cancelable(self) -> bool: return self.capabilities.cancelable
    @property
    def owned_processes(self) -> tuple[OwnedProcess, ...]: return self.ownership.owned_processes
    @property
    def owned_files(self) -> tuple[OwnedFile, ...]: return self.ownership.owned_files
    @property
    def owned_browser_tabs(self) -> tuple[OwnedBrowserTab, ...]: return self.ownership.owned_browser_tabs
    @property
    def owned_models(self) -> tuple[OwnedModel, ...]: return self.ownership.owned_models
    def to_dict(self) -> dict[str, Any]:
        data = json_safe(self)
        data.update({
            "pausable": self.pausable, "resumable": self.resumable,
            "degradable": self.degradable, "cancelable": self.cancelable,
            "last_heartbeat": json_safe(self.last_heartbeat),
            "owned_processes": json_safe(self.owned_processes), "owned_files": json_safe(self.owned_files),
            "owned_browser_tabs": json_safe(self.owned_browser_tabs), "owned_models": json_safe(self.owned_models),
        })
        return data


@dataclass(frozen=True)
class RuntimeCommandRequest:
    task_id: str; command: RuntimeCommand; parameters: dict[str, Any] = field(default_factory=dict); requested_at: datetime = field(default_factory=utc_now)
    def __post_init__(self) -> None:
        object.__setattr__(self, "task_id", _required("task_id", self.task_id)); object.__setattr__(self, "command", RuntimeCommand(self.command)); object.__setattr__(self, "requested_at", _dt("requested_at", self.requested_at)); json_safe(self.parameters)
    def to_dict(self) -> dict[str, Any]: return json_safe(self)


@dataclass(frozen=True)
class RuntimeCommandResult:
    task_id: str; command: RuntimeCommand; status: RuntimeCommandResultStatus; message: str
    runtime_status: TaskRuntimeStatus; checkpoint: TaskCheckpointReference | None = None; details: dict[str, Any] = field(default_factory=dict); responded_at: datetime = field(default_factory=utc_now)
    def to_dict(self) -> dict[str, Any]: return json_safe(self)
