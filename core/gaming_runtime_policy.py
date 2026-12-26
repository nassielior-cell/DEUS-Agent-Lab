# SPDX-License-Identifier: MPL-2.0
"""Deterministic assistant-only Gaming / Heavy Foreground runtime policy."""
from __future__ import annotations

from dataclasses import asdict, is_dataclass
from typing import Any, Mapping

from schemas.gaming_policy_schema import GamingPolicyMode, GamingRuntimePolicyDecision


_SAFEGUARDS = [
    "Never interfere with the foreground application.",
    "Never inject into games.",
    "Never read protected memory.",
    "Never manipulate unrelated user processes.",
    "Recommendations apply only to assistant-owned runtime work.",
]
_PRESSURE_STATES = {"GAMING", "GPU_PRESSURE"}


class GamingRuntimePolicy:
    """Stateful hysteresis over read-only Runtime State and foreground signals.

    The class only returns recommendations.  It neither discovers processes nor
    performs any system action, keeping foreground applications out of scope.
    """

    def __init__(self, *, stable_recovery_observations: int = 2) -> None:
        if isinstance(stable_recovery_observations, bool) or stable_recovery_observations < 1:
            raise ValueError("stable_recovery_observations must be positive")
        self._stable_recovery_observations = int(stable_recovery_observations)
        self._active = False
        self._recovery_observations = 0

    def decide(self, runtime_state: Any, *, foreground_activity: Any = None) -> GamingRuntimePolicyDecision:
        state = _mapping(runtime_state)
        foreground = _mapping(foreground_activity)
        names = _states(state)
        heavy_foreground = _is_heavy_foreground(foreground)
        trigger = next((name for name in ("GPU_PRESSURE", "GAMING") if name in names), None)
        if trigger is None and "BUSY" in names and heavy_foreground:
            trigger = "HEAVY_FOREGROUND"
        if trigger:
            self._active = True
            self._recovery_observations = 0
            return self._active_decision(GamingPolicyMode(trigger), names)
        if self._active:
            self._recovery_observations += 1
            if self._recovery_observations < self._stable_recovery_observations:
                return self._recovery_decision()
            self._active = False
            self._recovery_observations = 0
        return self._normal_decision()

    def _active_decision(self, mode: GamingPolicyMode, names: set[str]) -> GamingRuntimePolicyDecision:
        label = "GPU pressure" if mode is GamingPolicyMode.GPU_PRESSURE else "gaming" if mode is GamingPolicyMode.GAMING else "heavy foreground workload"
        vision = "REGION_ONLY" if mode is not GamingPolicyMode.GPU_PRESSURE else "REGION_ONLY"
        return GamingRuntimePolicyDecision(
            mode=mode, assistant_priority="LOWER_PROCESS_PRIORITY", background_tasks="LIMIT_1", maintenance="PAUSED",
            tts="REDUCED", vision=vision, browser="SERIAL", preferred_model="SMALL",
            interactive_assistance="ENABLED", recovery="AUTO", active=True,
            pause_tasks=[{"task_class": "MAINTENANCE", "action": "PAUSE", "scope": "assistant"}],
            model_actions=[{"action": "AVOID_LOAD", "model_tier": "LARGE", "scope": "assistant"}, {"action": "PREFER", "model_tier": "SMALL", "scope": "assistant"}],
            quality_caps={"tts": "REDUCED", "vision": "MINIMAL", "browser": "REDUCED", "local_llm": "MINIMAL"},
            capability_settings={"max_background_tasks": 1, "max_heavy_tasks": 0, "browser_parallelism": 1, "preferred_model_tier": "SMALL", "vision_mode": "REGION"},
            safeguards=list(_SAFEGUARDS), reasons=[f"{label.capitalize()} activates assistant-only foreground protection.", "Lightweight interactive assistance remains available."] + (["BUSY is also active."] if "BUSY" in names else []),
        )

    def _recovery_decision(self) -> GamingRuntimePolicyDecision:
        return GamingRuntimePolicyDecision(
            mode=GamingPolicyMode.RECOVERY, assistant_priority="LOWER_PROCESS_PRIORITY", background_tasks="LIMIT_1", maintenance="PAUSED",
            tts="REDUCED", vision="REGION_ONLY", browser="SERIAL", preferred_model="SMALL", interactive_assistance="ENABLED",
            recovery="AUTO_GRADUAL", active=True, recovery_step=self._recovery_observations,
            pause_tasks=[{"task_class": "MAINTENANCE", "action": "PAUSE", "scope": "assistant"}],
            model_actions=[{"action": "AVOID_LOAD", "model_tier": "LARGE", "scope": "assistant"}],
            quality_caps={"tts": "REDUCED", "vision": "MINIMAL", "browser": "REDUCED", "local_llm": "MINIMAL"},
            capability_settings={"max_background_tasks": 1, "max_heavy_tasks": 0, "browser_parallelism": 1, "preferred_model_tier": "SMALL", "vision_mode": "REGION"},
            safeguards=list(_SAFEGUARDS), reasons=["Pressure cleared; holding reduced assistant settings until recovery is stable."],
        )

    def _normal_decision(self) -> GamingRuntimePolicyDecision:
        return GamingRuntimePolicyDecision(
            mode=GamingPolicyMode.NORMAL, assistant_priority="NORMAL", background_tasks="NORMAL", maintenance="ENABLED",
            tts="NORMAL", vision="STANDARD", browser="NORMAL", preferred_model="BALANCED", interactive_assistance="ENABLED",
            recovery="AUTO", active=False, safeguards=list(_SAFEGUARDS), reasons=["No gaming, GPU pressure, or heavy foreground trigger is active."],
        )


def decide_gaming_runtime_policy(runtime_state: Any, *, foreground_activity: Any = None) -> GamingRuntimePolicyDecision:
    """One-shot convenience API; use :class:`GamingRuntimePolicy` for hysteresis."""
    return GamingRuntimePolicy().decide(runtime_state, foreground_activity=foreground_activity)


def _mapping(value: Any) -> Mapping[str, Any]:
    if isinstance(value, Mapping): return value
    if hasattr(value, "to_dict"): return value.to_dict()
    if is_dataclass(value): return asdict(value)
    return {}
def _states(value: Mapping[str, Any]) -> set[str]:
    result = {str(value.get("primary_state", "")).split(".")[-1].upper()}
    result.update(str(item).split(".")[-1].upper() for item in value.get("active_states", []))
    return result
def _is_heavy_foreground(value: Mapping[str, Any]) -> bool:
    category = str(value.get("category", "")).split(".")[-1].upper()
    return category in {"GAME", "CREATIVE"} or _true(value.get("gpu_heavy_hint")) or _true(value.get("fullscreen"))
def _true(value: Any) -> bool:
    return value is True or (isinstance(value, str) and value.strip().lower() in {"true", "yes", "1"})
