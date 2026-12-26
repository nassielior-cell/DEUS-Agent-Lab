# SPDX-License-Identifier: MPL-2.0
from __future__ import annotations

import json
import threading
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from core.runtime_control_protocol import InvalidRuntimeTransition, TaskRuntimeRecord
from schemas.priority_schema import PriorityClass
from schemas.task_runtime_contract import (
    OwnedBrowserTab, OwnedFile, OwnedProcess, RuntimeCapabilities, RuntimeCommand,
    RuntimeCommandRequest, RuntimeCommandResultStatus, RuntimeContractValidationError,
    TaskCheckpointReference, TaskHeartbeat, TaskProgress, TaskResourceOwnership,
    TaskRuntimeSnapshot, TaskRuntimeStatus,
)
from schemas.workload_profile_schema import WorkloadProfile


def running_record(capabilities: RuntimeCapabilities) -> TaskRuntimeRecord:
    record = TaskRuntimeRecord(TaskRuntimeSnapshot("task-1", capabilities=capabilities))
    for state in (TaskRuntimeStatus.QUEUED, TaskRuntimeStatus.ADMITTED, TaskRuntimeStatus.STARTING, TaskRuntimeStatus.RUNNING): record.transition(state)
    return record


def command(kind: RuntimeCommand, **parameters) -> RuntimeCommandRequest:
    return RuntimeCommandRequest("task-1", kind, parameters)


