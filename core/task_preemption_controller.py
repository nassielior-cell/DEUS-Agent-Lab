# SPDX-License-Identifier: MPL-2.0
"""Deterministic cooperative task preemption; never suspends or kills resources."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from typing import Any, Callable

from core.runtime_control_protocol import TaskRuntimeRecord
from schemas.checkpoint_schema import CheckpointMetadata, PreemptionResult, PreemptionStatus
from schemas.task_runtime_contract import (
    RuntimeCommand,
    RuntimeCommandRequest,
    RuntimeCommandResultStatus,
    TaskCheckpointReference,
    TaskRuntimeSnapshot,
    TaskRuntimeStatus,
)


QueueNotifier = Callable[[dict[str, Any]], None]


class TaskPreemptionController:
    """Coordinates pause/checkpoint/resume through the runtime contract only.

    Waiting is bounded polling with no sleeping. Callers can invoke
    ``wait_for_safe_pause`` again after the task reports more progress.
    """

    def __init__(
        self,
        *,
        timeout_seconds: float = 30.0,
        clock: Callable[[], datetime] | None = None,
        queue_notifier: QueueNotifier | None = None,
        id_factory: Callable[[str, int], str] | None = None,
    ) -> None:
        if timeout_seconds < 0:
            raise ValueError("timeout_seconds must be non-negative")
        self.timeout_seconds = float(timeout_seconds)
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._queue_notifier = queue_notifier
        self._id_factory = id_factory or (lambda task_id, sequence: f"checkpoint-{task_id}-{sequence:04d}")
        self._pause_requested_at: dict[str, datetime] = {}
        self._checkpoints: dict[str, CheckpointMetadata] = {}
        self._sequence = 0

    def request_pause(self, task: TaskRuntimeRecord) -> PreemptionResult:
        snapshot = task.snapshot()
        if not snapshot.capabilities.pausable:
            return self.handle_non_pausable(task)
        result = task.evaluate(RuntimeCommandRequest(snapshot.task_id, RuntimeCommand.REQUEST_PAUSE))
        if result.status not in {RuntimeCommandResultStatus.ACCEPTED, RuntimeCommandResultStatus.WAITING_FOR_SAFE_POINT}:
            return self._result(snapshot.task_id, "request_pause", PreemptionStatus.INVALID_STATE, result.message)
        self._pause_requested_at[snapshot.task_id] = self._now()
        status = (PreemptionStatus.SAFE_PAUSE_POINT if task.snapshot().safe_pause_point
                  else PreemptionStatus.WAITING_FOR_SAFE_POINT)
        return self._result(snapshot.task_id, "request_pause", status, result.message)

    def wait_for_safe_pause(self, task: TaskRuntimeRecord) -> PreemptionResult:
        snapshot = task.snapshot()
        if not snapshot.capabilities.pausable:
            return self.handle_non_pausable(task)
        if snapshot.safe_pause_point:
            return self._result(snapshot.task_id, "wait_for_safe_pause", PreemptionStatus.SAFE_PAUSE_POINT,
                                "task reported an explicit safe pause point")
        started = self._pause_requested_at.get(snapshot.task_id)
        if started is None:
            return self._result(snapshot.task_id, "wait_for_safe_pause", PreemptionStatus.INVALID_STATE,
                                "pause must be requested before waiting")
        elapsed = max(0.0, (self._now() - started).total_seconds())
        if elapsed >= self.timeout_seconds:
            return self.handle_timeout(task, elapsed_seconds=elapsed)
        return self._result(snapshot.task_id, "wait_for_safe_pause", PreemptionStatus.WAITING_FOR_SAFE_POINT,
                            "safe pause point has not been reported", details={"elapsed_seconds": elapsed})

    def create_checkpoint(self, task: TaskRuntimeRecord) -> PreemptionResult:
        snapshot = task.snapshot()
        if not snapshot.capabilities.pausable:
            return self.handle_non_pausable(task)
        if not snapshot.safe_pause_point:
            return self._result(snapshot.task_id, "create_checkpoint", PreemptionStatus.INVALID_STATE,
                                "checkpoint cannot be created before a safe pause point")
        self._sequence += 1
        checkpoint = CheckpointMetadata(
            checkpoint_id=self._id_factory(snapshot.task_id, self._sequence), task_id=snapshot.task_id,
            timestamp=self._now(), runtime_status=snapshot.runtime_status, progress=snapshot.progress,
            safe_pause_point=True, owned_processes=snapshot.owned_processes,
            owned_files=snapshot.owned_files, owned_browser_tabs=snapshot.owned_browser_tabs,
            owned_models=snapshot.owned_models,
            resume_metadata={"runtime_status": TaskRuntimeStatus.RUNNING.value},
            notes="Controller metadata only; task-owned state remains authoritative.",
        )
        if snapshot.capabilities.checkpointable:
            reference = TaskCheckpointReference(
                checkpoint.checkpoint_id, snapshot.task_id, checkpoint.timestamp, "metadata",
                f"controller:{checkpoint.checkpoint_id}", snapshot.capabilities.resumable, False,
                {"controller_managed": True},
            )
            command = RuntimeCommandRequest(snapshot.task_id, RuntimeCommand.CHECKPOINT, {"checkpoint": reference})
            result = task.evaluate(command)
            if result.status is not RuntimeCommandResultStatus.COMPLETED:
                return self._result(snapshot.task_id, "create_checkpoint", PreemptionStatus.FAILED, result.message)
        self._checkpoints[snapshot.task_id] = checkpoint
        return self._result(snapshot.task_id, "create_checkpoint", PreemptionStatus.CHECKPOINT_CREATED,
                            "checkpoint metadata created", checkpoint=checkpoint)

    def release_optional_resources(self, task: TaskRuntimeRecord) -> PreemptionResult:
        snapshot = task.snapshot()
        checkpoint = self._checkpoints.get(snapshot.task_id)
        if checkpoint is None:
            return self._result(snapshot.task_id, "release_optional_resources", PreemptionStatus.INVALID_STATE,
                                "checkpoint must exist before optional resources are released")
        # Metadata-only release: no process, file, tab, application, or model APIs are called.
        releasable = tuple(
            [f"file:{item.path}" for item in snapshot.owned_files if item.safe_to_release and not item.user_owned]
            + [f"model:{item.model_id}" for item in snapshot.owned_models
               if item.ownership_verified and item.reference_acquired_by_task]
        )
        checkpoint = replace(checkpoint, released_resources=releasable)
        self._checkpoints[snapshot.task_id] = checkpoint
        return self._result(snapshot.task_id, "release_optional_resources", PreemptionStatus.RESOURCES_RELEASED,
                            "optional resource release recorded; no external resource was forcibly closed",
                            checkpoint=checkpoint, details={"released_resources": list(releasable)})

    def mark_paused(self, task: TaskRuntimeRecord) -> PreemptionResult:
        snapshot = task.snapshot()
        checkpoint = self._checkpoints.get(snapshot.task_id)
        if checkpoint is None:
            return self._result(snapshot.task_id, "mark_paused", PreemptionStatus.INVALID_STATE,
                                "checkpoint must exist before marking paused")
        runtime_result = task.evaluate(RuntimeCommandRequest(snapshot.task_id, RuntimeCommand.PAUSE))
        if runtime_result.status is not RuntimeCommandResultStatus.COMPLETED:
            return self._result(snapshot.task_id, "mark_paused", PreemptionStatus.FAILED, runtime_result.message)
        notification = {"event": "TASK_PAUSED", "task_id": snapshot.task_id,
                        "checkpoint_id": checkpoint.checkpoint_id, "status": "paused"}
        if self._queue_notifier is not None:
            self._queue_notifier(dict(notification))
        return self._result(snapshot.task_id, "mark_paused", PreemptionStatus.PAUSED,
                            "task cooperatively confirmed paused", checkpoint=checkpoint,
                            queue_notification=notification)

    def resume_task(self, task: TaskRuntimeRecord) -> PreemptionResult:
        snapshot = task.snapshot()
        checkpoint = self._checkpoints.get(snapshot.task_id)
        if checkpoint is None:
            return self._result(snapshot.task_id, "resume_task", PreemptionStatus.INVALID_STATE,
                                "no checkpoint metadata is available for resume")
        if not snapshot.capabilities.resumable:
            return self._result(snapshot.task_id, "resume_task", PreemptionStatus.INVALID_STATE,
                                "task does not advertise resumable capability")
        runtime_result = task.evaluate(RuntimeCommandRequest(snapshot.task_id, RuntimeCommand.RESUME))
        if runtime_result.status is not RuntimeCommandResultStatus.COMPLETED:
            return self._result(snapshot.task_id, "resume_task", PreemptionStatus.FAILED, runtime_result.message)
        notification = {"event": "TASK_RESUMED", "task_id": snapshot.task_id,
                        "checkpoint_id": checkpoint.checkpoint_id, "status": "running"}
        if self._queue_notifier is not None:
            self._queue_notifier(dict(notification))
        self._pause_requested_at.pop(snapshot.task_id, None)
        return self._result(snapshot.task_id, "resume_task", PreemptionStatus.RESUMED,
                            "task cooperatively confirmed resumed", checkpoint=checkpoint,
                            queue_notification=notification)

    def handle_non_pausable(self, task: TaskRuntimeRecord) -> PreemptionResult:
        task_id = task.snapshot().task_id
        return self._result(task_id, "handle_non_pausable", PreemptionStatus.NOT_PAUSABLE,
                            "task does not advertise cooperative pause support; no checkpoint was fabricated",
                            details={"action_taken": "none"})

    def handle_timeout(self, task: TaskRuntimeRecord, *, elapsed_seconds: float | None = None) -> PreemptionResult:
        task_id = task.snapshot().task_id
        return self._result(task_id, "handle_timeout", PreemptionStatus.ESCALATION_RECOMMENDED,
                            "safe pause timeout expired; review or higher-level escalation is recommended, not force-kill",
                            escalation_recommended=True,
                            details={"elapsed_seconds": elapsed_seconds, "action_taken": "none"})

    def checkpoint_for(self, task_id: str) -> CheckpointMetadata | None:
        return self._checkpoints.get(task_id)

    def _now(self) -> datetime:
        value = self._clock()
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    @staticmethod
    def _result(task_id: str, operation: str, status: PreemptionStatus, message: str, **kwargs: Any) -> PreemptionResult:
        return PreemptionResult(task_id, operation, status, message, **kwargs)


def _self_test() -> None:
    """Deterministic simulation; performs no real suspension or resource actions."""
    from datetime import timedelta
    from core.runtime_control_protocol import TaskRuntimeRecord
    from schemas.task_runtime_contract import RuntimeCapabilities, TaskRuntimeSnapshot

    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    clock_value = [now]
    controller = TaskPreemptionController(timeout_seconds=5, clock=lambda: clock_value[0])

    def running(task_id: str, capabilities: RuntimeCapabilities) -> TaskRuntimeRecord:
        record = TaskRuntimeRecord(TaskRuntimeSnapshot(task_id, capabilities=capabilities))
        for state in (TaskRuntimeStatus.QUEUED, TaskRuntimeStatus.ADMITTED,
                      TaskRuntimeStatus.STARTING, TaskRuntimeStatus.RUNNING):
            record.transition(state)
        return record

    task = running("pausable", RuntimeCapabilities(pausable=True, checkpointable=True, resumable=True))
    assert controller.request_pause(task).status is PreemptionStatus.WAITING_FOR_SAFE_POINT
    task.set_safe_pause_point(True)
    assert controller.wait_for_safe_pause(task).status is PreemptionStatus.SAFE_PAUSE_POINT
    assert controller.create_checkpoint(task).status is PreemptionStatus.CHECKPOINT_CREATED
    assert controller.release_optional_resources(task).status is PreemptionStatus.RESOURCES_RELEASED
    assert controller.mark_paused(task).status is PreemptionStatus.PAUSED
    assert controller.resume_task(task).status is PreemptionStatus.RESUMED

    non_pausable = running("legacy", RuntimeCapabilities())
    assert controller.request_pause(non_pausable).status is PreemptionStatus.NOT_PAUSABLE
    timed_out = running("timeout", RuntimeCapabilities(pausable=True))
    controller.request_pause(timed_out)
    clock_value[0] = now + timedelta(seconds=5)
    assert controller.wait_for_safe_pause(timed_out).escalation_recommended


if __name__ == "__main__":
    _self_test()
    print("Task preemption controller self-test: PASS")
