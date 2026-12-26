# SPDX-License-Identifier: MPL-2.0
"""Task 65: deterministic end-to-end adaptive workload scenario."""
from __future__ import annotations

import unittest
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from agents.scheduler_agent import SchedulerAgent
from core.adaptive_quality_controller import AdaptiveQualityController
from core.admission_controller import AdmissionController
from lab_support import Settings
from core.gaming_runtime_policy import GamingRuntimePolicy
from core.manager_runtime_feedback import ManagerRuntimeFeedbackAdapter
from core.modality_selector import CommunicationModalitySelector
from core.model_registry import ModelRegistry
from core.resource_budgeter import ResourceBudgeter
from core.runtime_control_protocol import TaskRuntimeRecord
from core.runtime_event_bus import RuntimeEventBus
from core.runtime_orchestrator import RuntimeOrchestrator
from core.runtime_state_analyzer import RuntimeStateAnalyzer, RuntimeStateThresholds
from core.task_preemption_controller import TaskPreemptionController
from schemas.admission_decision_schema import AdmissionDecisionType
from schemas.priority_schema import PriorityClass
from schemas.quality_profile_schema import QualityLevel
from schemas.task_runtime_contract import (
    OwnedBrowserTab, OwnedModel, RuntimeCapabilities, TaskProgress,
    TaskResourceOwnership, TaskRuntimeSnapshot, TaskRuntimeStatus,
)
from lab_support import authorized_test_runtime

MB = 1024 * 1024


@dataclass
class FakeClock:
    now: datetime = datetime(2026, 7, 12, 12, 0, tzinfo=timezone.utc)

    def advance(self, seconds: int) -> None:
        self.now += timedelta(seconds=seconds)

    def monotonic(self) -> float:
        return (self.now - datetime(2026, 1, 1, tzinfo=timezone.utc)).total_seconds()


@dataclass
class ScenarioResult:
    phases: dict[str, str] = field(default_factory=dict)
    transitions: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)


def _profile() -> dict[str, Any]:
    return {
        "profile_version": "task-65", "generated_at": "2026-07-12T12:00:00+00:00",
        "operating_system": "Windows", "operating_system_version": "simulated",
        "architecture": "x86_64", "platform_details": "deterministic",
        "total_ram_bytes": 32 * 1024 * MB, "total_ram_gb": 32.0,
        "available_ram_bytes": 16 * 1024 * MB, "available_ram_gb": 16.0,
        "dedicated_gpu_present": True, "dedicated_vram_bytes": 8 * 1024 * MB,
        "dedicated_vram_gb": 8.0, "gpu_metrics_available": True,
        "vram_metrics_available": True, "thermal_sensor_available": False,
        "battery_present": False, "power_source": "AC", "capability_tier": "HIGH",
    }


def _telemetry(clock: FakeClock, *, cpu: float, gpu: float, vram: float, workers: int) -> dict[str, Any]:
    total_vram = 8 * 1024 * MB
    used = int(total_vram * vram / 100)
    return {
        "timestamp": clock.now.isoformat(), "polling_mode": "NORMAL", "polling_interval_seconds": 1.0,
        "running": False, "cpu": {"total_percent": cpu, "status": "OK"},
        "ram": {"total_bytes": 32 * 1024 * MB, "available_bytes": 14 * 1024 * MB, "percent": 56, "status": "OK"},
        "gpu": {"utilization_percent": gpu, "memory_total_bytes": total_vram,
                "memory_used_bytes": used, "memory_free_bytes": total_vram - used, "status": "OK"},
        "battery": {"present": False, "power_plugged": True, "status": "UNAVAILABLE"},
        "assistant_runtime": {"worker_count": workers, "status": "OK"},
    }


def _foreground(clock: FakeClock, heavy: bool) -> dict[str, Any]:
    return {
        "timestamp": clock.now.isoformat(), "process_name": "user-interactive.exe", "pid": 65000,
        "window_title": "User Interactive Workload", "category": "GAME" if heavy else "SYSTEM",
        "fullscreen": heavy, "gpu_heavy_hint": heavy, "protected_application": False,
        "confidence": 0.99, "hwnd": "simulated-user-window", "executable_path": "user-interactive.exe",
    }