class TaskRuntimeContractTests(unittest.TestCase):
    def test_snapshot_serializes_stable_enums_dates_and_json(self):
        now = datetime(2026, 1, 2, tzinfo=timezone.utc)
        snapshot = TaskRuntimeSnapshot("x", priority=PriorityClass.USER_INTERACTIVE, heartbeat=TaskHeartbeat(now, 1, "HEALTHY"))
        data = snapshot.to_dict()
        self.assertEqual("CREATED", data["runtime_status"]); self.assertEqual("USER_INTERACTIVE", data["priority"])
        self.assertEqual(now.isoformat(), data["heartbeat"]["last_heartbeat"]); json.dumps(data)
        self.assertEqual(now.isoformat(), data["last_heartbeat"]); self.assertFalse(data["pausable"])

    def test_progress_rejects_out_of_range_and_invalid_steps(self):
        for value in (-0.1, 100.1):
            with self.subTest(value=value), self.assertRaises(RuntimeContractValidationError): TaskProgress(percentage=value)
        with self.assertRaises(RuntimeContractValidationError): TaskProgress(completed_steps=2, total_steps=1)

    def test_valid_and_invalid_transitions(self):
        record = TaskRuntimeRecord(TaskRuntimeSnapshot("x")); record.transition(TaskRuntimeStatus.QUEUED)
        self.assertEqual(TaskRuntimeStatus.QUEUED, record.snapshot().runtime_status)
        with self.assertRaises(InvalidRuntimeTransition): record.transition(TaskRuntimeStatus.RUNNING)

    def test_terminal_state_protection(self):
        record = running_record(RuntimeCapabilities(resumable=True)); record.transition(TaskRuntimeStatus.COMPLETED)
        with self.assertRaises(InvalidRuntimeTransition): record.transition(TaskRuntimeStatus.RUNNING)
        self.assertEqual(RuntimeCommandResultStatus.INVALID_STATE, record.evaluate(command(RuntimeCommand.RESUME)).status)

    def test_legacy_task_is_honestly_unsupported(self):
        record = TaskRuntimeRecord.legacy("task-1")
        self.assertEqual(RuntimeCommandResultStatus.UNSUPPORTED, record.evaluate(command(RuntimeCommand.REQUEST_PAUSE)).status)

    def test_pause_waits_for_explicit_safe_point(self):
        record = running_record(RuntimeCapabilities(pausable=True))
        result = record.evaluate(command(RuntimeCommand.REQUEST_PAUSE))
        self.assertEqual(RuntimeCommandResultStatus.WAITING_FOR_SAFE_POINT, result.status)
        self.assertEqual(TaskRuntimeStatus.WAITING_FOR_SAFE_POINT, record.snapshot().runtime_status)
        self.assertNotEqual(TaskRuntimeStatus.PAUSED, record.snapshot().runtime_status)
        record.set_safe_pause_point(True)
        self.assertEqual(RuntimeCommandResultStatus.COMPLETED, record.evaluate(command(RuntimeCommand.PAUSE)).status)
        self.assertEqual(TaskRuntimeStatus.PAUSED, record.snapshot().runtime_status)

    def test_checkpoint_is_never_fabricated_and_must_match_task(self):
        caps = RuntimeCapabilities(pausable=True, checkpointable=True)
        record = running_record(caps); record.evaluate(command(RuntimeCommand.REQUEST_PAUSE)); record.set_safe_pause_point(True)
        self.assertEqual(RuntimeCommandResultStatus.DEFERRED, record.evaluate(command(RuntimeCommand.PAUSE)).status)
        self.assertIsNone(record.snapshot().current_checkpoint)
        wrong = TaskCheckpointReference("cp", "other", datetime.now(timezone.utc), "json", "ref", True, True)
        self.assertEqual(RuntimeCommandResultStatus.REJECTED, record.evaluate(command(RuntimeCommand.CHECKPOINT, checkpoint=wrong)).status)

    def test_checkpoint_then_pause_and_resume(self):
        caps = RuntimeCapabilities(pausable=True, checkpointable=True, resumable=True)
        record = running_record(caps); record.evaluate(command(RuntimeCommand.REQUEST_PAUSE)); record.set_safe_pause_point(True)
        cp = TaskCheckpointReference("cp", "task-1", datetime.now(timezone.utc), "opaque", "memory:1", True, False)
        self.assertEqual(RuntimeCommandResultStatus.COMPLETED, record.evaluate(command(RuntimeCommand.CHECKPOINT, checkpoint=cp)).status)
        self.assertEqual(TaskRuntimeStatus.CHECKPOINTING, record.snapshot().runtime_status)
        self.assertEqual(RuntimeCommandResultStatus.COMPLETED, record.evaluate(command(RuntimeCommand.PAUSE)).status)
        self.assertEqual(RuntimeCommandResultStatus.COMPLETED, record.evaluate(command(RuntimeCommand.RESUME)).status)
        self.assertEqual(TaskRuntimeStatus.RUNNING, record.snapshot().runtime_status)

    def test_capability_rejections(self):
        record = running_record(RuntimeCapabilities())
        for kind in (RuntimeCommand.DEGRADE, RuntimeCommand.CANCEL):
            with self.subTest(kind=kind): self.assertEqual(RuntimeCommandResultStatus.UNSUPPORTED, record.evaluate(command(kind)).status)

    def test_cancel_is_cooperative_until_confirmation(self):
        record = running_record(RuntimeCapabilities(cancelable=True))
        self.assertEqual(RuntimeCommandResultStatus.ACCEPTED, record.evaluate(command(RuntimeCommand.CANCEL)).status)
        self.assertEqual(TaskRuntimeStatus.CANCELLATION_REQUESTED, record.snapshot().runtime_status)
        record.confirm_cancelled(); self.assertEqual(TaskRuntimeStatus.CANCELLED, record.snapshot().runtime_status)

    def test_ownership_is_metadata_only_and_distinguishes_user_resources(self):
        record = TaskRuntimeRecord.legacy("task-1")
        ownership = TaskResourceOwnership(
            owned_processes=(OwnedProcess(10, "worker", True, True),),
            owned_files=(OwnedFile("user.txt", user_owned=True),),
            owned_browser_tabs=(OwnedBrowserTab("tab", user_owned=True),),
        )
        with patch("os.kill") as kill, patch("os.remove") as remove:
            record.set_ownership(ownership); record.release_ownership_metadata()
        kill.assert_not_called(); remove.assert_not_called()
        self.assertTrue(ownership.owned_files[0].user_owned); self.assertTrue(ownership.owned_browser_tabs[0].user_owned)

    def test_heartbeat_updates_without_background_thread(self):
        record = TaskRuntimeRecord.legacy("task-1"); before = threading.active_count()
        record.update_heartbeat(sequence=7, health="HEALTHY")
        self.assertEqual(7, record.snapshot().heartbeat.sequence); self.assertEqual(before, threading.active_count())

    def test_existing_workload_profile_and_priority_are_compatible(self):
        profile = WorkloadProfile.conservative_unknown("task-1")
        snapshot = TaskRuntimeSnapshot("task-1", priority=PriorityClass.MAINTENANCE, resource_profile=profile)
        self.assertEqual("task-1", snapshot.to_dict()["resource_profile"]["workload_id"])

    def test_concurrent_simple_updates_remain_valid(self):
        record = TaskRuntimeRecord.legacy("task-1")
        threads = [threading.Thread(target=record.update_progress, args=(TaskProgress(completed_steps=i),)) for i in range(20)]
        for thread in threads: thread.start()
        for thread in threads: thread.join()
        self.assertIsInstance(record.snapshot().progress, TaskProgress); json.dumps(record.snapshot().to_dict())


if __name__ == "__main__": unittest.main()
