# SPDX-License-Identifier: MPL-2.0
"""Pure, deterministic admission decisions. No scheduling or execution occurs."""
from __future__ import annotations

import sys
from dataclasses import asdict, is_dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Mapping, Sequence

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from schemas.admission_decision_schema import AdmissionDecision, AdmissionDecisionType


LEVEL_COST = {"NONE": 0, "LOW": 15, "MEDIUM": 35, "HIGH": 65, "VERY_HIGH": 90}
HEAVY_CLASSES = {"HEAVY", "EXCLUSIVE"}
HIGH_PRIORITIES = {"CRITICAL_SYSTEM", "SECURITY", "USER_INTERACTIVE", "FOREGROUND_TASK"}
LOW_PRIORITIES = {"BACKGROUND_TASK", "MAINTENANCE", "OPTIONAL"}
MODEL_ORDER = {"NONE": 0, "SMALL": 1, "MEDIUM": 2, "LARGE": 3, "VERY_LARGE": 4, "UNKNOWN": 99}


class AdmissionController:
    """Evaluate whether a workload may start, without changing runtime state."""

    def evaluate_request(
        self,
        *,
        workload_profile: Any,
        resource_budget: Any,
        runtime_state: Any,
        active_tasks: Sequence[Any] | None,
        task_priority: Any,
        hardware_profile: Any,
        user_runtime_preferences: Any | None = None,
        evaluation_time: str | None = None,
    ) -> AdmissionDecision:
        workload = _data(workload_profile)
        budget = _data(resource_budget)
        runtime = _data(runtime_state)
        hardware = _data(hardware_profile)
        preferences = _data(user_runtime_preferences)
        tasks = [_data(task) for task in (active_tasks or [])]
        priority = _priority(task_priority, workload)
        state = _text(runtime.get("primary_state") or runtime.get("state") or budget.get("runtime_state"), "UNKNOWN")
        timestamp = str(evaluation_time if evaluation_time is not None else runtime.get("timestamp") or budget.get("timestamp") or "")
        confidence = _confidence(workload, runtime, hardware)

        def result(kind: AdmissionDecisionType, reason: str, changes: list[str] | None = None,
                   message: str = "", reevaluate: str = "") -> AdmissionDecision:
            return AdmissionDecision(kind, reason, changes or [], message, reevaluate, confidence, timestamp)

        if not workload or _text(workload.get("workload_type"), "UNKNOWN") == "UNKNOWN":
            return result(AdmissionDecisionType.REJECT_TEMPORARILY,
                          "The workload profile is unknown, so its resource and capability requirements cannot be admitted safely.",
                          ["Provide a validated workload profile with bounded resource estimates."],
                          "This workload needs a confirmed resource profile before it can start.",
                          "Reevaluate when a validated workload profile is available.")

        unsupported = _unsupported_reason(workload, hardware)
        if unsupported:
            return result(AdmissionDecisionType.REJECT_UNSUPPORTED, unsupported, [],
                          "This workload requires hardware that is not available on this system.",
                          "Reevaluate only after the required hardware capability is available.")

        demand = _demand(workload)
        remaining = _remaining(budget, tasks)
        shortages = _shortages(demand, remaining)
        is_heavy = _text(workload.get("concurrency_class")) in HEAVY_CLASSES
        is_interactive = priority in HIGH_PRIORITIES or _text(workload.get("latency_sensitivity")) in {"REALTIME", "INTERACTIVE"}
        degradable = bool(workload.get("degradable"))

        if preferences.get("allow_background_tasks") is False and priority in LOW_PRIORITIES:
            return result(AdmissionDecisionType.QUEUE, "User runtime preferences currently disable background work.", [],
                          "This background workload is waiting for background work to be enabled.",
                          "Reevaluate when background tasks are enabled.")

        model_limit = _text(_nested(budget, "models", "maximum_model_tier"), "VERY_LARGE")
        requested_model = _text(workload.get("model_size"), "NONE")
        if MODEL_ORDER.get(requested_model, 99) > MODEL_ORDER.get(model_limit, 0):
            if degradable and MODEL_ORDER.get(model_limit, 0) > 0:
                return result(AdmissionDecisionType.RUN_REDUCED, f"The requested {requested_model} model exceeds the {model_limit} model budget.",
                              [f"Use a model no larger than {model_limit}."],
                              "The workload can start with a smaller model.", "Reevaluate when the model budget increases.")
            return result(AdmissionDecisionType.REQUIRE_USER_CHOICE, f"The requested {requested_model} model exceeds the configured {model_limit} model limit.",
                          ["Choose a smaller model or change the runtime preference."],
                          "Choose a smaller model or allow a higher model tier.",
                          "Reevaluate after the model choice or preference changes.")

        if state in {"CRITICAL", "THERMAL_PRESSURE"}:
            return result(AdmissionDecisionType.REJECT_TEMPORARILY, f"Runtime state {state} does not safely permit a new workload.", [],
                          "The workload cannot start until system pressure decreases.",
                          f"Reevaluate when runtime state leaves {state}.")

        if state == "MEMORY_PRESSURE":
            if degradable:
                return result(AdmissionDecisionType.RUN_REDUCED, "Memory pressure requires a reduced memory footprint.",
                              ["Use the reduced model or quality mode.", "Keep RAM and VRAM use within the remaining budget."],
                              "The workload can start in reduced mode while memory is constrained.",
                              "Reevaluate when MEMORY_PRESSURE clears.")
            return result(AdmissionDecisionType.REJECT_TEMPORARILY, "Memory pressure leaves insufficient safety margin for this non-degradable workload.", [],
                          "The workload must wait for memory pressure to clear.", "Reevaluate when MEMORY_PRESSURE clears.")

        if state == "GAMING":
            if is_heavy or shortages or _active_heavy(tasks) >= _limit(budget, "heavy_tasks", "max_heavy_tasks", 1):
                return result(AdmissionDecisionType.QUEUE, "Gaming mode protects foreground responsiveness from an additional heavy workload.", [],
                              "The heavy workload is queued while gaming is active.", "Reevaluate when GAMING ends or heavy-task capacity becomes available.")
            return result(AdmissionDecisionType.RUN_BALANCED, "The light workload fits the budget, but gaming mode reserves foreground resources.",
                          ["Use balanced CPU, GPU, and quality limits."],
                          "The workload can start in balanced mode.", "Reevaluate when GAMING ends.")

        if shortages:
            if degradable and _can_reduce(demand, remaining):
                return result(AdmissionDecisionType.RUN_REDUCED, "Full demand exceeds the available budget, but the workload supports deterministic reduction.",
                              [f"Reduce {name} demand to the available limit." for name in shortages],
                              "The workload can start with reduced resource settings.", "Reevaluate when resource headroom increases.")
            pausable = _lower_pausable_tasks(tasks, priority)
            if is_interactive and pausable:
                ids = ", ".join(str(task.get("task_id", "unnamed")) for task in pausable)
                return result(AdmissionDecisionType.PAUSE_OTHER_TASK, "A higher-priority workload can fit after optional pausable work releases resources.",
                              [f"Pause one or more lower-priority tasks: {ids}."],
                              "Pause optional background work to start this higher-priority workload.",
                              "Reevaluate after the identified task releases its resources.")
            return result(AdmissionDecisionType.QUEUE, "The workload exceeds the currently available resource budget: " + ", ".join(shortages) + ".", [],
                          "The workload is queued until enough resources are available.", "Reevaluate when active tasks finish or the resource budget increases.")

        if state in {"BUSY", "GPU_PRESSURE", "BATTERY_SAVER"} or (is_heavy and tasks):
            return result(AdmissionDecisionType.RUN_BALANCED, f"The workload fits the budget; runtime state {state} calls for balanced limits.",
                          ["Apply balanced resource limits."], "The workload can start in balanced mode.",
                          "Reevaluate when runtime pressure changes.")
        return result(AdmissionDecisionType.RUN_FULL, "The workload fits all current resource and hardware limits.", [],
                      "The workload can start at full settings.", "Reevaluate if runtime state or resource usage changes.")


