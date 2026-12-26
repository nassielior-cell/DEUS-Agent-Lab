# SPDX-License-Identifier: MPL-2.0
"""Deterministic adaptive quality policy.  This module never applies decisions."""
from __future__ import annotations

import json
import logging
from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Mapping

from schemas.quality_profile_schema import AdaptiveQualityProfile, CapabilityQualityDecision, QualityLevel

LOGGER = logging.getLogger(__name__)
CAPABILITIES = ("speech_recognition", "tts", "local_llm", "vision", "ocr", "browser", "context", "summarization", "logging", "ui_refresh")
ORDER = (QualityLevel.DISABLED, QualityLevel.MINIMAL, QualityLevel.REDUCED, QualityLevel.BALANCED, QualityLevel.FULL)
DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "quality_profiles.json"
KNOWN_STATES = {"IDLE", "NORMAL", "BUSY", "GAMING", "MEMORY_PRESSURE", "GPU_PRESSURE", "BATTERY_SAVER", "THERMAL_PRESSURE", "CRITICAL", "CREATIVE_WORK", "DEVELOPMENT"}


class AdaptiveQualityController:
    """Select quality recommendations from supplied state; no runtime integration occurs."""

    def __init__(self, config_path: str | Path | None = None) -> None:
        self._config, self._config_fallback = self._load_config(Path(config_path) if config_path else DEFAULT_CONFIG_PATH)
        self._last_profile: AdaptiveQualityProfile | None = None
        self._last_change_time: float | None = None
        self._recovery_observations = 0

    def get_policy_version(self) -> str:
        return str(self._config["policy_version"])

    def select_quality(self, *, runtime_state: Any = "NORMAL", runtime_state_confidence: float | None = None,
                       pressure_metrics: Any = None, resource_budget: Any = None, admission_decision: Any = None,
                       workload_profile: Any = None, task_priority: Any = None, hardware_tier: Any = "BALANCED",
                       user_overrides: Mapping[str, Any] | None = None, current_quality_profile: Any = None,
                       current_time: float | datetime | None = None, capability_requirements: Mapping[str, Any] | None = None,
                       voice_enabled: bool | None = None, vision_required: bool | None = None,
                       browser_required: bool | None = None, local_model_required: bool | None = None,
                       gaming_policy: Any = None, **_: Any) -> AdaptiveQualityProfile:
        runtime = _data(runtime_state)
        state = _text(runtime.get("primary_state") or runtime.get("state") if runtime else runtime_state, "NORMAL")
        unknown_state = state not in KNOWN_STATES
        if unknown_state: state = "BUSY"
        admission = _text(_data(admission_decision).get("decision") if _data(admission_decision) else admission_decision, "RUN_BALANCED")
        budget, workload, priority, overrides = _data(resource_budget), _data(workload_profile), _priority(task_priority), dict(user_overrides or {})
        gaming = _data(gaming_policy)
        if gaming.get("active"):
            caps = _data(gaming.get("quality_caps"))
            overrides["maximum_capability_levels"] = {**dict(overrides.get("maximum_capability_levels") or {}), **caps}
        power_thermal = _data(_.get("power_thermal_decision"))
        policy_limits = _data(power_thermal.get("quality_limits"))
        if policy_limits:
            ceiling = _text(policy_limits.get("vision_quality_ceiling"), "")
            mapping = {"HIGH": "FULL", "MEDIUM": "BALANCED", "LOW": "REDUCED", "MINIMAL": "MINIMAL", "OFF": "DISABLED"}
            if ceiling in mapping:
                overrides["maximum_capability_levels"] = {**dict(overrides.get("maximum_capability_levels") or {}), "vision": mapping[ceiling]}
        if voice_enabled is False:
            overrides["_voice_explicitly_disabled"] = True
        requirements = {str(k): bool(v) for k, v in dict(capability_requirements or {}).items() if str(k) in CAPABILITIES}
        requirements.update({"speech_recognition": bool(voice_enabled) if voice_enabled is not None else requirements.get("speech_recognition", bool(workload.get("uses_voice"))),
                             "vision": bool(vision_required) if vision_required is not None else requirements.get("vision", bool(workload.get("uses_vision"))),
                             "browser": bool(browser_required) if browser_required is not None else requirements.get("browser", bool(workload.get("uses_browser"))),
                             "local_llm": bool(local_model_required) if local_model_required is not None else requirements.get("local_llm", bool(workload.get("requires_model")))})
        now = _time(current_time)
        target, reasons, constraints = self._base_level(state, admission, _text(hardware_tier, "BALANCED"), budget, overrides)
        if unknown_state: reasons.append("Unknown runtime state used conservative BUSY policy.")
        if self._config_fallback: reasons.append("Quality configuration unavailable or invalid; built-in safe defaults used.")
        previous = _profile(current_quality_profile) or self._last_profile
        hard_policy_override = _has_hard_policy_override(overrides, admission)
        target, recovery_note = self._stabilize(target, previous, now, state, hard_policy_override)
        if recovery_note: reasons.append(recovery_note)
        if overrides.get("text_only_mode"):
            reasons.append("Text-only mode disables speech recognition and TTS.")
            constraints.append("Text-only user policy override applied.")
        decisions: dict[str, CapabilityQualityDecision] = {}
        configured_capabilities = self._config["profiles"].get(self._profile_name(state, target), {}).get("capabilities", {})
        for capability in CAPABILITIES:
            level = self._capability_level(capability, target, state, admission, priority, overrides, requirements, budget)
            if capability in configured_capabilities:
                level = _min(level, _safe_quality(configured_capabilities[capability]))
            old = previous.capabilities.get(capability).quality_level if previous and capability in previous.capabilities else None
            changed = old is not None and old != level
            override_reason = _capability_override_reason(capability, overrides, admission)
            local_reasons = [reason for reason in reasons if not (override_reason and "recovery" in reason.lower())]
            if override_reason:
                local_reasons.append(override_reason)
            if changed: local_reasons.append(f"Changed from {old.value} to {level.value}.")
            decisions[capability] = CapabilityQualityDecision(capability, level, _settings(capability, level), local_reasons, list(constraints), old, changed, level is not QualityLevel.DISABLED or not requirements.get(capability, False))
        # Overall quality describes the intended profile, not the lowest optional
        # capability: CRITICAL may disable individual expensive capabilities.
        overall = target
        generated = datetime.fromtimestamp(now, timezone.utc)
        profile = AdaptiveQualityProfile(f"quality-{int(now * 1000)}", generated, state, admission, overall, decisions,
                                         reasons, constraints, not hard_policy_override and (recovery_note == "" or "recovery" in recovery_note.lower()),
                                         3.0 if state == "CRITICAL" else 10.0, self.get_policy_version(),
                                         {"runtime_state_confidence": runtime_state_confidence, "requirements": requirements, "policy_only": True, "gaming_policy_active": bool(gaming.get("active"))})
        if any(d.changed for d in decisions.values()):
            LOGGER.info("Adaptive quality profile selected state=%s overall=%s", state, overall.value)
            self._last_change_time = now
        self._last_profile = profile
        return profile

    @staticmethod
    def _profile_name(state: str, target: QualityLevel) -> str:
        names = {"BUSY": "BUSY_REDUCED", "GAMING": "GAMING_MINIMAL", "MEMORY_PRESSURE": "MEMORY_PRESSURE",
                 "GPU_PRESSURE": "GPU_PRESSURE", "BATTERY_SAVER": "BATTERY_SAVER", "CRITICAL": "CRITICAL_MINIMAL"}
        return names.get(state, "NORMAL_FULL" if target is QualityLevel.FULL else "NORMAL_BALANCED")

    def _base_level(self, state: str, admission: str, hardware: str, budget: dict[str, Any], overrides: dict[str, Any]) -> tuple[QualityLevel, list[str], list[str]]:
        level = QualityLevel.FULL if hardware in {"HIGH", "VERY_HIGH"} else QualityLevel.BALANCED
        reasons, constraints = [f"Runtime state {state}."], []
        state_levels = {"BUSY": QualityLevel.REDUCED, "GAMING": QualityLevel.MINIMAL, "MEMORY_PRESSURE": QualityLevel.REDUCED, "GPU_PRESSURE": QualityLevel.REDUCED, "BATTERY_SAVER": QualityLevel.REDUCED, "THERMAL_PRESSURE": QualityLevel.MINIMAL, "CRITICAL": QualityLevel.MINIMAL}
        if state in state_levels: level, reasons = state_levels[state], [f"{state} policy limits resource use."]
        if hardware in {"LOW", "MINIMAL", "UNKNOWN"}: level = _min(level, QualityLevel.BALANCED); constraints.append("Hardware tier caps quality.")
        caps = {"RUN_FULL": QualityLevel.FULL, "RUN_BALANCED": QualityLevel.BALANCED, "RUN_REDUCED": QualityLevel.REDUCED,
                "QUEUE": QualityLevel.MINIMAL, "REJECT_TEMPORARILY": QualityLevel.MINIMAL, "REJECT_UNSUPPORTED": QualityLevel.DISABLED, "REQUIRE_USER_CHOICE": QualityLevel.MINIMAL}
        if admission in caps: level = _min(level, caps[admission]); constraints.append(f"Admission mode {admission} applied.")
        limit = _text(_nested(budget, "quality", "quality_limit") or budget.get("quality_limit"), "")
        if limit in {"OFF", "MINIMAL", "LOW", "MEDIUM", "HIGH"}:
            mapped = {"OFF": QualityLevel.DISABLED, "MINIMAL": QualityLevel.MINIMAL, "LOW": QualityLevel.REDUCED, "MEDIUM": QualityLevel.BALANCED, "HIGH": QualityLevel.FULL}[limit]
            level = _min(level, mapped); constraints.append("Resource budget quality limit applied.")
        if overrides.get("prefer_performance"): level = _min(level, QualityLevel.REDUCED); reasons.append("Performance preference applied.")
        return level, reasons, constraints

    def _stabilize(self, target: QualityLevel, previous: AdaptiveQualityProfile | None, now: float, state: str,
                   hard_policy_override: bool = False) -> tuple[QualityLevel, str]:
        if hard_policy_override or previous is None or state == "CRITICAL" or _rank(target) <= _rank(previous.overall_quality_level):
            self._recovery_observations = 0
            return target, ""
        self._recovery_observations += 1
        hold = float(self._config["stabilization"]["upgrade_hold_seconds"])
        last = self._last_change_time if self._last_change_time is not None else now
        if now - last < hold:
            return previous.overall_quality_level, "Quality recovery blocked by upgrade hold time."
        if self._recovery_observations < int(self._config["stabilization"]["stable_recovery_observations"]):
            return previous.overall_quality_level, "Quality recovery awaits stable observations."
        step = int(self._config["stabilization"]["recovery_step_limit"])
        return ORDER[min(_rank(previous.overall_quality_level) + step, _rank(target))], "Recovery step applied gradually."

    def _capability_level(self, cap: str, target: QualityLevel, state: str, admission: str, priority: str, overrides: dict[str, Any], required: dict[str, bool], budget: dict[str, Any]) -> QualityLevel:
        level = target
        if cap in {"vision", "local_llm"} and state == "GPU_PRESSURE": level = _down(level)
        if cap in {"context", "local_llm", "browser", "summarization", "vision"} and state == "MEMORY_PRESSURE": level = _down(level)
        if cap in {"tts", "vision", "browser", "context", "ui_refresh", "logging", "local_llm"} and state == "GAMING": level = _min(level, QualityLevel.REDUCED if cap == "browser" else QualityLevel.MINIMAL)
        if cap in {"vision", "tts", "local_llm", "summarization", "browser", "ui_refresh"} and state == "BATTERY_SAVER": level = _down(level)
        if state == "CRITICAL" and cap in {"vision", "ocr", "browser", "summarization", "local_llm"}: level = QualityLevel.DISABLED
        if cap == "speech_recognition" and required.get(cap) and state == "GAMING": level = _max(level, QualityLevel.REDUCED)
        if cap == "logging": level = _max(level, QualityLevel.MINIMAL)
        if priority in {"SECURITY", "CRITICAL_SYSTEM"} and cap in {"logging", "context"}: level = _max(level, QualityLevel.REDUCED)
        if overrides.get("text_only_mode") and cap in {"speech_recognition", "tts"}: return QualityLevel.DISABLED
        if overrides.get("_voice_explicitly_disabled") and cap == "speech_recognition": return QualityLevel.DISABLED
        if cap == "tts" and overrides.get("tts_enabled") is False: return QualityLevel.DISABLED
        maximum = dict(overrides.get("maximum_capability_levels") or {}).get(cap)
        minimum = dict(overrides.get("minimum_capability_levels") or {}).get(cap)
        if maximum: level = _min(level, _safe_quality(maximum))
        if minimum and not state == "CRITICAL": level = _max(level, _safe_quality(minimum))
        if required.get(cap) and level is QualityLevel.DISABLED and admission != "REJECT_UNSUPPORTED": level = QualityLevel.MINIMAL
        return level

    @staticmethod
    def _load_config(path: Path) -> tuple[dict[str, Any], bool]:
        fallback = {"policy_version": "1.0-fallback", "profiles": {}, "stabilization": {"downgrade_hold_seconds": 0, "upgrade_hold_seconds": 30, "recovery_step_limit": 1, "stable_recovery_observations": 1}}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not data.get("policy_version") or not isinstance(data.get("profiles"), dict): raise ValueError("missing required policy fields")
            settings = data.get("stabilization")
            if not isinstance(settings, dict) or any(key not in settings for key in fallback["stabilization"]): raise ValueError("invalid stabilization")
            return data, False
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            LOGGER.warning("Adaptive quality configuration fallback: %s", exc)
            return fallback, True


