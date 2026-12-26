# SPDX-License-Identifier: MPL-2.0
import pytest

from lab_support import Settings
from lab_support import authorized_test_runtime


@pytest.fixture
def scheduler():
    with authorized_test_runtime(Settings()) as test_runtime:
        yield test_runtime.scheduler


def step(step_id, *, status="pending", deps=None, priority="BACKGROUND_TASK", concurrency="STANDARD"):
    return {"step_id": step_id, "status": status, "dependencies": deps or [],
            "priority_class": priority, "estimated_workload_cost": {"concurrency_class": concurrency}}


def test_interactive_is_selected_before_maintenance(scheduler):
    result = scheduler.schedule({"steps": [step("maintenance", priority="MAINTENANCE"),
                                                  step("chat", priority="USER_INTERACTIVE", concurrency="LIGHTWEIGHT")]})
    assert result["next_step"]["step_id"] == "chat"


def test_heavy_tasks_respect_allowed_concurrency(scheduler):
    state = {"steps": [step(str(i), concurrency="HEAVY") for i in range(3)],
             "runtime_resource_budget": {"workers": {"max_concurrent": 2}, "heavy_tasks": {"max_heavy_tasks": 2}},
             "current_concurrency": {"workers": 2, "heavy_tasks": 2}}
    result = scheduler.schedule(state)
    assert result["next_step"] is None
    assert len(result["postponed_steps"]) == 3


def test_admission_rejection_is_skipped(scheduler):
    state = {"steps": [step("no"), step("yes")],
             "admission_decisions": {"no": {"decision": "REJECT_TEMPORARILY"}, "yes": {"decision": "RUN_FULL"}}}
    result = scheduler.schedule(state)
    assert result["next_step"]["step_id"] == "yes"
    assert result["admission_rejected_steps"][0]["step_id"] == "no"


def test_paused_task_returns_when_resources_recover(scheduler):
    state = {"steps": [step("paused", status="paused", priority="USER_INTERACTIVE")],
             "paused_tasks": ["paused"], "runtime_resource_budget": {"workers": {"max_concurrent": 1}},
             "current_concurrency": 0}
    result = scheduler.schedule(state)
    assert result["next_step"]["step_id"] == "paused"
    assert result["next_step"]["resume_paused_task"] is True


def test_dependency_chain_order_is_preserved(scheduler):
    items = [step("a"), step("b", deps=["a"], priority="USER_INTERACTIVE"), step("c", deps=["b"])]
    first = scheduler.schedule({"steps": items})
    assert first["next_step"]["step_id"] == "a"
    items[0]["status"] = "completed"
    second = scheduler.schedule({"steps": items})
    assert second["next_step"]["step_id"] == "b"
