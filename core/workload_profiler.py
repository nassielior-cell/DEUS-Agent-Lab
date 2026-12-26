# SPDX-License-Identifier: MPL-2.0
from __future__ import annotations

import math
import statistics
from copy import deepcopy
from pathlib import Path
from typing import Any

from schemas.hardware_profile_schema import CapabilityTier
from schemas.workload_profile_schema import (
    ConcurrencyClass,
    ExpectedDuration,
    LatencySensitivity,
    ModelSize,
    ResourceEstimateLevel,
    WorkloadProfile,
    WorkloadProfileValidationError,
    WorkloadType,
    build_conservative_unknown_profile,
    load_default_workload_profiles,
)


CPU_LEVEL_PERCENT = {
    ResourceEstimateLevel.NONE.value: 0,
    ResourceEstimateLevel.LOW.value: 15,
    ResourceEstimateLevel.MEDIUM.value: 35,
    ResourceEstimateLevel.HIGH.value: 65,
    ResourceEstimateLevel.VERY_HIGH.value: 90,
}
LEVELS = [level.value for level in ResourceEstimateLevel]
MODEL_RAM_MB = {
    ModelSize.NONE.value: 0,
    ModelSize.SMALL.value: 768,
    ModelSize.MEDIUM.value: 2048,
    ModelSize.LARGE.value: 6144,
    ModelSize.VERY_LARGE.value: 12288,
    ModelSize.UNKNOWN.value: 2048,
}
MODEL_VRAM_MB = {
    ModelSize.NONE.value: 0,
    ModelSize.SMALL.value: 256,
    ModelSize.MEDIUM.value: 1024,
    ModelSize.LARGE.value: 4096,
    ModelSize.VERY_LARGE.value: 8192,
    ModelSize.UNKNOWN.value: 1024,
}
DURATION_SECONDS = {
    ExpectedDuration.INSTANT.value: 5,
    ExpectedDuration.SHORT.value: 60,
    ExpectedDuration.MEDIUM.value: 300,
    ExpectedDuration.LONG.value: 1800,
    ExpectedDuration.INDEFINITE.value: 3600,
    ExpectedDuration.UNKNOWN.value: 600,
}
HARDWARE_RISK_OFFSET = {
    CapabilityTier.MINIMUM.value: 2,
    CapabilityTier.LOW.value: 1,
    CapabilityTier.BALANCED.value: 0,
    CapabilityTier.HIGH.value: -1,
    CapabilityTier.WORKSTATION.value: -2,
}
MAX_STEPS = 100
MAX_AGENTS = 12
MAX_BROWSER_TABS = 20
MAX_RAM_MB = 65536
MAX_VRAM_MB = 24576
MAX_DURATION_SECONDS = 24 * 60 * 60