def _settings(capability: str, level: QualityLevel) -> dict[str, Any]:
    key = {QualityLevel.FULL: "high", QualityLevel.BALANCED: "standard", QualityLevel.REDUCED: "reduced", QualityLevel.MINIMAL: "minimal", QualityLevel.DISABLED: "disabled"}[level]
    settings = {"speech_recognition": {"model_preference": key, "decoding": key}, "tts": {"response_length": key}, "local_llm": {"model_tier": key, "context_allowance_percent": {"high": 100, "standard": 70, "reduced": 40, "minimal": 15, "disabled": 0}[key]}, "vision": {"mode": key}, "ocr": {"detail": key}, "browser": {"parallelism": {"high": 4, "standard": 2, "reduced": 1, "minimal": 1, "disabled": 0}[key]}, "context": {"allowance_percent": {"high": 100, "standard": 70, "reduced": 40, "minimal": 15, "disabled": 0}[key]}, "summarization": {"depth": key}, "logging": {"detail": key, "preserve_critical_events": True}, "ui_refresh": {"refresh_mode": key}}
    return settings[capability]

def _data(value: Any) -> dict[str, Any]:
    if value is None: return {}
    if isinstance(value, Mapping): return {str(k): _plain(v) for k, v in value.items()}
    if hasattr(value, "to_dict"): return _data(value.to_dict())
    if is_dataclass(value): return _data(asdict(value))
    return {str(k): _plain(v) for k, v in vars(value).items()} if hasattr(value, "__dict__") else {}
