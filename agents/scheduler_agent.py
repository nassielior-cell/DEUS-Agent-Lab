# SPDX-License-Identifier: MPL-2.0
from __future__ import annotations

import copy
from dataclasses import asdict, is_dataclass
from enum import Enum
from typing import Any

from lab_support import Settings
import logging

logger = logging.getLogger(__name__)
from lab_support import (
    ResourceControlAuthorityBinding,
    ResourceControlPlane,
)
from core.runtime_action_metadata import metadata_for_step
from schemas.runtime_safety_schema import AdmissionBoundary, RuntimeAdmissionRequest


class SchedulerAgent:
    """Choose ready work within decisions and limits supplied by runtime services."""

    BLOCKING_STATUSES = {"failed", "blocked"}
    ADMITTED = {"RUN_FULL", "RUN_BALANCED", "RUN_REDUCED", "PAUSE_OTHER_TASK"}
    REJECTED = {"REJECT_TEMPORARILY", "REJECT_UNSUPPORTED", "REQUIRE_USER_CHOICE"}
    PRIORITY_ORDER = {
        "CRITICAL_SYSTEM": 700,
        "SECURITY": 600,
        "USER_INTERACTIVE": 500,
        "FOREGROUND_TASK": 400,
        "BACKGROUND_TASK": 300,
        "MAINTENANCE": 200,
        "OPTIONAL": 100,
    }

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._resource_control: ResourceControlPlane | None = None
        self._resource_control_binding: ResourceControlAuthorityBinding | None = None
        self._runtime_safety: Any | None = None
        logger.info("Scheduler loaded")

    def bind_resource_control(self, authority: Any) -> None:
        if type(authority) is not ResourceControlPlane:
            raise ValueError("exact ResourceControlPlane authority is required")
        if self._resource_control is not None and self._resource_control is not authority:
            raise RuntimeError("scheduler_resource_control_authority_already_bound")
        if self._resource_control is authority:
            return
        self._resource_control = authority
        self._resource_control_binding = authority.create_authority_binding("scheduler")

    def bind_runtime_safety(self, authority: Any) -> None:
        if not callable(getattr(authority, "final_admission", None)):
            raise ValueError("runtime_safety_authority_required")
        if self._runtime_safety is not None and self._runtime_safety is not authority:
            raise RuntimeError("scheduler_runtime_safety_authority_already_bound")
        self._runtime_safety = authority

    def schedule(self, plan_or_queue_state: dict[str, Any]) -> dict[str, Any]:
        """Return a read-only scheduling decision for plan or queue state data."""
        logger.info("Scheduler received queue/runtime state")
        steps = self._extract_steps(plan_or_queue_state)
        context = self._runtime_context(plan_or_queue_state)
        status_by_id = {
            step.get("step_id"): str(step.get("status") or "").strip().lower()
            for step in steps if step.get("step_id")
        }

        ready: list[dict[str, Any]] = []
        waiting: list[dict[str, Any]] = []
        blocked: list[dict[str, Any]] = []
        completed: list[dict[str, Any]] = []
        failed: list[dict[str, Any]] = []
        postponed: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []
        decisions: list[dict[str, Any]] = []

        paused_ids = set(context.get("paused_tasks") or [])
        for index, source in enumerate(steps):
            step = copy.deepcopy(source)
            step_id = step.get("step_id")
            status = str(step.get("status") or "").strip().lower()
            is_paused = status == "paused" or step_id in paused_ids

            if status == "completed":
                completed.append(step)
                continue
            if status == "failed":
                failed.append(step)
                continue
            if status == "blocked":
                blocked.append(step)
                continue
            if status != "pending" and not is_paused:
                continue

            dep_statuses = self._dependency_statuses(step, status_by_id)
            blockers = [d for d, s in dep_statuses.items() if s in self.BLOCKING_STATUSES or s == "missing"]
            if blockers:
                step["blocked_by"] = blockers
                blocked.append(step)
                continue
            waiting_on = [d for d, s in dep_statuses.items() if s != "completed"]
            if waiting_on:
                step["waiting_on"] = waiting_on
                waiting.append(step)
                decisions.append(self._decision("dependency_wait", step_id, waiting_on=waiting_on))
                logger.info(f"Scheduler dependency wait: {step_id}; waiting_on={waiting_on}")
                continue

            admission = self._value_for_step(context, step, "admission_decisions", "admission_decision")
            admission_name = self._admission_name(admission)
            if admission_name in self.REJECTED or admission_name == "QUEUE":
                step["admission_decision"] = admission_name
                rejected.append(step)
                decisions.append(self._decision("admission_rejection", step_id, admission_decision=admission_name))
                logger.info(f"Scheduler admission rejection: {step_id}; decision={admission_name}")
                continue

            if self._resource_control is None:
                step["admission_decision"] = "REJECT"
                step["resource_control_status"] = "RESOURCE_CONTROL_UNAVAILABLE"
                step["resource_control_reason"] = (
                    "authoritative_resource_control_not_bound"
                )
                rejected.append(step)
                decisions.append(
                    self._decision(
                        "resource_control_unavailable",
                        step_id,
                        admission_decision="REJECT",
                    )
                )
                continue

            if self._runtime_safety is not None:
                metadata = metadata_for_step(step)
                safety = self._runtime_safety.final_admission(
                    RuntimeAdmissionRequest(
                        runtime_session_identifier=self._runtime_safety.runtime_session_identifier,
                        action_reference=(
                            "schedule:"
                            + str(step.get("plan_id") or "unidentified")
                            + ":"
                            + str(step_id or "unidentified")
                        ),
                        action_kind=metadata.action_kind,
                        boundary=AdmissionBoundary.DISPATCH,
                        required_capability=metadata.required_capability,
                        critical_action_class=metadata.critical_action_class,
                        confirmation_token=(
                            str(step.get("critical_confirmation_token"))
                            if step.get("critical_confirmation_token") is not None
                            else None
                        ),
                        explicit_user_approval=step.get("explicit_user_approval") is True,
                        task_id=str(step.get("task_id") or step_id or "unidentified"),
                        workflow_id=str(step.get("plan_id") or "") or None,
                        queue_item_id=str(step_id or "") or None,
                        all_other_policy_allows=True,
                        expected_safety_generation=self._runtime_safety.safety_generation,
                    )
                )
                step["runtime_safety_decision"] = safety.to_dict()
                if not safety.allowed:
                    step["admission_decision"] = "REJECT"
                    step["runtime_safety_status"] = "REJECTED"
                    rejected.append(step)
                    decisions.append(
                        self._decision(
                            "runtime_safety_rejection",
                            step_id,
                            reason=safety.reason_code,
                        )
                    )
                    continue

            if self._resource_control is not None:
                try:
                    grant = self._resource_control.authorize_step(
                        step,
                        authority_binding=self._resource_control_binding,
                    )
                    control_decision = grant.decision.to_dict()
                    control_outcome = str(
                        control_decision.get("admission_outcome") or ""
                    ).upper()
                    step["resource_control_decision"] = control_decision
                    step["resource_control_context"] = copy.deepcopy(
                        grant.runtime_context
                    )
                    step["runtime_resource_budget"] = copy.deepcopy(
                        grant.resource_budget
                    )
                    step["workload_profile"] = copy.deepcopy(grant.workload_profile)
                    if grant.token is not None:
                        step["resource_control_admission_token"] = (
                            grant.token.to_dict()
                        )
                except Exception as exc:
                    step["admission_decision"] = "REJECT"
                    step["resource_control_status"] = "REJECTED"
                    rejected.append(step)
                    decisions.append(
                        self._decision(
                            "resource_control_failure",
                            step_id,
                            reason=type(exc).__name__,
                        )
                    )
                    continue
                if control_outcome == "QUEUE":
                    step["postponed_reason"] = "authoritative resource control queued work"
                    step["resource_control_status"] = "QUEUED"
                    postponed.append(step)
                    decisions.append(
                        self._decision("resource_control_queue", step_id)
                    )
                    continue
                if control_outcome in {"REJECT", "CANCEL"}:
                    step["admission_decision"] = control_outcome
                    step["resource_control_status"] = (
                        "CANCELLED" if control_outcome == "CANCEL" else "REJECTED"
                    )
                    rejected.append(step)
                    decisions.append(
                        self._decision(
                            "resource_control_rejection",
                            step_id,
                            admission_decision=control_outcome,
                        )
                    )
                    continue
                if control_outcome not in {"ADMIT", "REDUCE"} or grant.token is None:
                    step["admission_decision"] = "REJECT"
                    step["resource_control_status"] = "REJECTED"
                    rejected.append(step)
                    decisions.append(
                        self._decision("resource_control_missing_token", step_id)
                    )
                    continue
                step["resource_control_status"] = (
                    "REDUCED" if control_outcome == "REDUCE" else "ADMITTED"
                )

            fits, limitation = self._fits_budget(step, context)
            if not fits:
                self._resource_control.revoke_token(
                    grant.token.token_id, reason="scheduler_budget_postponed"
                )
                step.pop("resource_control_admission_token", None)
                step["resource_control_status"] = "POSTPONED"
                step["postponed_reason"] = limitation
                postponed.append(step)
                decisions.append(self._decision("budget_limitation", step_id, reason=limitation))
                logger.info(f"Scheduler postponed task: {step_id}; budget limitation={limitation}")
                continue

            step["_scheduler_order"] = index
            if is_paused:
                step["resume_paused_task"] = True
            ready.append(step)

        ready.sort(key=lambda item: self._rank(item, context), reverse=True)
        for step in ready:
            step.pop("_scheduler_order", None)
        next_step = copy.deepcopy(ready[0]) if ready else None
        if next_step:
            event = "resumed_paused_task" if next_step.get("resume_paused_task") else "selected_task"
            decisions.append(self._decision(event, next_step.get("step_id")))
            logger.info(f"Scheduler {event.replace('_', ' ')}: {next_step.get('step_id')}")

        response = {
            "agent": "scheduler", "status": "success", "next_step": next_step,
            "ready_steps": ready, "waiting_steps": waiting, "blocked_steps": blocked,
            "completed_steps": completed, "failed_steps": failed,
            "postponed_steps": postponed, "admission_rejected_steps": rejected,
            "scheduler_decisions": decisions,
            "reason": self._reason(next_step, ready, waiting, blocked, completed, failed, postponed, rejected, len(steps)),
            "execution_policy": {
                "executes_actions": False, "calls_router": False, "calls_target_agents": False,
                "requires_manager_for_execution": True,
                "reads_telemetry": self._resource_control is not None,
                "owns_resource_budget": False, "pauses_tasks": False,
                "resource_control_authority": (
                    getattr(self._resource_control, "authority_id", None)
                    if self._resource_control is not None
                    else None
                ),
            },
        }
        logger.info(f"Scheduler result: {response}")
        return response

    def handle_task(self, task: dict[str, Any]) -> dict[str, Any]:
        state = task.get("plan") or task.get("queue_state") or task.get("state") or task.get("original_request") or {}
        if not isinstance(state, dict):
            return {"agent": "scheduler", "status": "error", "next_step": None,
                    "ready_steps": [], "waiting_steps": [], "blocked_steps": [],
                    "completed_steps": [], "failed_steps": [], "postponed_steps": [],
                    "admission_rejected_steps": [], "scheduler_decisions": [],
                    "reason": "Scheduler expected a dict plan or queue state.",
                    "execution_policy": {"executes_actions": False, "calls_router": False,
                                         "calls_target_agents": False, "requires_manager_for_execution": True}}
        return self.schedule(state)

    @staticmethod
    def _extract_steps(state: dict[str, Any]) -> list[dict[str, Any]]:
        if isinstance(state.get("steps"), list):
            result = []
            for source in state["steps"]:
                if isinstance(source, dict):
                    step = copy.deepcopy(source)
                    step.setdefault("plan_id", state.get("plan_id"))
                    result.append(step)
            return result
        result: list[dict[str, Any]] = []
        for plan in state.get("plans") or []:
            if not isinstance(plan, dict):
                continue
            for source in plan.get("steps") or []:
                if isinstance(source, dict):
                    step = copy.deepcopy(source)
                    step.setdefault("plan_id", plan.get("plan_id"))
                    result.append(step)
        return result

    @classmethod
    def _runtime_context(cls, state: dict[str, Any]) -> dict[str, Any]:
        nested = cls._plain(state.get("runtime_context") or {})
        context = dict(nested) if isinstance(nested, dict) else {}
        for key in ("admission_decisions", "runtime_resource_budget", "resource_budget", "runtime_state",
                    "current_concurrency", "paused_tasks", "priority_decisions", "starvation_protection",
                    "user_waiting", "estimated_workload_costs"):
            if key in state:
                context[key] = cls._plain(state[key])
        return context

    @classmethod
    def _value_for_step(cls, context: dict[str, Any], step: dict[str, Any], map_key: str, field: str) -> Any:
        if field in step:
            return cls._plain(step[field])
        values = context.get(map_key) or {}
        if isinstance(values, dict):
            return cls._plain(values.get(step.get("step_id")))
        return None

    @classmethod
    def _admission_name(cls, value: Any) -> str:
        if value is None:
            return "LEGACY_UNSPECIFIED"
        if isinstance(value, dict):
            value = value.get("decision") or value.get("status")
        return cls._name(value)

    @classmethod
    def _fits_budget(cls, step: dict[str, Any], context: dict[str, Any]) -> tuple[bool, str]:
        budget = context.get("runtime_resource_budget") or context.get("resource_budget") or {}
        budget = cls._plain(budget)
        current = context.get("current_concurrency") or 0
        current = cls._plain(current)
        costs = context.get("estimated_workload_costs") or {}
        cost = cls._plain(step.get("estimated_workload_cost") or (costs.get(step.get("step_id")) if isinstance(costs, dict) else {}) or {})
        if not isinstance(budget, dict):
            return True, ""
        workers = current if isinstance(current, (int, float)) else current.get(
            "workers", current.get("current_workers", current.get("current", 0))
        )
        max_workers = cls._nested(budget, "workers", "max_concurrent")
        concurrency_class = cls._name(cost.get("concurrency_class") or step.get("concurrency_class")) if isinstance(cost, dict) else ""
        priority = cls._priority_name(step, context)
        lightweight_interactive = concurrency_class == "LIGHTWEIGHT" and priority == "USER_INTERACTIVE"
        if max_workers is not None and workers >= max_workers and not lightweight_interactive:
            return False, "maximum worker concurrency reached"
        heavy = concurrency_class in {"HEAVY", "EXCLUSIVE"} or (isinstance(cost, dict) and cost.get("heavy") is True)
        heavy_now = current.get("heavy_tasks", 0) if isinstance(current, dict) else 0
        max_heavy = cls._nested(budget, "heavy_tasks", "max_heavy_tasks")
        if heavy and max_heavy is not None and heavy_now >= max_heavy:
            return False, "maximum heavy-task concurrency reached"
        ram = cost.get("estimated_ram_mb", cost.get("ram_mb", 0)) if isinstance(cost, dict) else 0
        used_ram = current.get("ram_mb", 0) if isinstance(current, dict) else 0
        max_ram = cls._nested(budget, "ram", "assistant_max_mb")
        if max_ram is not None and used_ram + (ram or 0) > max_ram:
            return False, "estimated RAM cost exceeds current budget"
        if isinstance(cost, dict) and cost.get("within_budget") is False:
            return False, str(cost.get("budget_reason") or "upstream cost assessment exceeds current budget")
        return True, ""

    @classmethod
    def _rank(cls, step: dict[str, Any], context: dict[str, Any]) -> tuple[int, int, int, int]:
        decision = cls._value_for_step(context, step, "priority_decisions", "priority_decision")
        numeric = decision.get("numeric_score") if isinstance(decision, dict) else None
        base = int(numeric) if isinstance(numeric, (int, float)) else cls.PRIORITY_ORDER.get(cls._priority_name(step, context), 0)
        starvation_input = context.get("starvation_protection")
        starvation = bool(
            step.get("starvation_protection")
            or (isinstance(decision, dict) and decision.get("starvation_protection_applied"))
            or cls._task_flag(starvation_input, step.get("step_id"))
        )
        waiting_input = context.get("user_waiting")
        waiting = bool(step.get("user_waiting") or cls._task_flag(waiting_input, step.get("step_id")))
        return base, int(starvation), int(waiting), -int(step.get("_scheduler_order", 0))

    @classmethod
    def _priority_name(cls, step: dict[str, Any], context: dict[str, Any]) -> str:
        decision = cls._value_for_step(context, step, "priority_decisions", "priority_decision")
        value = decision.get("assigned_priority") if isinstance(decision, dict) else None
        return cls._name(value or step.get("priority") or step.get("priority_class"))

    @staticmethod
    def _dependency_statuses(step: dict[str, Any], statuses: dict[Any, str]) -> dict[str, str]:
        dependencies = step.get("dependencies") or []
        if not isinstance(dependencies, list):
            return {}
        return {str(dep): statuses.get(dep, "missing") for dep in dependencies}

    @staticmethod
    def _nested(data: dict[str, Any], group: str, key: str) -> Any:
        value = data.get(group)
        return value.get(key) if isinstance(value, dict) else None

    @staticmethod
    def _decision(event: str, step_id: Any, **details: Any) -> dict[str, Any]:
        return {"event": event, "step_id": step_id, **details}

    @staticmethod
    def _task_flag(value: Any, step_id: Any) -> bool:
        if value is True:
            return True
        if isinstance(value, dict):
            return bool(value.get(step_id))
        if isinstance(value, (list, tuple, set)):
            return step_id in value
        return False

    @classmethod
    def _plain(cls, value: Any) -> Any:
        if is_dataclass(value):
            return cls._plain(asdict(value))
        if isinstance(value, Enum):
            return value.value
        if isinstance(value, dict):
            return {key: cls._plain(item) for key, item in value.items()}
        if isinstance(value, (list, tuple, set)):
            return [cls._plain(item) for item in value]
        return value

    @staticmethod
    def _name(value: Any) -> str:
        if isinstance(value, Enum):
            value = value.value
        return str(value or "").strip().upper()

    @staticmethod
    def _reason(next_step: dict[str, Any] | None, ready: list[dict[str, Any]], waiting: list[dict[str, Any]],
                blocked: list[dict[str, Any]], completed: list[dict[str, Any]], failed: list[dict[str, Any]],
                postponed: list[dict[str, Any]], rejected: list[dict[str, Any]], total: int) -> str:
        if total == 0: return "No steps were provided to schedule."
        if next_step:
            prefix = "Resumed" if next_step.get("resume_paused_task") else "Selected"
            return f"{prefix} {next_step.get('step_id')} from dependency-ready, admitted work within the runtime budget."
        if len(completed) == total: return "Plan is complete; all steps are completed."
        if postponed: return "No step fits the current runtime resource budget."
        if rejected: return "No admitted step is currently runnable."
        if blocked and not ready: return "No step is ready; pending work is blocked by failed, blocked, or missing dependencies."
        if waiting and not ready: return "No step is ready yet; pending work is waiting for dependencies to complete."
        if failed: return "No step is ready; one or more steps failed."
        return "No executable pending step was found."