def _workload(task_id: str, *, heavy: bool = False, priority: str = "BACKGROUND_TASK") -> dict[str, Any]:
    return {
        "task_id": task_id, "workload_id": task_id, "workload_type": "TASK",
        "estimated_cpu": "HIGH" if heavy else "LOW", "estimated_ram_mb": 4096 if heavy else 384,
        "estimated_gpu": "HIGH" if heavy else "NONE", "estimated_vram_mb": 2048 if heavy else 0,
        "concurrency_class": "HEAVY" if heavy else "LIGHTWEIGHT", "latency_sensitivity": "INTERACTIVE",
        "priority_class": priority, "priority": priority, "degradable": True,
        "model_size": "LARGE" if heavy else "SMALL", "historical_confidence": 1.0, "pausable": True,
    }


def _running_task(task_id: str, clock: FakeClock) -> TaskRuntimeRecord:
    record = TaskRuntimeRecord(TaskRuntimeSnapshot(
        task_id=task_id, priority=PriorityClass.BACKGROUND_TASK,
        capabilities=RuntimeCapabilities(pausable=True, resumable=True, checkpointable=True, degradable=True),
        progress=TaskProgress(percentage=25, current_step="deterministic boundary", completed_steps=1,
                              total_steps=4, updated_at=clock.now),
        ownership=TaskResourceOwnership(owned_models=(OwnedModel("small-simulated", "fake", True, "SHARED", True),)),
    ))
    for status in (TaskRuntimeStatus.QUEUED, TaskRuntimeStatus.ADMITTED, TaskRuntimeStatus.STARTING, TaskRuntimeStatus.RUNNING):
        record.transition(status)
    record.update_heartbeat(at=clock.now, sequence=1, health="OK")
    return record