def _plain(v: Any) -> Any:
    if isinstance(v, Enum): return v.value
    if is_dataclass(v): return _data(asdict(v))
    if isinstance(v, Mapping): return _data(v)
    return v
def _text(value: Any, default: str = "") -> str: return str(value.value if isinstance(value, Enum) else value or default).strip().upper()
def _nested(data: dict[str, Any], group: str, key: str) -> Any: return data.get(group, {}).get(key) if isinstance(data.get(group), dict) else None
def _priority(value: Any) -> str:
    data = _data(value); return _text(data.get("assigned_priority") or data.get("base_priority") if data else value, "BACKGROUND_TASK")
def _rank(level: QualityLevel) -> int: return ORDER.index(level)
def _min(a: QualityLevel, b: QualityLevel) -> QualityLevel: return a if _rank(a) <= _rank(b) else b
def _max(a: QualityLevel, b: QualityLevel) -> QualityLevel: return a if _rank(a) >= _rank(b) else b
def _down(level: QualityLevel) -> QualityLevel: return ORDER[max(0, _rank(level) - 1)]
def _safe_quality(value: Any) -> QualityLevel:
    try: return QualityLevel(str(value).upper())
    except ValueError: return QualityLevel.MINIMAL
def _has_hard_policy_override(overrides: dict[str, Any], admission: str) -> bool:
    return bool(overrides.get("text_only_mode") or overrides.get("_voice_explicitly_disabled") or
                overrides.get("tts_enabled") is False or overrides.get("maximum_capability_levels") or
                admission in {"REJECT_TEMPORARILY", "REJECT_UNSUPPORTED", "REQUIRE_USER_CHOICE", "QUEUE"})