def evaluate_request(**kwargs: Any) -> AdmissionDecision:
    """Convenience API for a one-off admission evaluation."""
    return AdmissionController().evaluate_request(**kwargs)


def _data(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, Mapping):
        return {str(k): _plain(v) for k, v in value.items()}
    if hasattr(value, "to_dict"):
        return _data(value.to_dict())
    if is_dataclass(value):
        return _data(asdict(value))
    return {key: _plain(item) for key, item in vars(value).items()} if hasattr(value, "__dict__") else {}


def _plain(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value):
        return {k: _plain(v) for k, v in asdict(value).items()}
    if isinstance(value, Mapping):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def _text(value: Any, default: str = "") -> str:
    return str(value.value if isinstance(value, Enum) else value or default).strip().upper()


def _nested(data: dict[str, Any], group: str, key: str) -> Any:
    value = data.get(group, {})
    return value.get(key) if isinstance(value, dict) else None


def _limit(budget: dict[str, Any], group: str, key: str, default: float = 0) -> float:
    value = _nested(budget, group, key)
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _priority(value: Any, workload: dict[str, Any]) -> str:
    data = _data(value)
    if data:
        return _text(data.get("assigned_priority") or data.get("current_priority") or data.get("base_priority"))
    if isinstance(value, (str, Enum)):
        return _text(value)
    return _text(workload.get("priority_class"), "BACKGROUND_TASK")


