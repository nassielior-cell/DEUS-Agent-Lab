# SPDX-License-Identifier: MPL-2.0
"""Deterministic, read-only estimates of capability and current headroom (Task 55)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping

from schemas.capability_score_schema import CapabilityScore, FeatureCost


@dataclass(frozen=True)
class ScoreThresholds:
    """All policy values used by the estimator, exposed for review or replacement."""
    unknown_hardware_score: int = 35
    unknown_headroom_score: int = 50
    hardware_weight: int = 50
    headroom_weight: int = 35
    cpu_core_bands: tuple[tuple[int, int], ...] = ((2, 20), (4, 45), (8, 70), (12, 85), (999, 100))
    ram_gb_bands: tuple[tuple[int, int], ...] = ((4, 15), (8, 35), (16, 65), (32, 85), (999, 100))
    vram_gb_bands: tuple[tuple[int, int], ...] = ((0, 10), (4, 45), (8, 75), (12, 90), (999, 100))
    storage_free_percent_bands: tuple[tuple[int, int], ...] = ((10, 20), (20, 45), (40, 70), (999, 100))
    pressure_bands: tuple[tuple[int, int], ...] = ((50, 100), (70, 75), (85, 45), (100, 15))
    component_weights: tuple[tuple[str, int], ...] = (("cpu", 25), ("ram", 25), ("gpu", 20), ("vram", 20), ("storage", 10))
    feature_penalty_points: tuple[tuple[str, int], ...] = (("voice", 4), ("continuous_listening", 7), ("vision", 12), ("browser", 5), ("large_model", 18), ("background_workers", 8))
    task_penalty_per_task: int = 3
    maximum_task_penalty: int = 20
    state_penalties: tuple[tuple[str, int], ...] = (("BUSY", 10), ("GAMING", 20), ("CREATIVE_WORK", 12), ("DEVELOPMENT", 8), ("BATTERY_SAVER", 15), ("MEMORY_PRESSURE", 30), ("GPU_PRESSURE", 30), ("THERMAL_PRESSURE", 35), ("CRITICAL", 50))
    heavy_capacity_bands: tuple[tuple[int, int], ...] = ((25, 0), (50, 1), (75, 2), (101, 3))
    background_capacity_bands: tuple[tuple[int, int], ...] = ((25, 0), (50, 1), (75, 3), (101, 5))
    high_pressure_percent: int = 85
    low_headroom_score: int = 45


class CapabilityScoreEngine:
    """Calculates advisory scores only; it does not change runtime configuration."""

    def __init__(self, thresholds: ScoreThresholds | None = None) -> None:
        self.thresholds = thresholds or ScoreThresholds()

    def calculate(
        self,
        hardware_profile: Any = None,
        runtime_preferences: Any = None,
        runtime_state: Any = None,
        resource_budget: Any = None,
        telemetry_snapshot: Any = None,
        *,
        enabled_features: Mapping[str, bool] | None = None,
        current_task_count: int | None = None,
        timestamp: str | None = None,
        gaming_policy: Any = None,
    ) -> CapabilityScore:
        """Return an advisory estimate from any available inputs without side effects."""
        hardware = _as_mapping(hardware_profile)
        state = _as_mapping(runtime_state)
        budget = _as_mapping(resource_budget)
        telemetry = _as_mapping(telemetry_snapshot)
        features = self._features(_as_mapping(runtime_preferences), enabled_features)
        tasks = self._task_count(current_task_count, telemetry, state)
        reasons: list[str] = []
        hardware_score = self._hardware_score(hardware, reasons)
        headroom_score, pressures, active_states = self._headroom_score(state, telemetry, reasons)
        demand_penalty = self._demand_penalty(features, tasks)
        overall = _clamp(round((hardware_score * self.thresholds.hardware_weight + headroom_score * self.thresholds.headroom_weight) / (self.thresholds.hardware_weight + self.thresholds.headroom_weight)) - demand_penalty)
        reasons.append(f"Enabled feature estimate applies a {demand_penalty}-point advisory demand penalty.")
        if tasks:
            reasons.append(f"{tasks} current task(s) reduce the estimate; task cost varies by task type.")
        heavy, background = self._concurrency(overall, budget, _as_mapping(runtime_preferences), tasks)
        recommendations, recommendation_reasons, settings = self._recommendations(features, headroom_score, pressures, active_states, heavy, background)
        policy = _as_mapping(gaming_policy)
        if policy.get("active"):
            caps = _as_mapping(policy.get("capability_settings"))
            heavy = min(heavy, int(caps.get("max_heavy_tasks", heavy)))
            background = min(background, int(caps.get("max_background_tasks", background)))
            settings.update(caps)
            text = "Gaming / heavy foreground policy limits assistant concurrency"
            recommendations.append(text)
            recommendation_reasons[text] = "Foreground protection preserves headroom for the user application."
        return CapabilityScore(hardware_score=hardware_score, headroom_score=headroom_score, overall_score=overall,
            estimated_safe_heavy_tasks=heavy, estimated_safe_background_tasks=background,
            feature_costs={name: _feature_cost(name) for name, enabled in features.items() if enabled},
            recommendations=recommendations, recommendation_reasons=recommendation_reasons, reasons=reasons,
            recommended_runtime_settings=settings, timestamp=timestamp or _utc_now())

    def _hardware_score(self, hardware: Mapping[str, Any], reasons: list[str]) -> int:
        scores = {
            "cpu": _band_score(_number(hardware.get("logical_cores")) or _number(hardware.get("physical_cores")), self.thresholds.cpu_core_bands),
            "ram": _band_score(_ram_gb(hardware), self.thresholds.ram_gb_bands),
            "gpu": 100 if hardware.get("dedicated_gpu_present") is True else (40 if hardware.get("integrated_gpu_present") is True else None),
            "vram": _band_score(_number(hardware.get("dedicated_vram_gb")), self.thresholds.vram_gb_bands),
            "storage": _band_score(_number(hardware.get("system_drive_free_percent")), self.thresholds.storage_free_percent_bands),
        }
        known = [(name, score, weight) for name, weight in self.thresholds.component_weights if (score := scores[name]) is not None]
        if not known:
            reasons.append("Hardware details are unavailable; a conservative fallback hardware estimate was used.")
            return self.thresholds.unknown_hardware_score
        total_weight = sum(weight for _, _, weight in known)
        result = round(sum(score * weight for _, score, weight in known) / total_weight)
        unknown = [name for name, score in scores.items() if score is None]
        reasons.append("Hardware estimate uses available " + ", ".join(name for name, _, _ in known) + ".")
        if unknown: reasons.append("Unknown hardware components were excluded rather than guessed: " + ", ".join(unknown) + ".")
        return _clamp(result)

    def _headroom_score(self, state: Mapping[str, Any], telemetry: Mapping[str, Any], reasons: list[str]) -> tuple[int, list[float], list[str]]:
        metrics = _as_mapping(state.get("pressure_metrics")); cpu = _first_number(metrics.get("cpu_percent"), _nested(telemetry, "cpu", "total_percent")); ram = _first_number(metrics.get("ram_percent"), _nested(telemetry, "ram", "percent")); gpu = _first_number(metrics.get("gpu_percent"), _nested(telemetry, "gpu", "utilization_percent")); pressures = [value for value in (cpu, ram, gpu) if value is not None]
        state_names = [str(item).split(".")[-1].upper() for item in state.get("active_states", [])]
        primary = state.get("primary_state")
        if primary: state_names.append(str(primary).split(".")[-1].upper())
        state_names = list(dict.fromkeys(state_names))
        base = round(sum(_band_score(value, self.thresholds.pressure_bands) for value in pressures) / len(pressures)) if pressures else self.thresholds.unknown_headroom_score
        state_penalty = sum(penalty for name, penalty in self.thresholds.state_penalties if name in state_names)
        if not pressures: reasons.append("Live pressure metrics are unavailable; a neutral headroom fallback was used.")
        else: reasons.append("Headroom estimate reflects available CPU, RAM, and GPU pressure metrics.")
        if state_penalty: reasons.append(f"Runtime state contributes a {state_penalty}-point conservative headroom reduction.")
        return _clamp(base - state_penalty), pressures, state_names

    def _features(self, preferences: Mapping[str, Any], overrides: Mapping[str, bool] | None) -> dict[str, bool]:
        features = {"voice": bool(preferences.get("voice_enabled")), "continuous_listening": bool(preferences.get("continuous_listening")), "vision": False, "browser": False, "large_model": False, "background_workers": bool(preferences.get("maximum_background_tasks", 0))}
        if overrides:
            for name in features:
                if name in overrides: features[name] = bool(overrides[name])
        return features

    def _task_count(self, provided: int | None, telemetry: Mapping[str, Any], state: Mapping[str, Any]) -> int:
        value = provided if provided is not None else _first_number(_nested(telemetry, "assistant_runtime", "active_task_count"), _nested(state, "pressure_metrics", "assistant_workers"), 0)
        return max(0, int(value or 0))

    def _demand_penalty(self, features: Mapping[str, bool], tasks: int) -> int:
        feature_penalty = sum(points for name, points in self.thresholds.feature_penalty_points if features.get(name))
        return min(100, feature_penalty + min(self.thresholds.maximum_task_penalty, tasks * self.thresholds.task_penalty_per_task))

    def _concurrency(self, overall: int, budget: Mapping[str, Any], preferences: Mapping[str, Any], tasks: int) -> tuple[int, int]:
        heavy = _band_score(overall, self.thresholds.heavy_capacity_bands) or 0; background = _band_score(overall, self.thresholds.background_capacity_bands) or 0
        heavy_cap = _nested(budget, "heavy_tasks", "max_heavy_tasks"); worker_cap = _nested(budget, "workers", "max_concurrent")
        if heavy_cap is not None: heavy = min(heavy, int(heavy_cap))
        if worker_cap is not None: background = min(background, int(worker_cap))
        preference_cap = preferences.get("maximum_background_tasks")
        if preference_cap is not None: background = min(background, max(0, int(preference_cap)))
        return max(0, heavy - min(heavy, tasks)), max(0, background - min(background, tasks))

    def _recommendations(self, features: Mapping[str, bool], headroom: int, pressures: list[float], states: list[str], heavy: int, background: int) -> tuple[list[str], dict[str, str], dict[str, Any]]:
        recs: list[str] = []; why: dict[str, str] = {}; settings: dict[str, Any] = {"max_heavy_tasks": heavy, "max_background_tasks": background}
        def add(text: str, reason: str) -> None: recs.append(text); why[text] = reason
        if features["vision"] and (headroom < self.thresholds.low_headroom_score or "GPU_PRESSURE" in states): add("Use Region Vision", "Vision is estimated as high cost while current headroom is limited."); settings["vision_mode"] = "REGION"
        else: settings["vision_mode"] = "STANDARD"
        if features["large_model"] and headroom < self.thresholds.low_headroom_score: add("Prefer Small Conversation Model", "A large local model is estimated as very high cost under current headroom."); settings["model_tier"] = "SMALL"
        else: settings["model_tier"] = "BALANCED"
        if any(value >= self.thresholds.high_pressure_percent for value in pressures) or any(name in states for name in ("MEMORY_PRESSURE", "GPU_PRESSURE", "THERMAL_PRESSURE", "CRITICAL")):
            add(f"Limit Heavy Background Tasks to {background}", "High measured pressure or a pressure runtime state reduces safe concurrency.")
        elif background == 0: add("Defer Background Tasks", "The estimate leaves no safe background-task capacity at the current load.")
        if not recs: add("Current feature mix is within the advisory estimate", "Available hardware and pressure inputs do not trigger a conservative reduction.")
        return recs, why, settings


def calculate_capability_score(**kwargs: Any) -> CapabilityScore:
    """Convenience wrapper using the default, documented thresholds."""
    return CapabilityScoreEngine().calculate(**kwargs)


def _as_mapping(value: Any) -> Mapping[str, Any]:
    if value is None: return {}
    if isinstance(value, Mapping): return value
    to_dict = getattr(value, "to_dict", None)
    return to_dict() if callable(to_dict) else vars(value) if hasattr(value, "__dict__") else {}
def _nested(data: Mapping[str, Any], *keys: str) -> Any:
    for key in keys:
        if not isinstance(data, Mapping): return None
        data = data.get(key)
    return data
def _number(value: Any) -> float | None:
    try: return None if value is None or isinstance(value, bool) else float(value)
    except (TypeError, ValueError): return None
def _first_number(*values: Any) -> float | None:
    return next((number for value in values if (number := _number(value)) is not None), None)
def _ram_gb(data: Mapping[str, Any]) -> float | None:
    return _first_number(data.get("total_ram_gb"), (_number(data.get("total_ram_bytes")) or 0) / (1024 ** 3) if data.get("total_ram_bytes") is not None else None)
def _band_score(value: float | None, bands: tuple[tuple[int, int], ...]) -> int | None:
    if value is None: return None
    return next(score for ceiling, score in bands if value <= ceiling)
def _feature_cost(name: str) -> FeatureCost:
    return {"voice": FeatureCost.MEDIUM, "continuous_listening": FeatureCost.MEDIUM, "vision": FeatureCost.HIGH, "browser": FeatureCost.MEDIUM, "large_model": FeatureCost.VERY_HIGH, "background_workers": FeatureCost.HIGH}[name]
def _clamp(value: int) -> int: return max(0, min(100, int(value)))
def _utc_now() -> str: return datetime.now(timezone.utc).isoformat()
