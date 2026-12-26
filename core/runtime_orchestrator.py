# SPDX-License-Identifier: MPL-2.0
"""Deterministic coordination of existing Adaptive Runtime decisions.

This module never executes an action. It only validates and combines decisions.
"""
from __future__ import annotations

import sys
from collections import deque
from copy import deepcopy
from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from threading import RLock
from typing import Any, Callable, Mapping

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from schemas.runtime_action_plan_schema import RuntimeActionPlan


_REJECTIONS = {"REJECT", "REJECT_TEMPORARILY", "REJECT_UNSUPPORTED"}
_RUN_DECISIONS = {"RUN", "RUN_FULL", "RUN_BALANCED", "RUN_REDUCED"}
_VOICE = {"FULL_VOICE", "SHORT_VOICE"}
_LOAD_ACTIONS = {"LOAD", "REUSE"}


class RuntimeOrchestrator:
    """Thread-safe, bounded, in-memory action-plan coordinator."""

    def __init__(self, *, history_limit: int = 100, clock: Callable[[], datetime] | None = None) -> None:
        if isinstance(history_limit, bool) or int(history_limit) < 1:
            raise ValueError("history_limit must be a positive integer")
        self._history: deque[RuntimeActionPlan] = deque(maxlen=int(history_limit))
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._lock = RLock()
        self._shutdown = False

    def create_plan(
        self, *, runtime_state: Any, resource_budget: Any, admission_decision: Any,
        quality_profile: Any, modality_decision: Any, governor_recommendation: Any = None,
        dynamic_priorities: Any = None, model_lifecycle_recommendation: Any = None,
        preemption_recommendation: Any = None, scheduler_feedback: Any = None,
        executor_feedback: Any = None, telemetry_snapshot: Any = None,
        workload_profile: Any = None, text_only_mode: bool = False,
        gaming_policy: Any = None, memory_pressure_decision: Any = None,
        power_thermal_decision: Any = None,
        teaching_runtime_profile: Any = None,
    ) -> RuntimeActionPlan:
        """Combine supplied outputs without re-running any upstream analysis."""
        with self._lock:
            if self._shutdown:
                raise RuntimeError("runtime orchestrator is shut down")
            sources = {name: _payload(value) for name, value in {
                "telemetry_snapshot": telemetry_snapshot, "runtime_state": runtime_state,
                "workload_profile": workload_profile, "resource_budget": resource_budget,
                "governor_recommendation": governor_recommendation, "dynamic_priorities": dynamic_priorities,
                "admission_decision": admission_decision, "quality_profile": quality_profile,
                "modality_decision": modality_decision, "model_lifecycle_recommendation": model_lifecycle_recommendation,
                "preemption_recommendation": preemption_recommendation,
                "gaming_policy": gaming_policy, "memory_pressure_decision": memory_pressure_decision,
                "power_thermal_decision": power_thermal_decision,
                "teaching_runtime_profile": teaching_runtime_profile,
            }.items() if value is not None}

            state = _required_value(sources["runtime_state"], "primary_state", "runtime_state", "state")
            budget = _required_value(sources["resource_budget"], "budget_level", "runtime_budget", "resource_budget_id")
            admission = _required_value(sources["admission_decision"], "decision", "admission")
            quality = _required_value(sources["quality_profile"], "profile_id", "overall_quality_level", "quality_profile")
            quality_level = _value(sources["quality_profile"], "overall_quality_level", default=quality)
            communication = _required_value(sources["modality_decision"], "selected_modality", "communication_mode")
            reasons = _collect_reasons(sources)
            scheduler = _payload(scheduler_feedback) if scheduler_feedback is not None else {}
            executor = _payload(executor_feedback) if executor_feedback is not None else {}
            pauses, degrades = _preemption_actions(sources.get("preemption_recommendation", {}))
            teaching = sources.get("teaching_runtime_profile", {})
            if teaching:
                degrades.extend({"task_id": "interactive_teaching", "action": "DEGRADE", "reason": action}
                                for action in teaching.get("degradation_actions", []))
                if teaching.get("pause_optional_background_work"):
                    pauses.append({"scope": "TEACHING_OPTIONAL_BACKGROUND", "action": "PAUSE", "reason": "teaching_runtime_profile"})
                if teaching.get("preserve_lesson_state"):
                    reasons.append("Teaching runtime degradation preserves lesson state.")
            model_actions = _model_actions(sources.get("model_lifecycle_recommendation"))
            gaming = sources.get("gaming_policy", {})
            if gaming.get("active"):
                pauses.extend(_action_list(gaming.get("pause_tasks", []), "pause"))
                model_actions.extend(_model_actions({"model_actions": gaming.get("model_actions", [])}))
                reasons.append("Gaming / heavy foreground policy constrained assistant-owned runtime work.")
            memory = sources.get("memory_pressure_decision", {})
            memory_actions = set(str(item) for item in memory.get("recommended_actions", []))
            model_actions.extend(_model_actions({"model_actions": memory.get("model_evictions", [])}))
            if "PAUSE_BACKGROUND_TASKS" in memory_actions:
                pauses.append({"scope": "BACKGROUND", "action": "PAUSE", "reason": "memory_pressure"})
            if "STOP_OPTIONAL_MAINTENANCE" in memory_actions:
                pauses.append({"scope": "OPTIONAL_MAINTENANCE", "action": "PAUSE", "reason": "memory_pressure"})
            if "REJECT_HEAVY_WORKLOADS" in memory_actions and admission not in _REJECTIONS:
                admission = "REJECT_TEMPORARILY"
                reasons.append("Memory pressure policy rejects new heavy workloads.")
            if "ENTER_CRITICAL_RUNTIME_MODE" in memory_actions:
                state = "CRITICAL"
                reasons.append("Memory pressure policy publishes CRITICAL runtime state.")

            if admission in _REJECTIONS:
                scheduler_instruction = str(_value(scheduler, "decision", "action", "recommendation", default="")).upper()
                if scheduler_instruction in _RUN_DECISIONS:
                    scheduler = dict(scheduler)
                    scheduler["decision"] = "DO_NOT_RUN"
                    scheduler["conflict_override"] = "Admission rejection takes precedence"
                degrades = []
                reasons.append("Admission rejection prevents a run instruction.")
            if state == "CRITICAL" and quality_level == "FULL":
                quality = "MINIMAL"
                reasons.append("CRITICAL runtime state overrides FULL quality to MINIMAL.")
            if text_only_mode and communication in _VOICE:
                communication = "TEXT_PANEL"
                reasons.append("Text-only mode overrides voice communication to TEXT_PANEL.")
            model_actions = _filter_model_actions(model_actions, sources.get("governor_recommendation", {}), reasons)

            plan = RuntimeActionPlan(
                runtime_state=state, runtime_budget=budget, admission=admission,
                quality_profile=quality, communication_mode=communication,
                pause_tasks=pauses, degrade_tasks=degrades, model_actions=model_actions,
                scheduler_feedback=scheduler, executor_feedback=executor,
                reasons=list(dict.fromkeys(reasons)), timestamp=_iso(self._clock()), source_decisions=sources,
            )
            self._history.append(plan)
            return plan

    @property
    def current_plan(self) -> RuntimeActionPlan | None:
        with self._lock:
            return self._history[-1] if self._history else None

    @property
    def previous_plan(self) -> RuntimeActionPlan | None:
        with self._lock:
            return self._history[-2] if len(self._history) > 1 else None

    @property
    def decision_reasons(self) -> tuple[str, ...]:
        plan = self.current_plan
        return tuple(plan.reasons) if plan else ()

    def history(self) -> tuple[RuntimeActionPlan, ...]:
        with self._lock:
            return tuple(self._history)

    def shutdown(self) -> None:
        """Reject future plans while retaining history for final inspection."""
        with self._lock:
            self._shutdown = True

    def __enter__(self) -> "RuntimeOrchestrator":
        return self

    def __exit__(self, *_: Any) -> None:
        self.shutdown()