def _demand(workload: dict[str, Any]) -> dict[str, float]:
    return {"cpu": float(LEVEL_COST.get(_text(workload.get("estimated_cpu")), 100)),
            "ram": float(workload.get("estimated_ram_mb") or 0),
            "vram": float(workload.get("estimated_vram_mb") or 0),
            "workers": 1.0,
            "heavy_tasks": 1.0 if _text(workload.get("concurrency_class")) in HEAVY_CLASSES else 0.0,
            "browser": 1.0 if workload.get("uses_browser") else 0.0}


def _task_demand(task: dict[str, Any]) -> dict[str, float]:
    profile = _data(task.get("workload_profile")) if task.get("workload_profile") else task
    return _demand(profile)


def _remaining(budget: dict[str, Any], tasks: list[dict[str, Any]]) -> dict[str, float]:
    limits = {"cpu": _limit(budget, "cpu", "assistant_max_percent"), "ram": _limit(budget, "ram", "assistant_max_mb"),
              "vram": _limit(budget, "vram", "assistant_max_mb"), "workers": _limit(budget, "workers", "max_concurrent"),
              "heavy_tasks": _limit(budget, "heavy_tasks", "max_heavy_tasks"), "browser": _limit(budget, "browser", "max_tabs")}
    for task in tasks:
        used = _task_demand(task)
        for key in limits:
            limits[key] -= used[key]
    return {key: max(0.0, value) for key, value in limits.items()}


def _shortages(demand: dict[str, float], remaining: dict[str, float]) -> list[str]:
    return [name for name in ("cpu", "ram", "vram", "workers", "heavy_tasks", "browser") if demand[name] > remaining[name]]


def _can_reduce(demand: dict[str, float], remaining: dict[str, float]) -> bool:
    return demand["workers"] <= remaining["workers"] and demand["heavy_tasks"] <= remaining["heavy_tasks"] and remaining["ram"] > 0


def _active_heavy(tasks: list[dict[str, Any]]) -> int:
    return sum(1 for task in tasks if _task_demand(task)["heavy_tasks"] > 0)


def _lower_pausable_tasks(tasks: list[dict[str, Any]], incoming: str) -> list[dict[str, Any]]:
    if incoming not in HIGH_PRIORITIES:
        return []
    return [task for task in tasks if bool(task.get("pausable") or _data(task.get("workload_profile")).get("pausable"))
            and _priority(task.get("priority") or task.get("task_priority"), task) in LOW_PRIORITIES]