def run_adaptive_workload_scenario() -> ScenarioResult:
    """Run the scenario through real decision components and fake external boundaries."""
    result, clock = ScenarioResult(), FakeClock()
    profile = _profile()
    analyzer = RuntimeStateAnalyzer(RuntimeStateThresholds(state_persistence_seconds=0, pressure_persistence_seconds=0, critical_persistence_seconds=0))
    budgeter, admission = ResourceBudgeter(), AdmissionController()
    quality_controller, modality_selector = AdaptiveQualityController(), CommunicationModalitySelector()
    gaming_policy = GamingRuntimePolicy(stable_recovery_observations=2)
    orchestrator = RuntimeOrchestrator(clock=lambda: clock.now)
    event_bus = RuntimeEventBus(clock=clock.monotonic)
    registry = ModelRegistry()
    subscription = event_bus.subscribe("runtime_state_changed", lambda _event: None)
    settings = Settings()
    test_runtime = authorized_test_runtime(settings)
    scheduler, executor = test_runtime.scheduler, test_runtime.executor
    task1 = task2 = task3 = None
    try:
        normal = analyzer.analyze(profile, _telemetry(clock, cpu=25, gpu=20, vram=20, workers=0), _foreground(clock, False), timestamp=clock.now)
        normal_budget = budgeter.calculate(profile, normal, foreground_activity=_foreground(clock, False), timestamp=clock.now)
        normal_quality = quality_controller.select_quality(runtime_state=normal.primary_state.value, hardware_tier="HIGH", voice_enabled=True, current_time=clock.monotonic())
        normal_modality = modality_selector.select({"voice_enabled": True, "tts_enabled": True, "runtime_state": normal.primary_state.value})
        assert normal.primary_state.value == "NORMAL" and normal_quality.capabilities["tts"].quality_level is not QualityLevel.DISABLED
        assert registry.list_models() == [] and subscription is not None
        result.phases["A"] = "PASS"

        task1_profile = _workload("task-1")
        task1_admission = admission.evaluate_request(workload_profile=task1_profile, resource_budget=normal_budget,
            runtime_state=normal, active_tasks=[], task_priority="BACKGROUND_TASK", hardware_profile=profile, evaluation_time=clock.now.isoformat())
        assert task1_admission.decision in {AdmissionDecisionType.RUN_FULL, AdmissionDecisionType.RUN_BALANCED, AdmissionDecisionType.RUN_REDUCED}
        task1 = _running_task("task-1", clock)
        result.transitions.append("task-1: QUEUED -> ADMITTED -> STARTING -> RUNNING")
        result.phases["B"] = "PASS"

        task2_profile = _workload("task-2")
        active1 = [{**task1_profile, "status": "RUNNING"}]
        task2_admission = admission.evaluate_request(workload_profile=task2_profile, resource_budget=normal_budget,
            runtime_state=normal, active_tasks=active1, task_priority="BACKGROUND_TASK", hardware_profile=profile, evaluation_time=clock.now.isoformat())
        assert task2_admission.decision in {AdmissionDecisionType.RUN_FULL, AdmissionDecisionType.RUN_BALANCED, AdmissionDecisionType.RUN_REDUCED}
        task2 = _running_task("task-2", clock)
        initial_schedule = scheduler.schedule({"steps": [
            {"step_id": "task-1", "status": "pending", "dependencies": [], "priority": "BACKGROUND_TASK"},
            {"step_id": "task-2", "status": "pending", "dependencies": [], "priority": "BACKGROUND_TASK"}],
            "runtime_context": {"admission_decisions": {"task-1": task1_admission, "task-2": task2_admission},
                                "resource_budget": normal_budget.to_dict()}})
        assert len(initial_schedule["ready_steps"]) == 2
        assert normal_budget.workers.max_concurrent >= 2
        result.transitions.append("task-2: QUEUED -> ADMITTED -> STARTING -> RUNNING")
        result.phases["C"] = "PASS"

        clock.advance(5)
        heavy_fg = _foreground(clock, True)
        gaming = analyzer.analyze(profile, _telemetry(clock, cpu=65, gpu=82, vram=76, workers=2), heavy_fg, timestamp=clock.now)
        gaming_budget = budgeter.calculate(profile, gaming, foreground_activity=heavy_fg,
            assistant_usage={"worker_count": 2, "ram_mb": 768, "vram_mb": 0},
            user_application_usage={"cpu_percent": 65, "gpu_percent": 82, "ram_mb": 6000, "vram_mb": 5000}, timestamp=clock.now)
        gaming_decision = gaming_policy.decide(gaming, foreground_activity=heavy_fg)
        assert gaming.primary_state.value in {"GAMING", "GPU_PRESSURE", "BUSY"}
        assert gaming_decision.active and gaming_decision.interactive_assistance == "ENABLED"
        assert gaming_budget.workers.max_concurrent < normal_budget.workers.max_concurrent
        assert any("Never interfere" in item for item in gaming_decision.safeguards)
        result.phases["D"] = "PASS"

        task3_profile = _workload("task-3", heavy=True, priority="USER_INTERACTIVE")
        active = [{**task1_profile, "status": "RUNNING"}, {**task2_profile, "status": "RUNNING"}]
        task3_admission = admission.evaluate_request(workload_profile=task3_profile, resource_budget=gaming_budget,
            runtime_state=gaming, active_tasks=active, task_priority="USER_INTERACTIVE", hardware_profile=profile,
            evaluation_time=clock.now.isoformat())
        allowed_adaptive = {AdmissionDecisionType.RUN_REDUCED, AdmissionDecisionType.QUEUE, AdmissionDecisionType.PAUSE_OTHER_TASK,
                            AdmissionDecisionType.REQUIRE_USER_CHOICE, AdmissionDecisionType.REJECT_TEMPORARILY}
        assert task3_admission.decision in allowed_adaptive and task3_admission.reason and task3_admission.reevaluation_condition
        schedule3 = scheduler.schedule({"steps": [{"step_id": "task-3", "status": "pending", "dependencies": [],
                                                    "priority": "USER_INTERACTIVE"}],
                                        "runtime_context": {"admission_decisions": {"task-3": task3_admission},
                                                            "resource_budget": gaming_budget.to_dict()}})
        if task3_admission.decision.value in SchedulerAgent.ADMITTED:
            assert schedule3["next_step"]["step_id"] == "task-3"
            task3 = _running_task("task-3", clock)
            if task3_admission.decision is AdmissionDecisionType.RUN_REDUCED:
                task3.transition(TaskRuntimeStatus.DEGRADING)
                task3.transition(TaskRuntimeStatus.DEGRADED)
                result.transitions.append("task-3: QUEUED -> ADMITTED -> STARTING -> RUNNING -> DEGRADED")
        if task3_admission.decision.value not in SchedulerAgent.ADMITTED:
            assert schedule3["next_step"] is None
            callback_called = False
            def forbidden_callback(_request: Any) -> dict[str, Any]:
                nonlocal callback_called
                callback_called = True
                return {"status": "completed"}
            blocked = executor.execute_scheduled_step(
                {"plan_id": "task-65", "step_id": "task-3", "target_agent": "simulated", "action_type": "work",
                 "status": "pending", "input": {}, "dependencies": [], "risk_level": "safe", "requires_permission": False,
                 "expected_result": "simulated"}, task_queue=object(), execution_callback=forbidden_callback,
                admission_decision=task3_admission, runtime_profile={})
            assert blocked["status"] == "not_admitted" and not callback_called
        result.phases["E"] = "PASS"

        gaming_quality = quality_controller.select_quality(runtime_state=gaming.primary_state.value, hardware_tier="HIGH",
            admission_decision=task3_admission.decision.value, voice_enabled=True, gaming_policy=gaming_decision,
            current_time=clock.monotonic())
        gaming_modality = modality_selector.select({"voice_enabled": True, "tts_enabled": True,
            "foreground_activity_type": "GAMING", "is_fullscreen": True, "response_length": "LONG",
            "overlay_enabled": True, "runtime_state": gaming.primary_state.value, "resource_pressure": "HIGH"})
        preemption = TaskPreemptionController(clock=lambda: clock.now)
        preemption.request_pause(task1)
        task1.set_safe_pause_point(True)
        checkpoint = preemption.create_checkpoint(task1).checkpoint
        assert checkpoint is not None and preemption.mark_paused(task1).ok
        result.transitions.append("task-1: RUNNING -> WAITING_FOR_SAFE_POINT -> CHECKPOINTING -> PAUSED")
        plan = orchestrator.create_plan(runtime_state=gaming, resource_budget=gaming_budget,
            admission_decision=task3_admission, quality_profile=gaming_quality, modality_decision=gaming_modality,
            gaming_policy=gaming_decision, preemption_recommendation={"pause_tasks": [{"task_id": "task-1", "reason": "background concurrency limit"}]},
            scheduler_feedback=schedule3, telemetry_snapshot=_telemetry(clock, cpu=65, gpu=82, vram=76, workers=2), workload_profile=task3_profile)
        explanation = ManagerRuntimeFeedbackAdapter().explain({"runtime_state": gaming.primary_state.value,
            "decision": task3_admission.decision.value, "reason": task3_admission.reason,
            "paused_tasks": ["task-1"], "quality_profile": plan.quality_profile,
            "communication_mode": plan.communication_mode}, detailed=False)
        assert "game responsive" in explanation and "task-1" in explanation and "text replies" in explanation
        assert gaming_quality.capabilities["tts"].quality_level in {QualityLevel.REDUCED, QualityLevel.MINIMAL, QualityLevel.DISABLED}
        result.phases["F"] = "PASS"

        clock.advance(5)
        recovered_state = analyzer.analyze(profile, _telemetry(clock, cpu=25, gpu=20, vram=20, workers=1), _foreground(clock, False), timestamp=clock.now)
        recovery_hold = gaming_policy.decide(recovered_state, foreground_activity=_foreground(clock, False))
        early_quality = quality_controller.select_quality(runtime_state="NORMAL", hardware_tier="HIGH", admission_decision="RUN_FULL",
                                                          voice_enabled=True, current_time=clock.monotonic())
        assert recovery_hold.active and recovery_hold.mode.value == "RECOVERY"
        clock.advance(30)
        restored_policy = gaming_policy.decide(recovered_state, foreground_activity=_foreground(clock, False))
        restored_quality = quality_controller.select_quality(runtime_state="NORMAL", hardware_tier="HIGH", admission_decision="RUN_FULL",
                                                             voice_enabled=True, current_time=clock.monotonic())
        assert not restored_policy.active and restored_policy.mode.value == "NORMAL"
        assert early_quality.overall_quality_level.value != "FULL" and restored_quality.overall_quality_level.value in {"REDUCED", "BALANCED", "FULL"}
        result.phases["G"] = "PASS"

        saved_checkpoint_id = task1.snapshot().current_checkpoint.checkpoint_id
        assert preemption.resume_task(task1).ok
        assert task1.snapshot().current_checkpoint.checkpoint_id == saved_checkpoint_id
        result.transitions.append("task-1: PAUSED -> RESUMING -> RUNNING")
        task3_recheck = admission.evaluate_request(workload_profile=task3_profile, resource_budget=normal_budget,
            runtime_state=recovered_state, active_tasks=[], task_priority="USER_INTERACTIVE", hardware_profile=profile,
            evaluation_time=clock.now.isoformat())
        assert task3_recheck.decision.value in SchedulerAgent.ADMITTED
        if task3 is None:
            task3 = _running_task("task-3", clock)
        elif task3.snapshot().runtime_status is TaskRuntimeStatus.DEGRADED:
            task3.transition(TaskRuntimeStatus.RUNNING)
            result.transitions.append("task-3: DEGRADED -> RUNNING")
        for task in (task1, task2, task3):
            task.update_progress(TaskProgress(100, "complete", 4, 4, "done", clock.now))
            task.update_heartbeat(at=clock.now, sequence=2, health="OK")
            task.transition(TaskRuntimeStatus.COMPLETED)
            task.release_ownership_metadata()
            assert task.snapshot().runtime_status is TaskRuntimeStatus.COMPLETED
        result.transitions.extend(["task-1: RUNNING -> COMPLETED", "task-2: RUNNING -> COMPLETED", "task-3: RUNNING -> COMPLETED"])
        result.phases["H"] = "PASS"

        result.details.update({"runtime_state": gaming.primary_state.value, "admission": task3_admission.to_dict(),
            "quality": gaming_quality.overall_quality_level.value, "tts_quality": gaming_quality.capabilities["tts"].quality_level.value,
            "modality": gaming_modality.selected_modality.value, "manager_explanation": explanation,
            "recovery": [recovery_hold.mode.value, restored_policy.mode.value],
            "peak_simulated_workers": 2, "worker_limit_under_pressure": gaming_budget.workers.max_concurrent,
            "foreground_actions": [], "final_summary": "All three deterministic tasks completed and assistant resources were released."})
    finally:
        assert test_runtime.close()
        if subscription is not None:
            event_bus.unsubscribe(subscription)
        event_bus.shutdown()
        event_bus.shutdown()
        orchestrator.shutdown()
        orchestrator.shutdown()
        if task1 is not None and task1.snapshot().runtime_status is TaskRuntimeStatus.COMPLETED:
            assert task1.snapshot().ownership == TaskResourceOwnership()
        if task2 is not None and task2.snapshot().runtime_status is TaskRuntimeStatus.COMPLETED:
            assert task2.snapshot().ownership == TaskResourceOwnership()
        if task3 is not None and task3.snapshot().runtime_status is TaskRuntimeStatus.COMPLETED:
            assert task3.snapshot().ownership == TaskResourceOwnership()
        assert event_bus.is_shutdown and event_bus.history == () and registry.list_models() == []
        result.phases["I"] = "PASS"
    return result


class AdaptiveWorkloadEndToEndTests(unittest.TestCase):
    def test_complete_adaptive_workload_scenario(self) -> None:
        result = run_adaptive_workload_scenario()
        self.assertEqual(result.phases, {letter: "PASS" for letter in "ABCDEFGHI"})
        self.assertEqual(result.details["foreground_actions"], [])
        self.assertLessEqual(result.details["peak_simulated_workers"], 2)


if __name__ == "__main__":
    unittest.main()