def _capability_override_reason(capability: str, overrides: dict[str, Any], admission: str) -> str:
    if overrides.get("text_only_mode"):
        if capability == "speech_recognition": return "Text-only mode disables speech recognition."
        if capability == "tts": return "Text-only mode disables TTS."
    if overrides.get("_voice_explicitly_disabled") and capability == "speech_recognition":
        return "Voice input is explicitly disabled by user policy."
    if overrides.get("tts_enabled") is False and capability == "tts":
        return "TTS is explicitly disabled by user policy."
    if capability in dict(overrides.get("maximum_capability_levels") or {}):
        return "Maximum capability level user policy applied."
    if admission == "REJECT_UNSUPPORTED": return "Admission policy reports this workload as unsupported."
    if admission in {"REJECT_TEMPORARILY", "QUEUE", "REQUIRE_USER_CHOICE"}:
        return f"Admission policy {admission} limits active quality."
    return ""
def _time(value: float | datetime | None) -> float:
    if isinstance(value, datetime): return value.replace(tzinfo=timezone.utc).timestamp() if value.tzinfo is None else value.timestamp()
    return float(value) if value is not None else datetime.now(timezone.utc).timestamp()
def _profile(value: Any) -> AdaptiveQualityProfile | None:
    if isinstance(value, AdaptiveQualityProfile): return value
    try: return AdaptiveQualityProfile.from_dict(_data(value)) if value else None
    except (TypeError, ValueError): return None