def _unsupported_reason(workload: dict[str, Any], hardware: dict[str, Any]) -> str:
    needs_gpu = _text(workload.get("estimated_gpu")) not in {"", "NONE"} or float(workload.get("estimated_vram_mb") or 0) > 0
    has_gpu = bool(hardware.get("dedicated_gpu_present") or hardware.get("integrated_gpu_present") or hardware.get("gpu_devices"))
    if needs_gpu and not has_gpu:
        return "The workload requires GPU capability, but the hardware profile reports no GPU."
    needed_vram = float(workload.get("estimated_vram_mb") or 0)
    physical_vram = hardware.get("dedicated_vram_bytes")
    if physical_vram is not None and needed_vram > float(physical_vram) / (1024 * 1024):
        return f"The workload requires {int(needed_vram)} MB VRAM, exceeding detected physical VRAM."
    needed_ram = float(workload.get("estimated_ram_mb") or 0)
    physical_ram = hardware.get("total_ram_bytes")
    if physical_ram is not None and needed_ram > float(physical_ram) / (1024 * 1024):
        return f"The workload requires {int(needed_ram)} MB RAM, exceeding detected physical RAM."
    return ""


def _confidence(workload: dict[str, Any], runtime: dict[str, Any], hardware: dict[str, Any]) -> float:
    values = [float(workload.get("historical_confidence", 0.5) or 0.0), float(runtime.get("confidence", 0.5) or 0.0)]
    if _text(hardware.get("capability_tier")):
        values.append(0.9)
    return round(max(0.0, min(1.0, sum(values) / len(values))), 2)


if __name__ == "__main__":
    # Manual demonstration; intentionally uses dictionaries to keep it standalone.
    import json
    base_workload = {"workload_id": "light", "workload_type": "TASK", "estimated_cpu": "LOW", "estimated_ram_mb": 256,
                     "estimated_gpu": "NONE", "estimated_vram_mb": 0, "concurrency_class": "LIGHTWEIGHT", "latency_sensitivity": "INTERACTIVE",
                     "priority_class": "USER_INTERACTIVE", "degradable": True, "model_size": "NONE", "historical_confidence": 0.9}
    heavy = {**base_workload, "workload_id": "heavy", "estimated_cpu": "HIGH", "estimated_ram_mb": 4096, "concurrency_class": "HEAVY"}
    unsupported = {**base_workload, "workload_id": "gpu", "estimated_gpu": "HIGH", "estimated_vram_mb": 2048}
    budget = {"timestamp": "2026-01-01T00:00:00Z", "runtime_state": "NORMAL", "cpu": {"assistant_max_percent": 70},
              "ram": {"assistant_max_mb": 8192}, "vram": {"assistant_max_mb": 4096}, "workers": {"max_concurrent": 3},
              "heavy_tasks": {"max_heavy_tasks": 2}, "browser": {"max_tabs": 4}, "models": {"maximum_model_tier": "LARGE"}}
    hardware = {"capability_tier": "BALANCED", "total_ram_bytes": 16 * 1024**3, "dedicated_gpu_present": False, "integrated_gpu_present": False}
    scenarios = [("NORMAL + light task", base_workload, "NORMAL", []), ("GAMING + light task", base_workload, "GAMING", []),
                 ("GAMING + heavy task", heavy, "GAMING", []), ("MEMORY_PRESSURE", heavy, "MEMORY_PRESSURE", []),
                 ("UNSUPPORTED workload", unsupported, "NORMAL", [])]
    for name, workload, state, tasks in scenarios:
        decision = evaluate_request(workload_profile=workload, resource_budget=budget,
                                    runtime_state={"primary_state": state, "confidence": 0.9, "timestamp": budget["timestamp"]},
                                    active_tasks=tasks, task_priority=workload["priority_class"], hardware_profile=hardware)
        print(name)
        print(json.dumps(decision.to_dict(), indent=2))