class WorkloadProfiler:
    """Deterministic pre-execution workload estimator.

    This class is read-only and advisory. It does not execute workloads, start
    agents, call models, allocate resources, or change runtime behavior.
    """

    def __init__(
        self,
        *,
        default_profiles: dict[str, WorkloadProfile] | None = None,
        default_profiles_path: str | Path | None = None,
    ) -> None:
        self.default_profiles_path = default_profiles_path
        self.default_profiles, self.load_warnings = self.load_default_profiles(default_profiles)

    def profile(self, request: dict[str, Any] | None) -> dict[str, Any]:
        """Return a deterministic workload estimate for a request dictionary."""

        warnings = list(self.load_warnings)
        reasons: list[str] = []
        sources_used: list[str] = []
        error = None

        try:
            normalized = self.normalize_request(request, warnings)
            profile, match_quality = self.match_default_profile(normalized, reasons, sources_used)
            profile, peak = self.apply_feature_adjustments(profile, normalized, reasons, warnings)
            profile, peak, history_info = self.apply_historical_adjustment(
                profile,
                peak,
                normalized,
                reasons,
                warnings,
                sources_used,
            )
            confidence = self.calculate_confidence(
                normalized,
                match_quality,
                history_info,
                warnings,
                reasons,
            )
            risk = self.calculate_risk(profile, peak, normalized, match_quality, warnings, reasons)
            mode = self.suggest_execution_mode(profile, peak, normalized, risk, reasons)
            profile.validate()
        except WorkloadProfileValidationError as exc:
            error = str(exc)
            warnings.append(f"Profile validation failed; conservative fallback used: {exc}")
            profile = build_conservative_unknown_profile()
            peak = self._expected_peak_usage(profile)
            match_quality = "error_fallback"
            history_info = {"valid_samples": 0, "invalid_samples": 0, "influence": 0.0}
            confidence = 0.15
            risk = "HIGH"
            mode = "LIMITED_CONCURRENCY"
            reasons.append("Conservative fallback used after validation error.")
            sources_used.append("internal_conservative_fallback")

        return {
            "success": True,
            "profiler": "WorkloadProfiler v1",
            "workload_profile": profile.to_dict(),
            "confidence": _clamp_float(confidence, 0.0, 1.0),
            "risk": risk,
            "expected_peak_usage": peak,
            "suggested_execution_mode": mode,
            "reasons": reasons,
            "warnings": warnings,
            "sources_used": sources_used,
            "historical_metrics": history_info,
            "error": error,
        }

    def load_default_profiles(
        self,
        injected_profiles: dict[str, WorkloadProfile] | None = None,
    ) -> tuple[dict[str, WorkloadProfile], list[str]]:
        """Load Task 36 default workload profiles, falling back conservatively."""

        if injected_profiles is not None:
            return dict(injected_profiles), []
        try:
            return load_default_workload_profiles(self.default_profiles_path), []
        except WorkloadProfileValidationError as exc:
            fallback = build_conservative_unknown_profile("conservative_unknown")
            return {
                fallback.workload_id: fallback,
            }, [f"Default workload profiles unavailable; using internal fallback: {exc}"]

    def normalize_request(
        self,
        request: dict[str, Any] | None,
        warnings: list[str],
    ) -> dict[str, Any]:
        """Normalize optional request fields and clamp untrusted counts."""

        raw = request if isinstance(request, dict) else {}
        if request is not None and not isinstance(request, dict):
            warnings.append("Request was not a dictionary; optional fields ignored.")

        features = _normalize_required_features(raw.get("required_features"))
        target_agents = _normalize_agents(raw)
        steps = self.derive_step_count(raw)
        if steps["malformed"]:
            warnings.append("Planner step count was malformed; safe default was used.")
        browser_tabs = _safe_int(
            raw.get("browser_tab_estimate", raw.get("expected_browser_tabs", 0)),
            default=0,
            minimum=0,
            maximum=MAX_BROWSER_TABS,
        )
        if browser_tabs.get("clamped"):
            warnings.append(f"Browser tab estimate was clamped to {MAX_BROWSER_TABS}.")

        hardware_tier = _normalize_hardware_tier(raw.get("hardware_tier"))
        if raw.get("hardware_tier") is not None and hardware_tier is None:
            warnings.append(f"Unknown hardware tier: {raw.get('hardware_tier')!r}.")

        normalized = {
            "workload_id": _text(raw.get("workload_id")),
            "workload_type": _text(raw.get("workload_type") or raw.get("task_type")),
            "task_type": _text(raw.get("task_type")),
            "target_agents": target_agents,
            "planner_output": raw.get("planner_output"),
            "step_count": steps["value"],
            "step_count_was_clamped": steps["clamped"],
            "requires_model": _feature_bool(raw, features, "requires_model"),
            "model_size": _normalize_model_size(raw.get("model_size")),
            "uses_vision": _feature_bool(raw, features, "uses_vision", "vision"),
            "uses_voice": _feature_bool(raw, features, "uses_voice", "voice"),
            "uses_tts": _feature_bool(raw, features, "uses_tts", "tts"),
            "uses_browser": _feature_bool(raw, features, "uses_browser", "browser"),
            "browser_tabs": browser_tabs["value"],
            "hardware_tier": hardware_tier,
            "historical_metrics": raw.get("historical_metrics"),
            "metadata": raw.get("metadata") if isinstance(raw.get("metadata"), dict) else {},
            "malformed_optional_input": steps["malformed"] or bool(browser_tabs["malformed"]),
            "raw": deepcopy(raw),
        }
        if normalized["step_count_was_clamped"]:
            warnings.append(f"Planner step count was clamped to {MAX_STEPS}.")
        if normalized["requires_model"] and normalized["model_size"] == ModelSize.NONE.value:
            normalized["model_size"] = ModelSize.UNKNOWN.value
        if normalized["model_size"] != ModelSize.NONE.value:
            normalized["requires_model"] = True
        return normalized

    def derive_step_count(self, raw: dict[str, Any]) -> dict[str, Any]:
        """Safely derive planner step count from explicit fields or planner output."""

        explicit = raw.get("number_of_steps", raw.get("step_count"))
        if explicit is not None:
            return _safe_int(explicit, default=1, minimum=0, maximum=MAX_STEPS)

        planner_output = raw.get("planner_output")
        if isinstance(planner_output, list):
            return _safe_int(len(planner_output), default=0, minimum=0, maximum=MAX_STEPS)
        if isinstance(planner_output, dict):
            steps = planner_output.get("steps")
            if isinstance(steps, list):
                return _safe_int(len(steps), default=0, minimum=0, maximum=MAX_STEPS)
            for key in ("number_of_steps", "step_count"):
                if key in planner_output:
                    return _safe_int(planner_output.get(key), default=1, minimum=0, maximum=MAX_STEPS)
        return {"value": 0, "clamped": False, "malformed": False}

    def match_default_profile(
        self,
        normalized: dict[str, Any],
        reasons: list[str],
        sources_used: list[str],
    ) -> tuple[WorkloadProfile, str]:
        """Match default profile by ID, workload/task type, target agent, then fallback."""

        profiles = self.default_profiles
        candidates = []
        if normalized["workload_id"]:
            candidates.append(("workload_id", normalized["workload_id"]))
        if normalized["workload_type"]:
            candidates.append(("workload_type", normalized["workload_type"]))
        if normalized["task_type"]:
            candidates.append(("task_type", normalized["task_type"]))
        for agent in normalized["target_agents"]:
            candidates.append(("target_agent", agent))

        for kind, value in candidates:
            profile = self._find_profile(kind, value)
            if profile is not None:
                reasons.append(f"Matched default workload profile by {kind}: {value}.")
                sources_used.append(f"default_workload_profile:{profile.workload_id}")
                return WorkloadProfile.from_dict(profile.to_dict()), kind

        fallback_id = normalized["workload_id"] or normalized["task_type"] or "unknown"
        target = normalized["target_agents"][0] if normalized["target_agents"] else "unknown"
        profile = build_conservative_unknown_profile(workload_id=fallback_id, target_agent=target)
        reasons.append("No default workload profile matched; conservative unknown profile used.")
        sources_used.append("internal_conservative_fallback")
        return profile, "unknown"

    def apply_feature_adjustments(
        self,
        profile: WorkloadProfile,
        normalized: dict[str, Any],
        reasons: list[str],
        warnings: list[str],
    ) -> tuple[WorkloadProfile, dict[str, Any]]:
        """Apply bounded deterministic task-feature adjustments."""

        data = profile.to_dict()
        cpu = data["estimated_cpu"]
        gpu = data["estimated_gpu"]
        ram = int(data["estimated_ram_mb"])
        vram = int(data["estimated_vram_mb"])
        disk = data["disk_io"]
        network = data["network_io"]
        duration = DURATION_SECONDS[data["expected_duration"]]

        if normalized["step_count"] > 0:
            steps = normalized["step_count"]
            ram += min(2048, steps * 48)
            duration += min(7200, steps * 45)
            cpu = _raise_level(cpu, 1 if steps >= 4 else 0)
            disk = _raise_level(disk, 1 if steps >= 8 else 0)
            network = _raise_level(network, 1 if steps >= 12 else 0)
            reasons.append(f"Planner steps increased estimate using {steps} step(s).")

        agent_count = _clamp_int(len(normalized["target_agents"]) or 1, 1, MAX_AGENTS)
        if agent_count > 1:
            ram += min(4096, int(ram * min(0.75, 0.18 * (agent_count - 1))))
            vram += min(2048, int(max(vram, 128) * min(0.5, 0.12 * (agent_count - 1))))
            duration += min(3600, 60 * (agent_count - 1))
            cpu = _raise_level(cpu, 1 if agent_count >= 2 else 0)
            reasons.append(f"Multiple target agents increased peak estimate using {agent_count} agents.")

        if normalized["uses_browser"]:
            tabs = max(1, normalized["browser_tabs"] or 1)
            ram += 384 + (tabs * 160)
            duration += 60 + (tabs * 10)
            cpu = _raise_level(cpu, 1)
            gpu = _raise_level(gpu, 1)
            vram += 128
            network = _raise_level(network, 2)
            data["uses_browser"] = True
            reasons.append(f"Browser automation increased RAM/network estimate for {tabs} tab(s).")

        if normalized["uses_vision"]:
            ram += 512
            vram += 768
            cpu = _raise_level(cpu, 1)
            gpu = _raise_level(gpu, 2)
            disk = _raise_level(disk, 1)
            duration += 90
            data["uses_vision"] = True
            reasons.append("Vision capability increased CPU/GPU/VRAM estimate.")

        if normalized["uses_voice"]:
            ram += 256
            cpu = _raise_level(cpu, 1)
            data["uses_voice"] = True
            data["latency_sensitivity"] = LatencySensitivity.REALTIME.value
            reasons.append("Voice capability increased CPU and realtime sensitivity.")

        if normalized["uses_tts"]:
            ram += 256
            cpu = _raise_level(cpu, 1)
            duration += 30
            data["uses_tts"] = True
            reasons.append("TTS capability increased CPU/RAM estimate.")

        if normalized["requires_model"]:
            model_size = normalized["model_size"]
            ram += MODEL_RAM_MB[model_size]
            vram += MODEL_VRAM_MB[model_size]
            cpu = _raise_level(cpu, 1)
            if MODEL_VRAM_MB[model_size] > 0:
                gpu = _raise_level(gpu, 1)
            data["requires_model"] = True
            data["model_size"] = model_size
            reasons.append(f"Local model requirement increased RAM/VRAM using {model_size} size.")

        ram = _clamp_int(ram, 128, MAX_RAM_MB)
        vram = _clamp_int(vram, 0, MAX_VRAM_MB)
        duration = _clamp_int(duration, 5, MAX_DURATION_SECONDS)
        if vram > 0 and gpu == ResourceEstimateLevel.NONE.value:
            gpu = ResourceEstimateLevel.LOW.value
        if gpu == ResourceEstimateLevel.NONE.value:
            vram = 0
        if normalized["step_count"] < 0 or normalized["browser_tabs"] < 0:
            warnings.append("Negative count normalized to a safe non-negative value.")

        data.update(
            {
                "estimated_cpu": cpu,
                "estimated_ram_mb": ram,
                "estimated_gpu": gpu,
                "estimated_vram_mb": vram,
                "disk_io": disk,
                "network_io": network,
                "expected_duration": _duration_band(duration),
                "concurrency_class": _concurrency_class(cpu, ram, vram, agent_count),
                "historical_confidence": _clamp_float(data.get("historical_confidence", 0.0), 0.0, 1.0),
            }
        )
        adjusted = WorkloadProfile.from_dict(data)
        return adjusted, self._expected_peak_usage(adjusted, duration_seconds=duration)

    def apply_historical_adjustment(
        self,
        profile: WorkloadProfile,
        peak: dict[str, Any],
        normalized: dict[str, Any],
        reasons: list[str],
        warnings: list[str],
        sources_used: list[str],
    ) -> tuple[WorkloadProfile, dict[str, Any], dict[str, Any]]:
        """Blend valid historical samples into the estimate without replacing it."""

        samples, invalid = _extract_valid_history(normalized["historical_metrics"])
        info = {"valid_samples": len(samples), "invalid_samples": invalid, "influence": 0.0}
        if invalid:
            warnings.append(f"Ignored {invalid} malformed historical metric sample(s).")
        if not samples:
            return profile, peak, info

        influence = 0.25 if len(samples) < 3 else 0.45
        info["influence"] = influence
        sources_used.append(f"historical_metrics:{len(samples)}")

        cpu_history = _median_of(samples, "cpu")
        ram_history = _median_of(samples, "ram_mb")
        gpu_history = _median_of(samples, "gpu")
        vram_history = _median_of(samples, "vram_mb")
        duration_history = _median_of(samples, "duration_seconds")

        cpu_percent = peak["cpu_percent"]
        ram = peak["ram_mb"]
        gpu_percent = peak["gpu_percent"]
        vram = peak["vram_mb"]
        duration = peak["expected_duration_seconds"]

        if cpu_history is not None:
            cpu_percent = _blend_bounded(cpu_percent, cpu_history, influence, 0, 100)
        if ram_history is not None:
            ram = _blend_bounded(ram, ram_history, influence, 128, MAX_RAM_MB)
        if gpu_history is not None:
            gpu_percent = _blend_bounded(gpu_percent, gpu_history, influence, 0, 100)
        if vram_history is not None:
            vram = _blend_bounded(vram, vram_history, influence, 0, MAX_VRAM_MB)
        if duration_history is not None:
            duration = _blend_bounded(duration, duration_history, influence, 5, MAX_DURATION_SECONDS)

        data = profile.to_dict()
        data["estimated_cpu"] = _level_from_cpu(cpu_percent)
        data["estimated_ram_mb"] = int(round(ram))
        data["estimated_gpu"] = _level_from_cpu(gpu_percent)
        data["estimated_vram_mb"] = int(round(vram)) if data["estimated_gpu"] != "NONE" else 0
        data["expected_duration"] = _duration_band(duration)
        data["historical_confidence"] = _clamp_float(
            float(data.get("historical_confidence", 0.0)) + (0.15 if len(samples) >= 3 else 0.05),
            0.0,
            1.0,
        )
        adjusted = WorkloadProfile.from_dict(data)
        reasons.append(f"Historical metrics blended using {len(samples)} valid sample(s).")
        return adjusted, self._expected_peak_usage(adjusted, duration_seconds=int(round(duration))), info

    def calculate_confidence(
        self,
        normalized: dict[str, Any],
        match_quality: str,
        history_info: dict[str, Any],
        warnings: list[str],
        reasons: list[str],
    ) -> float:
        """Calculate deterministic confidence in the estimate."""

        confidence = 0.45
        if match_quality == "workload_id":
            confidence += 0.25
        elif match_quality in {"target_agent", "task_type", "workload_type"}:
            confidence += 0.18
        elif match_quality == "unknown":
            confidence -= 0.18
        explicit_count = sum(
            1
            for key in (
                "task_type",
                "target_agents",
                "step_count",
                "requires_model",
                "uses_vision",
                "uses_voice",
                "uses_tts",
                "uses_browser",
            )
            if normalized.get(key)
        )
        confidence += min(0.12, explicit_count * 0.015)
        if normalized["hardware_tier"]:
            confidence += 0.06
        else:
            confidence -= 0.04
        valid_history = int(history_info.get("valid_samples") or 0)
        if valid_history >= 3:
            confidence += 0.15
        elif valid_history:
            confidence += 0.06
        if warnings:
            confidence -= min(0.18, len(warnings) * 0.03)
        if match_quality == "unknown" and valid_history == 0:
            confidence -= 0.08
        confidence = _clamp_float(confidence, 0.0, 1.0)
        reasons.append(f"Confidence calculated at {confidence:.2f}.")
        return confidence

    def calculate_risk(
        self,
        profile: WorkloadProfile,
        peak: dict[str, Any],
        normalized: dict[str, Any],
        match_quality: str,
        warnings: list[str],
        reasons: list[str],
    ) -> str:
        """Calculate advisory risk from estimate and hardware context."""

        score = 0
        score += 0 if peak["cpu_percent"] < 25 else 1 if peak["cpu_percent"] < 55 else 2 if peak["cpu_percent"] < 80 else 3
        score += 0 if peak["ram_mb"] < 512 else 1 if peak["ram_mb"] < 2048 else 2 if peak["ram_mb"] < 8192 else 3
        score += 0 if peak["gpu_percent"] < 20 else 1 if peak["gpu_percent"] < 50 else 2 if peak["gpu_percent"] < 80 else 3
        score += 0 if peak["vram_mb"] < 256 else 1 if peak["vram_mb"] < 2048 else 2 if peak["vram_mb"] < 8192 else 3
        score += 1 if peak["expected_duration_seconds"] >= 900 else 0
        score += 1 if len(normalized["target_agents"]) > 1 else 0
        score += 1 if normalized["step_count"] >= 8 else 0
        score += 1 if normalized["model_size"] in {ModelSize.LARGE.value, ModelSize.VERY_LARGE.value} else 0
        score += 1 if match_quality == "unknown" else 0
        score += min(2, len(warnings) // 2)
        score += HARDWARE_RISK_OFFSET.get(normalized["hardware_tier"] or CapabilityTier.BALANCED.value, 0)
        risk = "LOW" if score <= 2 else "MEDIUM" if score <= 5 else "HIGH" if score <= 8 else "VERY_HIGH"
        reasons.append(f"Risk estimated as {risk}; advisory only.")
        return risk

    def suggest_execution_mode(
        self,
        profile: WorkloadProfile,
        peak: dict[str, Any],
        normalized: dict[str, Any],
        risk: str,
        reasons: list[str],
    ) -> str:
        """Return deterministic advisory execution-mode metadata."""

        low_hardware = normalized["hardware_tier"] in {CapabilityTier.MINIMUM.value, CapabilityTier.LOW.value}
        heavy_model = normalized["model_size"] in {ModelSize.LARGE.value, ModelSize.VERY_LARGE.value}
        if risk == "VERY_HIGH" and low_hardware:
            mode = "DEFERRED_RECOMMENDED"
        elif risk in {"HIGH", "VERY_HIGH"} and profile.workload_type is WorkloadType.UNKNOWN:
            mode = "LIMITED_CONCURRENCY"
        elif heavy_model and (normalized["uses_vision"] or low_hardware):
            mode = "SEQUENTIAL"
        elif len(normalized["target_agents"]) > 1 or heavy_model or peak["ram_mb"] >= 4096:
            mode = "LIMITED_CONCURRENCY"
        elif profile.latency_sensitivity in {LatencySensitivity.REALTIME, LatencySensitivity.INTERACTIVE}:
            mode = "INTERACTIVE"
        elif peak["expected_duration_seconds"] >= 900 and profile.priority_class.value in {"BACKGROUND_TASK", "MAINTENANCE", "OPTIONAL"}:
            mode = "BACKGROUND"
        else:
            mode = "NORMAL"
        reasons.append(f"Suggested execution mode is {mode}; no scheduling behavior changed.")
        return mode

    def _find_profile(self, kind: str, value: str) -> WorkloadProfile | None:
        normalized_value = _normalize_key(value)
        if kind == "workload_id":
            for workload_id, profile in self.default_profiles.items():
                if _normalize_key(workload_id) == normalized_value:
                    return profile
        if kind in {"workload_type", "task_type"}:
            for profile in self.default_profiles.values():
                fields = {
                    profile.workload_id,
                    profile.workload_type.value,
                    profile.target_agent,
                    *profile.tags,
                }
                if any(normalized_value == _normalize_key(field) for field in fields):
                    return profile
        if kind == "target_agent":
            for profile in self.default_profiles.values():
                if normalized_value in {
                    _normalize_key(profile.target_agent),
                    _normalize_key(profile.workload_id),
                }:
                    return profile
        return None

    @staticmethod
    def _expected_peak_usage(
        profile: WorkloadProfile,
        *,
        duration_seconds: int | None = None,
    ) -> dict[str, Any]:
        return {
            "cpu": profile.estimated_cpu.value,
            "cpu_percent": CPU_LEVEL_PERCENT[profile.estimated_cpu.value],
            "ram_mb": int(profile.estimated_ram_mb),
            "gpu": profile.estimated_gpu.value,
            "gpu_percent": CPU_LEVEL_PERCENT[profile.estimated_gpu.value],
            "vram_mb": int(profile.estimated_vram_mb),
            "disk_io": profile.disk_io.value,
            "network_io": profile.network_io.value,
            "expected_duration": profile.expected_duration.value,
            "expected_duration_seconds": int(
                duration_seconds
                if duration_seconds is not None
                else DURATION_SECONDS[profile.expected_duration.value]
            ),
        }


def profile_workload(request: dict[str, Any] | None) -> dict[str, Any]:
    """Convenience API for one-off workload profiling with default profiles."""

    return WorkloadProfiler().profile(request)


def _normalize_required_features(value: Any) -> set[str]:
    if isinstance(value, dict):
        return {_normalize_key(key) for key, enabled in value.items() if bool(enabled)}
    if isinstance(value, (list, tuple, set)):
        return {_normalize_key(item) for item in value}
    return set()


def _normalize_agents(raw: dict[str, Any]) -> list[str]:
    agents: list[str] = []
    single = raw.get("target_agent")
    if single:
        agents.append(str(single).strip())
    multiple = raw.get("target_agents")
    if isinstance(multiple, (list, tuple, set)):
        agents.extend(str(agent).strip() for agent in multiple if str(agent).strip())
    elif multiple:
        agents.append(str(multiple).strip())
    deduped: list[str] = []
    seen: set[str] = set()
    for agent in agents:
        key = _normalize_key(agent)
        if key not in seen:
            deduped.append(agent)
            seen.add(key)
    return deduped[:MAX_AGENTS]


def _feature_bool(raw: dict[str, Any], features: set[str], key: str, alias: str | None = None) -> bool:
    if key in raw:
        return bool(raw.get(key))
    normalized_key = _normalize_key(key)
    normalized_alias = _normalize_key(alias or key)
    return normalized_key in features or normalized_alias in features


def _normalize_model_size(value: Any) -> str:
    if value is None or str(value).strip() == "":
        return ModelSize.NONE.value
    normalized = _normalize_key(value).upper()
    aliases = {
        "LOCAL_LARGE": ModelSize.LARGE.value,
        "LARGE_LOCAL_MODEL": ModelSize.LARGE.value,
        "XL": ModelSize.VERY_LARGE.value,
        "VERY_LARGE": ModelSize.VERY_LARGE.value,
    }
    if normalized in aliases:
        return aliases[normalized]
    try:
        return ModelSize(normalized).value
    except ValueError:
        return ModelSize.UNKNOWN.value


def _normalize_hardware_tier(value: Any) -> str | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        return CapabilityTier(str(value).strip().upper()).value
    except ValueError:
        return None


def _safe_int(value: Any, *, default: int, minimum: int, maximum: int) -> dict[str, Any]:
    malformed = False
    try:
        parsed = float(value)
        if not math.isfinite(parsed):
            raise ValueError
        parsed_int = int(parsed)
    except (TypeError, ValueError):
        parsed_int = default
        malformed = value is not None
    clamped = parsed_int < minimum or parsed_int > maximum
    return {
        "value": _clamp_int(parsed_int, minimum, maximum),
        "clamped": clamped,
        "malformed": malformed,
    }


def _extract_valid_history(value: Any) -> tuple[list[dict[str, float]], int]:
    if value is None:
        return [], 0
    raw_samples = value
    if isinstance(value, dict):
        raw_samples = value.get("samples") or value.get("records") or value.get("history") or []
    if not isinstance(raw_samples, list):
        return [], 1
    valid: list[dict[str, float]] = []
    invalid = 0
    for sample in raw_samples:
        if not isinstance(sample, dict):
            invalid += 1
            continue
        parsed: dict[str, float] = {}
        mapping = {
            "cpu": ("peak_cpu_percent", "average_cpu_percent", "cpu_percent"),
            "ram_mb": ("peak_ram_mb", "ram_mb"),
            "gpu": ("peak_gpu_percent", "average_gpu_percent", "gpu_percent"),
            "vram_mb": ("peak_vram_mb", "vram_mb"),
            "duration_seconds": ("duration_seconds",),
        }
        for target, keys in mapping.items():
            for key in keys:
                number = _finite_float(sample.get(key))
                if number is not None and number >= 0:
                    parsed[target] = number
                    break
        duration_ms = _finite_float(sample.get("duration_ms"))
        if "duration_seconds" not in parsed and duration_ms is not None and duration_ms >= 0:
            parsed["duration_seconds"] = duration_ms / 1000.0
        if parsed:
            valid.append(parsed)
        else:
            invalid += 1
    return valid, invalid


def _median_of(samples: list[dict[str, float]], key: str) -> float | None:
    values = [sample[key] for sample in samples if key in sample and math.isfinite(sample[key])]
    if not values:
        return None
    values = sorted(values)
    if len(values) >= 4:
        values = values[1:-1]
    return float(statistics.median(values))


def _blend_bounded(base: float, historical: float, influence: float, minimum: int, maximum: int) -> float:
    bounded_history = _clamp_float(historical, max(minimum, base * 0.5), min(maximum, max(base * 2.0, minimum)))
    return _clamp_float((base * (1.0 - influence)) + (bounded_history * influence), minimum, maximum)


def _raise_level(value: str, steps: int) -> str:
    index = LEVELS.index(value)
    return LEVELS[_clamp_int(index + steps, 0, len(LEVELS) - 1)]


def _level_from_cpu(percent: float) -> str:
    if percent <= 1:
        return ResourceEstimateLevel.NONE.value
    if percent < 25:
        return ResourceEstimateLevel.LOW.value
    if percent < 55:
        return ResourceEstimateLevel.MEDIUM.value
    if percent < 80:
        return ResourceEstimateLevel.HIGH.value
    return ResourceEstimateLevel.VERY_HIGH.value


def _duration_band(seconds: float) -> str:
    if seconds <= 10:
        return ExpectedDuration.INSTANT.value
    if seconds <= 120:
        return ExpectedDuration.SHORT.value
    if seconds <= 900:
        return ExpectedDuration.MEDIUM.value
    if seconds <= 3600:
        return ExpectedDuration.LONG.value
    return ExpectedDuration.INDEFINITE.value


def _concurrency_class(cpu: str, ram: int, vram: int, agents: int) -> str:
    if agents > 4 or cpu == ResourceEstimateLevel.VERY_HIGH.value:
        return ConcurrencyClass.EXCLUSIVE.value
    if cpu == ResourceEstimateLevel.HIGH.value or ram >= 2048 or vram >= 1024:
        return ConcurrencyClass.HEAVY.value
    if cpu == ResourceEstimateLevel.LOW.value and ram <= 256:
        return ConcurrencyClass.LIGHTWEIGHT.value
    return ConcurrencyClass.STANDARD.value


def _text(value: Any) -> str:
    return str(value or "").strip()


def _normalize_key(value: Any) -> str:
    text = str(value or "").strip()
    normalized = []
    previous_lower = False
    for char in text:
        if char.isupper() and previous_lower:
            normalized.append("_")
        normalized.append(char.lower() if char.isalnum() else "_")
        previous_lower = char.isalpha() and char.islower()
    return "_".join(part for part in "".join(normalized).split("_") if part)


def _finite_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def _clamp_int(value: int, minimum: int, maximum: int) -> int:
    return max(minimum, min(maximum, int(value)))


def _clamp_float(value: Any, minimum: float, maximum: float) -> float:
    number = _finite_float(value)
    if number is None:
        number = minimum
    return max(minimum, min(maximum, float(number)))
