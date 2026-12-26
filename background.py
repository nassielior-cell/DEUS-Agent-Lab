# SPDX-License-Identifier: MPL-2.0
"""Reproduce the policy data in product-demo without a model or device access."""
from __future__ import annotations

import argparse
from dataclasses import dataclass, replace
import json
from pathlib import Path

from core.admission_controller import AdmissionController
from core.gaming_runtime_policy import GamingRuntimePolicy
from core.resource_budgeter import ResourceBudgeter
from core.runtime_state_analyzer import RuntimeStateAnalyzer, RuntimeStateThresholds
from core.task_preemption_controller import TaskPreemptionController
from lab_support import Settings, authorized_test_runtime
from tests.test_adaptive_workload_e2e import (
    FakeClock, _foreground, _profile, _running_task, _telemetry, _workload,
)

OUTPUT = Path(__file__).parent / "product-demo" / "policy.js"
STEPS = ("read", "compare", "review", "report")


@dataclass(frozen=True)
class Sample:
    cpu: int = 25
    gpu: int = 20
    ram: int = 56
    celsius: int = 48
    game: bool = False


SAMPLES = {
    "normal": Sample(),
    "gaming": Sample(65, 82, 68, 73, True),
    "memory": Sample(47, 26, 91, 62),
    "thermal": Sample(77, 50, 67, 89),
    "critical": Sample(90, 87, 98, 96),
    "recovery": Sample(31, 24, 58, 55),
}


class SampleAnalyzer(RuntimeStateAnalyzer):
    """The extracted telemetry mapper has no temperature input. Inject one here."""

    def __init__(self, celsius: int):
        super().__init__(RuntimeStateThresholds(
            state_persistence_seconds=0, pressure_persistence_seconds=0,
            critical_persistence_seconds=0,
        ))
        self.celsius = celsius

    def _pressure_metrics(self, profile, telemetry):
        metrics = super()._pressure_metrics(profile, telemetry)
        return replace(metrics, temperature=self.celsius)


def evaluate(clock, sample, policy, scheduler):
    profile = {**_profile(), "thermal_sensor_available": True}
    foreground = _foreground(clock, sample.game)
    telemetry = _telemetry(clock, cpu=sample.cpu, gpu=sample.gpu,
                           vram=76 if sample.game else 20, workers=1)
    telemetry["ram"].update(
        percent=sample.ram,
        available_bytes=telemetry["ram"]["total_bytes"] * (100 - sample.ram) // 100,
    )
    state = SampleAnalyzer(sample.celsius).analyze(profile, telemetry, foreground, timestamp=clock.now)
    budget = ResourceBudgeter().calculate(profile, state, foreground_activity=foreground, timestamp=clock.now)
    guard = policy.decide(state, foreground_activity=foreground)
    # A hypothetical heavy batch with no model requirement. Keeping this field
    # explicit prevents the separate model-size rule dominating the comparison.
    workload = {**_workload("comparison", heavy=True), "model_size": "NONE", "estimated_cpu": "MEDIUM", "estimated_gpu": "NONE", "estimated_vram_mb": 0}
    admission = AdmissionController().evaluate_request(
        workload_profile=workload, resource_budget=budget, runtime_state=state,
        active_tasks=[], task_priority=workload["priority"], hardware_profile=profile,
        evaluation_time=clock.now.isoformat(),
    )
    steps = [{"step_id": step, "status": "pending", "priority": workload["priority"],
              "dependencies": list(STEPS[max(0, i-1):i])} for i, step in enumerate(STEPS)]
    order = []
    for step in steps:
        result = scheduler.schedule({"steps": steps, "runtime_context": {
            "admission_decisions": {s: admission for s in STEPS},
            "resource_budget": budget.to_dict(),
        }})
        selected = result["next_step"]
        if not selected:
            break
        if selected["step_id"] != step["step_id"]:
            raise RuntimeError("Unexpected dependency order")
        order.append(selected["step_id"])
        step["status"] = "completed"  # Preview only. Nothing is dispatched.
    return {
        "cpu": sample.cpu, "gpu": sample.gpu, "ram": sample.ram, "celsius": sample.celsius,
        "state": state.primary_state.value, "workers": budget.workers.max_concurrent,
        "admission": admission.decision.value, "reason": admission.reason,
        "priority": workload["priority"], "guard": guard.mode.value,
        "preference": guard.preferred_model, "order": order,
    }


def checkpoint_trace():
    clock = FakeClock()
    task = _running_task("comparison", clock)
    controller = TaskPreemptionController(clock=lambda: clock.now)
    controller.request_pause(task)
    task.set_safe_pause_point(True)
    saved = controller.create_checkpoint(task).checkpoint
    if not saved or not controller.mark_paused(task).ok:
        raise RuntimeError("Unable to save at the first step boundary")
    paused = task.snapshot()
    clock.advance(30)
    if not controller.resume_task(task).ok:
        raise RuntimeError("Unable to resume")
    resumed = task.snapshot()
    return {
        "steps": paused.progress.completed_steps,
        "paused": paused.runtime_status.value,
        "resumed": resumed.runtime_status.value,
        "same_checkpoint": resumed.current_checkpoint.checkpoint_id == saved.checkpoint_id,
    }


def replay():
    cases = {}
    with authorized_test_runtime(Settings()) as runtime:
        for key, sample in SAMPLES.items():
            clock = FakeClock()
            guard = GamingRuntimePolicy(stable_recovery_observations=2)
            if key == "recovery":
                evaluate(clock, SAMPLES["gaming"], guard, runtime.scheduler)
                clock.advance(5)
            cases[key] = evaluate(clock, sample, guard, runtime.scheduler)
            if key == "recovery":
                clock.advance(30)
                cases[key]["second_guard"] = evaluate(clock, sample, guard, runtime.scheduler)["guard"]
    return {"cases": cases, "checkpoint": checkpoint_trace()}


def script():
    return ("// SPDX-License-Identifier: MPL-2.0\n// Generated by background.py\n"
            "const snapshot = " + json.dumps(replay(), indent=2) + ";\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="replace the offline policy replay")
    if parser.parse_args().write:
        OUTPUT.write_text(script(), encoding="utf-8", newline="\n")
    else:
        print(json.dumps(replay(), indent=2))
