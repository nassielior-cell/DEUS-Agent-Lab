# SPDX-License-Identifier: MPL-2.0
"""In-memory cooperative runtime control; contains no execution authority."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from threading import RLock
from typing import Any, Protocol, runtime_checkable

from schemas.task_runtime_contract import *


TRANSITIONS: dict[TaskRuntimeStatus, frozenset[TaskRuntimeStatus]] = {
    TaskRuntimeStatus.CREATED: frozenset({TaskRuntimeStatus.QUEUED}), TaskRuntimeStatus.QUEUED: frozenset({TaskRuntimeStatus.ADMITTED}),
    TaskRuntimeStatus.ADMITTED: frozenset({TaskRuntimeStatus.STARTING}), TaskRuntimeStatus.STARTING: frozenset({TaskRuntimeStatus.RUNNING, TaskRuntimeStatus.FAILED}),
    TaskRuntimeStatus.RUNNING: frozenset({TaskRuntimeStatus.PAUSE_REQUESTED, TaskRuntimeStatus.DEGRADING, TaskRuntimeStatus.CANCELLATION_REQUESTED, TaskRuntimeStatus.COMPLETED, TaskRuntimeStatus.FAILED, TaskRuntimeStatus.SHUTTING_DOWN}),
    TaskRuntimeStatus.PAUSE_REQUESTED: frozenset({TaskRuntimeStatus.WAITING_FOR_SAFE_POINT, TaskRuntimeStatus.CHECKPOINTING, TaskRuntimeStatus.PAUSED, TaskRuntimeStatus.CANCELLATION_REQUESTED}),
    TaskRuntimeStatus.WAITING_FOR_SAFE_POINT: frozenset({TaskRuntimeStatus.CHECKPOINTING, TaskRuntimeStatus.PAUSED, TaskRuntimeStatus.CANCELLATION_REQUESTED}),
    TaskRuntimeStatus.CHECKPOINTING: frozenset({TaskRuntimeStatus.PAUSED, TaskRuntimeStatus.FAILED, TaskRuntimeStatus.CANCELLATION_REQUESTED}), TaskRuntimeStatus.PAUSED: frozenset({TaskRuntimeStatus.RESUMING, TaskRuntimeStatus.CANCELLATION_REQUESTED, TaskRuntimeStatus.SHUTTING_DOWN}),
    TaskRuntimeStatus.RESUMING: frozenset({TaskRuntimeStatus.RUNNING, TaskRuntimeStatus.FAILED}), TaskRuntimeStatus.DEGRADING: frozenset({TaskRuntimeStatus.DEGRADED, TaskRuntimeStatus.FAILED}),
    TaskRuntimeStatus.DEGRADED: frozenset({TaskRuntimeStatus.RUNNING, TaskRuntimeStatus.DEGRADING, TaskRuntimeStatus.CANCELLATION_REQUESTED, TaskRuntimeStatus.COMPLETED, TaskRuntimeStatus.FAILED, TaskRuntimeStatus.SHUTTING_DOWN}),
    TaskRuntimeStatus.CANCELLATION_REQUESTED: frozenset({TaskRuntimeStatus.CANCELLING}), TaskRuntimeStatus.CANCELLING: frozenset({TaskRuntimeStatus.CANCELLED, TaskRuntimeStatus.FAILED}),
    TaskRuntimeStatus.SHUTTING_DOWN: frozenset({TaskRuntimeStatus.SHUTDOWN, TaskRuntimeStatus.FAILED}), TaskRuntimeStatus.UNRESPONSIVE: frozenset(),
}


@runtime_checkable
class RuntimeControllableTask(Protocol):
    task_id: str
    runtime_capabilities: RuntimeCapabilities
    def handle_runtime_command(self, request: RuntimeCommandRequest) -> RuntimeCommandResult | TaskCheckpointReference | None: ...


class InvalidRuntimeTransition(ValueError): pass


class TaskRuntimeRecord:
    def __init__(self, snapshot: TaskRuntimeSnapshot, handler: RuntimeControllableTask | None = None) -> None:
        self._snapshot, self._handler, self._lock = snapshot, handler, RLock()

    @classmethod
    def legacy(cls, task_id: str, *, priority: PriorityClass = PriorityClass.BACKGROUND_TASK, resource_profile: Any = None) -> "TaskRuntimeRecord":
        return cls(TaskRuntimeSnapshot(task_id=task_id, priority=priority, resource_profile=resource_profile))

    def snapshot(self) -> TaskRuntimeSnapshot:
        with self._lock: return self._snapshot

    def transition(self, target: TaskRuntimeStatus) -> TaskRuntimeSnapshot:
        target = TaskRuntimeStatus(target)
        with self._lock:
            current = self._snapshot.runtime_status
            if current in TERMINAL_STATUSES or target not in TRANSITIONS.get(current, frozenset()): raise InvalidRuntimeTransition(f"invalid runtime transition: {current.value} -> {target.value}")
            if target is TaskRuntimeStatus.PAUSED and (not self._snapshot.capabilities.pausable or not self._snapshot.safe_pause_point): raise InvalidRuntimeTransition("PAUSED requires pausable capability and an explicit safe pause point")
            self._snapshot = replace(self._snapshot, runtime_status=target); return self._snapshot

    def update_progress(self, progress: TaskProgress) -> None:
        with self._lock: self._snapshot = replace(self._snapshot, progress=progress)
    def update_heartbeat(self, *, at: datetime | None = None, sequence: int | None = None, health: str | None = None) -> None:
        heartbeat = TaskHeartbeat(at or utc_now(), sequence, health)
        with self._lock: self._snapshot = replace(self._snapshot, heartbeat=heartbeat)
    def set_safe_pause_point(self, reached: bool) -> None:
        with self._lock: self._snapshot = replace(self._snapshot, safe_pause_point=bool(reached))
    def set_ownership(self, ownership: TaskResourceOwnership) -> None:
        with self._lock: self._snapshot = replace(self._snapshot, ownership=ownership)
    def release_ownership_metadata(self) -> None:
        with self._lock: self._snapshot = replace(self._snapshot, ownership=TaskResourceOwnership())

    def evaluate(self, request: RuntimeCommandRequest) -> RuntimeCommandResult:
        if request.task_id != self.snapshot().task_id: return self._result(request, RuntimeCommandResultStatus.REJECTED, "task_id does not match record")
        capability = {RuntimeCommand.REQUEST_PAUSE:"pausable", RuntimeCommand.PAUSE:"pausable", RuntimeCommand.CHECKPOINT:"checkpointable", RuntimeCommand.RESUME:"resumable", RuntimeCommand.DEGRADE:"degradable", RuntimeCommand.CANCEL:"cancelable", RuntimeCommand.SHUTDOWN:"shutdownable"}[request.command]
        if not getattr(self.snapshot().capabilities, capability): return self._result(request, RuntimeCommandResultStatus.UNSUPPORTED, f"task does not support {request.command.value}")
        if self.snapshot().runtime_status in TERMINAL_STATUSES: return self._result(request, RuntimeCommandResultStatus.INVALID_STATE, "terminal tasks reject runtime commands")
        return getattr(self, f"_{request.command.value}")(request)

    def _request_pause(self, r: RuntimeCommandRequest) -> RuntimeCommandResult:
        if self.snapshot().runtime_status not in {TaskRuntimeStatus.RUNNING, TaskRuntimeStatus.DEGRADED}: return self._result(r, RuntimeCommandResultStatus.INVALID_STATE, "pause request requires a running task")
        self.transition(TaskRuntimeStatus.PAUSE_REQUESTED)
        if not self.snapshot().safe_pause_point:
            self.transition(TaskRuntimeStatus.WAITING_FOR_SAFE_POINT); return self._result(r, RuntimeCommandResultStatus.WAITING_FOR_SAFE_POINT, "pause recorded; waiting for safe point")
        return self._result(r, RuntimeCommandResultStatus.ACCEPTED, "pause request recorded at safe point")

    def _pause(self, r: RuntimeCommandRequest) -> RuntimeCommandResult:
        if not self.snapshot().safe_pause_point: return self._result(r, RuntimeCommandResultStatus.WAITING_FOR_SAFE_POINT, "safe pause point not reached")
        if self.snapshot().runtime_status not in {TaskRuntimeStatus.PAUSE_REQUESTED, TaskRuntimeStatus.WAITING_FOR_SAFE_POINT, TaskRuntimeStatus.CHECKPOINTING}: return self._result(r, RuntimeCommandResultStatus.INVALID_STATE, "pause was not requested")
        if self.snapshot().capabilities.checkpointable and self.snapshot().current_checkpoint is None: return self._result(r, RuntimeCommandResultStatus.DEFERRED, "checkpointable task must supply a real checkpoint before pausing")
        self.transition(TaskRuntimeStatus.PAUSED); return self._result(r, RuntimeCommandResultStatus.COMPLETED, "task confirmed paused")

    def _checkpoint(self, r: RuntimeCommandRequest) -> RuntimeCommandResult:
        cp = r.parameters.get("checkpoint")
        if not isinstance(cp, TaskCheckpointReference): return self._result(r, RuntimeCommandResultStatus.REJECTED, "a valid checkpoint reference must be supplied")
        if cp.task_id != self.snapshot().task_id: return self._result(r, RuntimeCommandResultStatus.REJECTED, "checkpoint task_id mismatch")
        if self.snapshot().runtime_status in {TaskRuntimeStatus.PAUSE_REQUESTED, TaskRuntimeStatus.WAITING_FOR_SAFE_POINT}:
            if not self.snapshot().safe_pause_point: return self._result(r, RuntimeCommandResultStatus.WAITING_FOR_SAFE_POINT, "checkpoint for pause requires a safe point")
            self.transition(TaskRuntimeStatus.CHECKPOINTING)
        with self._lock: self._snapshot = replace(self._snapshot, current_checkpoint=cp)
        return self._result(r, RuntimeCommandResultStatus.COMPLETED, "checkpoint metadata recorded", checkpoint=cp)

    def _resume(self, r: RuntimeCommandRequest) -> RuntimeCommandResult:
        s = self.snapshot()
        if s.runtime_status is not TaskRuntimeStatus.PAUSED: return self._result(r, RuntimeCommandResultStatus.INVALID_STATE, "resume requires PAUSED")
        if s.current_checkpoint and not s.current_checkpoint.resumable: return self._result(r, RuntimeCommandResultStatus.REJECTED, "checkpoint is not resumable")
        self.transition(TaskRuntimeStatus.RESUMING); self.transition(TaskRuntimeStatus.RUNNING)
        with self._lock: self._snapshot = replace(self._snapshot, safe_pause_point=False)
        return self._result(r, RuntimeCommandResultStatus.COMPLETED, "task confirmed resumed")

    def _degrade(self, r: RuntimeCommandRequest) -> RuntimeCommandResult:
        if self.snapshot().runtime_status not in {TaskRuntimeStatus.RUNNING, TaskRuntimeStatus.DEGRADED}: return self._result(r, RuntimeCommandResultStatus.INVALID_STATE, "degrade requires running state")
        profile = r.parameters.get("profile")
        if profile is None: return self._result(r, RuntimeCommandResultStatus.REJECTED, "degradation profile is required")
        json_safe(profile)
        if self.snapshot().runtime_status is TaskRuntimeStatus.RUNNING: self.transition(TaskRuntimeStatus.DEGRADING)
        with self._lock: self._snapshot = replace(self._snapshot, degradation=profile)
        return self._result(r, RuntimeCommandResultStatus.ACCEPTED, "cooperative degradation request recorded")

    def _cancel(self, r: RuntimeCommandRequest) -> RuntimeCommandResult:
        if self.snapshot().runtime_status not in {TaskRuntimeStatus.RUNNING, TaskRuntimeStatus.DEGRADED, TaskRuntimeStatus.PAUSE_REQUESTED, TaskRuntimeStatus.WAITING_FOR_SAFE_POINT, TaskRuntimeStatus.CHECKPOINTING, TaskRuntimeStatus.PAUSED}: return self._result(r, RuntimeCommandResultStatus.INVALID_STATE, "cancel not valid in current state")
        self.transition(TaskRuntimeStatus.CANCELLATION_REQUESTED); return self._result(r, RuntimeCommandResultStatus.ACCEPTED, "cooperative cancellation requested; not yet cancelled")
    def try_confirm_cancelled(self) -> bool:
        """Atomically commit cooperative cancellation if completion did not win."""
        with self._lock:
            current = self._snapshot.runtime_status
            if current is TaskRuntimeStatus.CANCELLED:
                return True
            if current in TERMINAL_STATUSES:
                return False
            if current is not TaskRuntimeStatus.CANCELLATION_REQUESTED:
                return False
            self._snapshot = replace(self._snapshot, runtime_status=TaskRuntimeStatus.CANCELLED)
            return True
    def confirm_cancelled(self) -> None:
        if not self.try_confirm_cancelled():
            raise InvalidRuntimeTransition("cancellation acknowledgement lost to a terminal outcome")
    def try_commit_terminal(self, target: TaskRuntimeStatus) -> bool:
        """Commit completion/failure once; an acknowledged cancellation wins."""
        target = TaskRuntimeStatus(target)
        if target not in {TaskRuntimeStatus.COMPLETED, TaskRuntimeStatus.FAILED}:
            raise InvalidRuntimeTransition("terminal commit accepts only COMPLETED or FAILED")
        with self._lock:
            current = self._snapshot.runtime_status
            if current in TERMINAL_STATUSES:
                return current is target
            if current not in {
                TaskRuntimeStatus.RUNNING,
                TaskRuntimeStatus.DEGRADED,
                TaskRuntimeStatus.CANCELLATION_REQUESTED,
                TaskRuntimeStatus.STARTING,
            }:
                return False
            self._snapshot = replace(self._snapshot, runtime_status=target)
            return True
    def _shutdown(self, r: RuntimeCommandRequest) -> RuntimeCommandResult:
        if self.snapshot().runtime_status not in {TaskRuntimeStatus.RUNNING, TaskRuntimeStatus.DEGRADED, TaskRuntimeStatus.PAUSED}: return self._result(r, RuntimeCommandResultStatus.INVALID_STATE, "shutdown not valid in current state")
        self.transition(TaskRuntimeStatus.SHUTTING_DOWN); return self._result(r, RuntimeCommandResultStatus.ACCEPTED, "cooperative task shutdown requested")

    def _result(self, r: RuntimeCommandRequest, status: RuntimeCommandResultStatus, message: str, checkpoint: TaskCheckpointReference | None = None) -> RuntimeCommandResult:
        return RuntimeCommandResult(r.task_id, r.command, status, message, self.snapshot().runtime_status, checkpoint)
