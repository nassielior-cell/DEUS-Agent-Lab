# SPDX-License-Identifier: MPL-2.0
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from core.runtime_control_protocol import TaskRuntimeRecord
from core.task_preemption_controller import TaskPreemptionController
from schemas.checkpoint_schema import CheckpointMetadata, PreemptionStatus
from schemas.task_runtime_contract import (
    OwnedFile,
    OwnedModel,
    OwnedProcess,
    RuntimeCapabilities,
    TaskProgress,
    TaskResourceOwnership,
    TaskRuntimeSnapshot,
    TaskRuntimeStatus,
)


FIXED_NOW = datetime(2026, 7, 12, 12, 0, tzinfo=timezone.utc)


def running_record(
    task_id: str = "task-49",
    *,
    capabilities: RuntimeCapabilities | None = None,
    progress: TaskProgress | None = None,
    ownership: TaskResourceOwnership | None = None,
) -> TaskRuntimeRecord:
    """Build a running task exclusively through the Task 48 transition API."""
    record = TaskRuntimeRecord(
        TaskRuntimeSnapshot(
            task_id,
            capabilities=capabilities or RuntimeCapabilities(),
            progress=progress or TaskProgress(),
            ownership=ownership or TaskResourceOwnership(),
        )
    )
    for status in (
        TaskRuntimeStatus.QUEUED,
        TaskRuntimeStatus.ADMITTED,
        TaskRuntimeStatus.STARTING,
        TaskRuntimeStatus.RUNNING,
    ):
        record.transition(status)
    return record


def pausable_record(**kwargs) -> TaskRuntimeRecord:
    return running_record(
        capabilities=RuntimeCapabilities(
            pausable=True, checkpointable=True, resumable=True
        ),
        **kwargs,
    )


def checkpoint_and_pause(
    controller: TaskPreemptionController, task: TaskRuntimeRecord
) -> CheckpointMetadata:
    controller.request_pause(task)
    task.set_safe_pause_point(True)
    result = controller.create_checkpoint(task)
    assert result.checkpoint is not None
    assert controller.mark_paused(task).status is PreemptionStatus.PAUSED
    return result.checkpoint


def test_pausable_task_receives_cooperative_pause_request():
    task = pausable_record()
    result = TaskPreemptionController(clock=lambda: FIXED_NOW).request_pause(task)

    assert result.status is PreemptionStatus.WAITING_FOR_SAFE_POINT
    assert task.snapshot().runtime_status is TaskRuntimeStatus.WAITING_FOR_SAFE_POINT


def test_request_pause_does_not_immediately_mark_task_paused():
    task = pausable_record()
    TaskPreemptionController(clock=lambda: FIXED_NOW).request_pause(task)

    assert task.snapshot().runtime_status is not TaskRuntimeStatus.PAUSED


def test_controller_waits_for_explicit_safe_pause_point():
    task = pausable_record()
    controller = TaskPreemptionController(clock=lambda: FIXED_NOW)
    controller.request_pause(task)

    waiting = controller.wait_for_safe_pause(task)
    assert waiting.status is PreemptionStatus.WAITING_FOR_SAFE_POINT
    task.set_safe_pause_point(True)
    ready = controller.wait_for_safe_pause(task)
    assert ready.status is PreemptionStatus.SAFE_PAUSE_POINT


def test_checkpoint_capable_task_creates_real_checkpoint_record():
    task = pausable_record()
    controller = TaskPreemptionController(clock=lambda: FIXED_NOW)
    controller.request_pause(task)
    task.set_safe_pause_point(True)

    result = controller.create_checkpoint(task)
    assert result.status is PreemptionStatus.CHECKPOINT_CREATED
    assert isinstance(result.checkpoint, CheckpointMetadata)
    assert task.snapshot().current_checkpoint is not None
    assert task.snapshot().current_checkpoint.checkpoint_id == result.checkpoint.checkpoint_id


def test_task_reaches_paused_only_after_checkpoint_flow():
    task = pausable_record()
    controller = TaskPreemptionController(clock=lambda: FIXED_NOW)
    controller.request_pause(task)
    task.set_safe_pause_point(True)

    assert controller.mark_paused(task).status is PreemptionStatus.INVALID_STATE
    assert task.snapshot().runtime_status is not TaskRuntimeStatus.PAUSED
    controller.create_checkpoint(task)
    assert controller.mark_paused(task).status is PreemptionStatus.PAUSED
    assert task.snapshot().runtime_status is TaskRuntimeStatus.PAUSED


def test_saved_checkpoint_contains_runtime_and_owned_resource_metadata():
    progress = TaskProgress(
        percentage=40.0,
        current_step="safe write boundary",
        completed_steps=2,
        total_steps=5,
        updated_at=FIXED_NOW,
    )
    ownership = TaskResourceOwnership(
        owned_processes=(OwnedProcess(4242, "task-worker", True, True),),
        owned_files=(OwnedFile("task.tmp", "TASK", True, True, True, False),),
        owned_models=(OwnedModel("model-1", "local", True, "EXCLUSIVE", True),),
    )
    task = pausable_record(progress=progress, ownership=ownership)
    controller = TaskPreemptionController(clock=lambda: FIXED_NOW)
    controller.request_pause(task)
    task.set_safe_pause_point(True)

    checkpoint = controller.create_checkpoint(task).checkpoint
    assert checkpoint is not None
    assert checkpoint.task_id == "task-49"
    assert checkpoint.progress == progress
    assert checkpoint.safe_pause_point is True
    assert checkpoint.owned_processes == ownership.owned_processes
    assert checkpoint.owned_files == ownership.owned_files
    assert checkpoint.owned_models == ownership.owned_models
    assert checkpoint.resume_metadata == {"runtime_status": "RUNNING"}