def _payload(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if hasattr(value, "to_dict"):
        value = value.to_dict()
    elif is_dataclass(value):
        value = asdict(value)
    if not isinstance(value, Mapping):
        raise TypeError(f"decision input must be a mapping or dataclass, got {type(value).__name__}")
    return _json_safe(deepcopy(dict(value)))


def _value(data: Mapping[str, Any], *keys: str, default: Any = None) -> Any:
    for key in keys:
        if key in data and data[key] is not None:
            value = data[key]
            return value.value if isinstance(value, Enum) else str(value) if not isinstance(value, (dict, list)) else value
    return default


def _required_value(data: Mapping[str, Any], *keys: str) -> str:
    value = _value(data, *keys)
    if value is None or not str(value).strip():
        raise ValueError(f"required upstream decision field missing; expected one of: {', '.join(keys)}")
    return str(value).upper()


def _collect_reasons(sources: Mapping[str, Mapping[str, Any]]) -> list[str]:
    result: list[str] = []
    for name in sorted(sources):
        data = sources[name]
        values = data.get("reasons", data.get("reason", []))
        if isinstance(values, str):
            values = [values]
        if isinstance(values, list):
            result.extend(str(item) for item in values if str(item).strip())
    return result


def _preemption_actions(data: Mapping[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    pauses = data.get("pause_tasks", [])
    degrades = data.get("degrade_tasks", [])
    return (_action_list(pauses, "pause"), _action_list(degrades, "degrade"))


def _action_list(values: Any, action: str) -> list[dict[str, Any]]:
    if values is None:
        return []
    if not isinstance(values, list):
        raise ValueError(f"{action}_tasks recommendation must be a list")
    return [dict(item) if isinstance(item, Mapping) else {"task_id": str(item), "action": action.upper()} for item in values]


def _model_actions(data: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    if not data:
        return []
    values = data.get("model_actions") if "model_actions" in data else [data]
    if not isinstance(values, list):
        raise ValueError("model_actions must be a list")
    return [dict(item) for item in values if isinstance(item, Mapping)]


def _filter_model_actions(actions: list[dict[str, Any]], governor: Mapping[str, Any], reasons: list[str]) -> list[dict[str, Any]]:
    limits = governor.get("limits", {}) if isinstance(governor.get("limits", {}), Mapping) else {}
    maximum = str(limits.get("maximum_model_tier", limits.get("model_tier", governor.get("maximum_model_tier", "")))).upper()
    disallowed = set(str(item) for item in governor.get("disallowed_model_ids", []))
    result = []
    for action in actions:
        verb = str(action.get("action", "")).upper()
        model_id = action.get("selected_model_id") or action.get("requested_model_id") or action.get("model_id")
        blocked = verb in _LOAD_ACTIONS and (str(model_id) in disallowed or maximum == "NONE")
        if blocked:
            replacement = dict(action)
            replacement.update({"action": "NONE", "blocked_by": "resource_governor"})
            result.append(replacement)
            reasons.append(f"Resource Governor blocked loading model {model_id or '<unspecified>'}.")
        else:
            result.append(action)
    return result


def _json_safe(value: Any) -> Any:
    if isinstance(value, Enum): return value.value
    if isinstance(value, dict): return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)): return [_json_safe(v) for v in value]
    if isinstance(value, datetime): return _iso(value)
    return value


def _iso(value: datetime) -> str:
    if value.tzinfo is None: value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _manual_self_test() -> None:
    fixed = lambda: datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    orchestrator = RuntimeOrchestrator(history_limit=2, clock=fixed)
    args = dict(runtime_state={"primary_state": "CRITICAL", "reasons": ["High GPU pressure"]},
                resource_budget={"resource_budget_id": "REDUCED"},
                admission_decision={"decision": "REJECT_TEMPORARILY", "reason": "Pressure"},
                quality_profile={"profile_id": "FULL", "overall_quality_level": "FULL"},
                modality_decision={"selected_modality": "FULL_VOICE", "reasons": ["Requested"]},
                governor_recommendation={"limits": {"maximum_model_tier": "NONE"}},
                model_lifecycle_recommendation={"action": "LOAD", "selected_model_id": "heavy"},
                scheduler_feedback={"decision": "RUN"}, text_only_mode=True)
    first = orchestrator.create_plan(**args)
    second = orchestrator.create_plan(**args)
    assert first.to_json() == second.to_json()
    assert first.quality_profile == "MINIMAL" and first.communication_mode == "TEXT_PANEL"
    assert first.scheduler_feedback["decision"] == "DO_NOT_RUN"
    assert first.model_actions[0]["action"] == "NONE"
    assert len(orchestrator.history()) == 2 and orchestrator.previous_plan is first
    orchestrator.shutdown()
    try: orchestrator.create_plan(**args)
    except RuntimeError: pass
    else: raise AssertionError("shutdown did not reject a new plan")
    print("Runtime orchestrator deterministic self-test: PASS")


if __name__ == "__main__":
    _manual_self_test()
