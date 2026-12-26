# SPDX-License-Identifier: MPL-2.0
"""New fixture harness for four original decision components. No executor."""
import json
from datetime import datetime, timezone
from core.dynamic_priority_manager import DynamicPriorityManager, TaskPriorityInput, PriorityClass
from core.admission_controller import evaluate_request
from core.execution_strategy_engine import ExecutionStrategyEngine
from core.runtime_orchestrator import RuntimeOrchestrator

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
BUDGET = dict(budget_level="STANDARD", cpu=dict(assistant_max_percent=80),
              ram=dict(assistant_max_mb=8192), vram=dict(assistant_max_mb=4096),
              workers=dict(max_concurrent=2), heavy_tasks=dict(max_heavy_tasks=1),
              models=dict(maximum_model_tier="MEDIUM"))
WORK = dict(workload_type="TASK", estimated_cpu="MEDIUM", estimated_ram_mb=2048,
            concurrency_class="HEAVY", degradable=True, model_size="SMALL")

def scenario(state="NORMAL", **overrides):
    work = {**WORK, **overrides}
    runtime = dict(primary_state=state)
    task = TaskPriorityInput("index", PriorityClass.BACKGROUND_TASK, NOW,
                             estimated_ram_mb=2048, runtime_state=state)
    priority = DynamicPriorityManager().evaluate(task, now=NOW)
    admission = evaluate_request(workload_profile=work, resource_budget=BUDGET,
        runtime_state=runtime, active_tasks=[], task_priority=priority,
        hardware_profile={}, evaluation_time=NOW.isoformat())
    with RuntimeOrchestrator(clock=lambda: NOW) as planner:
        return planner.create_plan(runtime_state=runtime, resource_budget=BUDGET,
            admission_decision=admission, dynamic_priorities=priority,
            quality_profile={"profile_id":"FULL"}, modality_decision={"selected_modality":"FULL_VOICE"},
            text_only_mode=True, scheduler_feedback={"decision":"RUN"}, workload_profile=work)

def trace():
    for state in ("NORMAL","THERMAL_PRESSURE","CRITICAL","MEMORY_PRESSURE","GAMING"):
        p = scenario(state)
        yield dict(state=state, score=p.source_decisions["dynamic_priorities"]["numeric_score"],
                   admission=p.admission, feedback=p.scheduler_feedback["decision"],
                   quality=p.quality_profile, channel=p.communication_mode, reasons=p.reasons)

if __name__ == "__main__":
    print(json.dumps(list(trace()), indent=2))