def test_paused_task_resumes_through_task_48_runtime_protocol():
    task = pausable_record()
    controller = TaskPreemptionController(clock=lambda: FIXED_NOW)
    checkpoint_and_pause(controller, task)

    result = controller.resume_task(task)
    assert result.status is PreemptionStatus.RESUMED
    assert task.snapshot().runtime_status is TaskRuntimeStatus.RUNNING
    assert task.snapshot().safe_pause_point is False


def test_non_pausable_task_returns_structured_result_without_state_change():
    task = running_record()
    before = task.snapshot()

    result = TaskPreemptionController(clock=lambda: FIXED_NOW).request_pause(task)
    assert result.status is PreemptionStatus.NOT_PAUSABLE
    assert result.ok is False
    assert result.details["action_taken"] == "none"
    assert task.snapshot() == before


def test_non_checkpointable_task_receives_no_fabricated_runtime_checkpoint():
    task = running_record(
        capabilities=RuntimeCapabilities(pausable=True, resumable=True)
    )
    controller = TaskPreemptionController(clock=lambda: FIXED_NOW)
    controller.request_pause(task)
    task.set_safe_pause_point(True)

    result = controller.create_checkpoint(task)
    assert result.status is PreemptionStatus.CHECKPOINT_CREATED
    assert task.snapshot().current_checkpoint is None
    assert result.checkpoint is controller.checkpoint_for("task-49")


def test_timeout_returns_conservative_escalation_recommendation():
    clock = [FIXED_NOW]
    task = pausable_record()
    controller = TaskPreemptionController(
        timeout_seconds=10, clock=lambda: clock[0]
    )
    controller.request_pause(task)
    clock[0] += timedelta(seconds=10)

    result = controller.wait_for_safe_pause(task)
    assert result.status is PreemptionStatus.ESCALATION_RECOMMENDED
    assert result.escalation_recommended is True
    assert result.details == {"elapsed_seconds": 10.0, "action_taken": "none"}


def test_timeout_never_kills_cancels_or_forces_terminal_state():
    clock = [FIXED_NOW]
    task = pausable_record()
    controller = TaskPreemptionController(timeout_seconds=1, clock=lambda: clock[0])
    controller.request_pause(task)
    clock[0] += timedelta(seconds=1)

    with patch("os.kill") as kill:
        result = controller.wait_for_safe_pause(task)
    kill.assert_not_called()
    assert result.escalation_recommended is True
    assert task.snapshot().runtime_status is TaskRuntimeStatus.WAITING_FOR_SAFE_POINT
    assert task.snapshot().runtime_status not in {
        TaskRuntimeStatus.CANCELLATION_REQUESTED,
        TaskRuntimeStatus.CANCELLING,
        TaskRuntimeStatus.CANCELLED,
        TaskRuntimeStatus.FAILED,
        TaskRuntimeStatus.SHUTDOWN,
    }


def test_terminal_tasks_cannot_be_paused_or_resumed():
    task = pausable_record()
    controller = TaskPreemptionController(clock=lambda: FIXED_NOW)
    checkpoint_and_pause(controller, task)
    assert controller.resume_task(task).status is PreemptionStatus.RESUMED
    task.transition(TaskRuntimeStatus.COMPLETED)

    pause_result = controller.request_pause(task)
    resume_result = controller.resume_task(task)
    assert pause_result.status is PreemptionStatus.INVALID_STATE
    assert resume_result.status is PreemptionStatus.FAILED
    assert task.snapshot().runtime_status is TaskRuntimeStatus.COMPLETED


def test_optional_release_references_only_safe_resources_owned_by_task():
    ownership = TaskResourceOwnership(
        owned_processes=(OwnedProcess(4242, "worker", True, True),),
        owned_files=(
            OwnedFile("owned.tmp", "TASK", True, True, True, False),
            OwnedFile("user.txt", "USER", False, True, False, True),
            OwnedFile("unsafe.tmp", "TASK", True, False, True, False),
        ),
        owned_models=(
            OwnedModel("owned-model", "local", True, "EXCLUSIVE", True),
            OwnedModel("shared-model", "local", False, "SHARED", True),
        ),
    )
    task = pausable_record(ownership=ownership)
    controller = TaskPreemptionController(clock=lambda: FIXED_NOW)
    controller.request_pause(task)
    task.set_safe_pause_point(True)
    controller.create_checkpoint(task)

    with patch("os.kill") as kill, patch("os.remove") as remove:
        result = controller.release_optional_resources(task)
    kill.assert_not_called()
    remove.assert_not_called()
    assert result.details["released_resources"] == [
        "file:owned.tmp",
        "model:owned-model",
    ]


def test_queue_notifications_are_deterministic_callbacks_only():
    notifications: list[dict[str, object]] = []
    task = pausable_record()
    controller = TaskPreemptionController(
        clock=lambda: FIXED_NOW, queue_notifier=notifications.append
    )
    checkpoint = checkpoint_and_pause(controller, task)
    controller.resume_task(task)

    assert notifications == [
        {
            "event": "TASK_PAUSED",
            "task_id": "task-49",
            "checkpoint_id": checkpoint.checkpoint_id,
            "status": "paused",
        },
        {
            "event": "TASK_RESUMED",
            "task_id": "task-49",
            "checkpoint_id": checkpoint.checkpoint_id,
            "status": "running",
        },
    ]
