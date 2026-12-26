# SPDX-License-Identifier: MPL-2.0
from __future__ import annotations

import hashlib
import json
import sys
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.paths import PROJECT_ROOT
from schemas.foreground_activity_schema import (
    ApplicationCategory,
    ForegroundActivitySnapshot,
)
from schemas.hardware_profile_schema import CapabilityTier, HardwareProfile
from schemas.resource_budget_schema import (
    AssistantUsage,
    BackgroundBudget,
    BrowserBudget,
    CpuBudget,
    HeavyTaskBudget,
    MemoryBudget,
    ModelBudget,
    ModelTierLimit,
    PollingBudget,
    PollingLimit,
    QualityBudget,
    QualityLimit,
    ResourceBudget,
    ResourceBudgetValidationError,
    SafetyBudget,
    UserApplicationUsage,
    UserRuntimePolicy,
    WorkerBudget,
)
from schemas.runtime_state_schema import RuntimeState, RuntimeStateId


DEFAULT_BUDGET_CONFIG_PATH = PROJECT_ROOT / "config" / "resource_budget_defaults.json"
QUALITY_ORDER = [
    QualityLimit.OFF,
    QualityLimit.MINIMAL,
    QualityLimit.LOW,
    QualityLimit.MEDIUM,
    QualityLimit.HIGH,
]
MODEL_ORDER = [
    ModelTierLimit.NONE,
    ModelTierLimit.SMALL,
    ModelTierLimit.MEDIUM,
    ModelTierLimit.LARGE,
    ModelTierLimit.VERY_LARGE,
]
POLLING_ORDER = [
    PollingLimit.OFF,
    PollingLimit.MINIMAL,
    PollingLimit.NORMAL,
    PollingLimit.FREQUENT,
]
STATE_ORDER = [
    RuntimeStateId.IDLE,
    RuntimeStateId.NORMAL,
    RuntimeStateId.BUSY,
    RuntimeStateId.DEVELOPMENT,
    RuntimeStateId.CREATIVE_WORK,
    RuntimeStateId.BATTERY_SAVER,
    RuntimeStateId.GAMING,
    RuntimeStateId.MEMORY_PRESSURE,
    RuntimeStateId.GPU_PRESSURE,
    RuntimeStateId.THERMAL_PRESSURE,
    RuntimeStateId.CRITICAL,
]


@dataclass(frozen=True)
class ResourceBudgetDefaults:
    """Loaded resource-budget defaults."""

    hardware_tiers: dict[str, Any]
    runtime_state_overrides: dict[str, Any]
    foreground_overrides: dict[str, str]
    usage_pressure: dict[str, Any]
    schema_version: str = "1.0"

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ResourceBudgetDefaults":
        if not isinstance(data, dict):
            raise ResourceBudgetValidationError("resource budget defaults must be a JSON object")
        required = {
            "schema_version",
            "hardware_tiers",
            "runtime_state_overrides",
            "foreground_overrides",
            "usage_pressure",
        }
        missing = required - set(data)
        if missing:
            raise ResourceBudgetValidationError(
                f"resource budget defaults missing: {', '.join(sorted(missing))}"
            )
        defaults = cls(
            schema_version=str(data["schema_version"]),
            hardware_tiers=deepcopy(data["hardware_tiers"]),
            runtime_state_overrides=deepcopy(data["runtime_state_overrides"]),
            foreground_overrides=deepcopy(data["foreground_overrides"]),
            usage_pressure=deepcopy(data["usage_pressure"]),
        )
        defaults.validate()
        return defaults

    @classmethod
    def from_json_file(cls, path: str | Path) -> "ResourceBudgetDefaults":
        try:
            with Path(path).open("r", encoding="utf-8") as handle:
                data = json.load(handle)
        except OSError as exc:
            raise ResourceBudgetValidationError(
                f"unable to read resource budget defaults {path}: {exc}"
            ) from exc
        except json.JSONDecodeError as exc:
            raise ResourceBudgetValidationError(
                f"invalid resource budget defaults JSON in {path}: {exc}"
            ) from exc
        return cls.from_dict(data)

    def validate(self) -> None:
        hardware_keys = set(self.hardware_tiers)
        required_hardware = {tier.value for tier in CapabilityTier}
        if hardware_keys != required_hardware:
            raise ResourceBudgetValidationError(
                "resource budget defaults must define every hardware tier"
            )
        state_keys = set(self.runtime_state_overrides)
        required_states = {state.value for state in RuntimeStateId}
        if state_keys != required_states:
            raise ResourceBudgetValidationError(
                "resource budget defaults must define every runtime state"
            )
        for tier, data in self.hardware_tiers.items():
            _validate_budget_dict(f"hardware_tiers.{tier}", data)


class ResourceBudgeter:
    """Pure deterministic calculator for current assistant resource limits."""

    def __init__(
        self,
        defaults: ResourceBudgetDefaults | dict[str, Any] | None = None,
        *,
        defaults_path: str | Path | None = DEFAULT_BUDGET_CONFIG_PATH,
    ) -> None:
        self.defaults = self._resolve_defaults(defaults, defaults_path)

    def project_request_demand(self, demand):
        """Pure whole-body estimate beneath existing actual admission owners.

        Declared component numbers are not measured resources, model availability,
        a capacity fit or a load grant. Logical roles never multiply main weights.
        No registry construction, source/capture/telemetry I/O or retention occurs.
        """
        from schemas.resource_budget_schema import RequestAllocationV1, RequestResourceDemandV1
        if type(demand) is not RequestResourceDemandV1:
            raise ResourceBudgetValidationError("typed_request_resource_demand_required")
        if (type(demand.allocations) is not tuple or not 1 <= len(demand.allocations) <= 8
                or any(type(v) is not RequestAllocationV1 for v in demand.allocations)):
            raise ResourceBudgetValidationError("bounded_typed_request_allocations_required")
        allocations = tuple(RequestAllocationV1(v.kind, v.ram_bytes, v.vram_bytes, v.source_reference)
            for v in demand.allocations)
        checked = RequestResourceDemandV1(allocations, demand.main_model_copies, demand.logical_role_count)
        return {"request_resource_schema_version": 1,
            "allocations": [{"kind": v.kind.value, "ram_bytes": v.ram_bytes, "vram_bytes": v.vram_bytes,
                "source_reference": v.source_reference} for v in checked.allocations],
            "ram_bytes": sum(v.ram_bytes for v in checked.allocations),
            "vram_bytes": sum(v.vram_bytes for v in checked.allocations),
            "declared_main_model_copies": checked.main_model_copies,
            "logical_role_count": checked.logical_role_count, "main_model_default": "SERIAL_ONE_SHARED_WEIGHTS",
            "confidence": "DECLARED_NOT_MEASURED", "capacity_fit": "NOT_ESTABLISHED",
            "model_availability": "NOT_ESTABLISHED", "resource_admission_granted": False,
            "effect_authority": False, "permission_authority": False}

    def calculate(
        self,
        hardware_profile: HardwareProfile | dict[str, Any],
        runtime_state: RuntimeState | dict[str, Any],
        *,
        foreground_activity: ForegroundActivitySnapshot | dict[str, Any] | None = None,
        assistant_usage: AssistantUsage | dict[str, Any] | None = None,
        user_application_usage: UserApplicationUsage | dict[str, Any] | None = None,
        user_policy: UserRuntimePolicy | dict[str, Any] | None = None,
        power_thermal_decision: Any = None,
        timestamp: datetime | str | None = None,
    ) -> ResourceBudget:
        profile = _coerce_profile(hardware_profile)
        state = _coerce_runtime_state(runtime_state)
        foreground = _coerce_foreground(foreground_activity)
        assistant = _coerce_assistant_usage(assistant_usage)
        user_usage = _coerce_user_usage(user_application_usage)
        policy = _coerce_user_policy(user_policy)
        evaluated_at = _coerce_timestamp(timestamp) or _coerce_timestamp(state.timestamp)
        if evaluated_at is None:
            evaluated_at = datetime.now(timezone.utc)

        tier = profile.capability_tier.value
        budget = deepcopy(self.defaults.hardware_tiers[tier])
        reasons = [f"Base budget selected for hardware tier {tier}."]

        active_states = self._active_states_with_foreground(state, foreground, reasons)
        for active_state in active_states:
            self._apply_state_override(budget, active_state, reasons)

        self._apply_hardware_capacity_caps(budget, profile, reasons)
        self._apply_usage_pressure(budget, assistant, user_usage, reasons)
        self._apply_policy(budget, policy, reasons)
        self._apply_power_thermal_policy(budget, power_thermal_decision, reasons)
        self._normalize_minimums(budget)

        timestamp_text = evaluated_at.isoformat()
        resource_budget_id = self._budget_id(timestamp_text, tier, active_states, budget)
        return ResourceBudget(
            resource_budget_id=resource_budget_id,
            timestamp=timestamp_text,
            hardware_tier=tier,
            runtime_state=state.primary_state.value,
            cpu=CpuBudget(**budget["cpu"]),
            ram=MemoryBudget(**budget["ram"]),
            vram=MemoryBudget(**budget["vram"]),
            workers=WorkerBudget(**budget["workers"]),
            heavy_tasks=HeavyTaskBudget(**budget["heavy_tasks"]),
            browser=BrowserBudget(**budget["browser"]),
            vision=QualityBudget(**budget["vision"]),
            voice=QualityBudget(**budget["voice"]),
            models=ModelBudget(**budget["models"]),
            background=BackgroundBudget(**budget["background"]),
            polling=PollingBudget(**budget["polling"]),
            safety=SafetyBudget(**budget["safety"]),
            reasons=reasons,
            reevaluate_after_seconds=int(budget["reevaluate_after_seconds"]),
        )

    def _active_states_with_foreground(
        self,
        state: RuntimeState,
        foreground: ForegroundActivitySnapshot | None,
        reasons: list[str],
    ) -> list[RuntimeStateId]:
        active = set(state.active_states)
        active.add(state.primary_state)
        if foreground is not None:
            mapped = self.defaults.foreground_overrides.get(foreground.category.value)
            if mapped:
                active.add(RuntimeStateId(mapped))
                reasons.append(
                    f"Foreground {foreground.category.value} applies {mapped} budget limits."
                )
        ordered = [candidate for candidate in STATE_ORDER if candidate in active]
        if RuntimeStateId.CRITICAL in active and ordered[-1] is not RuntimeStateId.CRITICAL:
            ordered = [item for item in ordered if item is not RuntimeStateId.CRITICAL]
            ordered.append(RuntimeStateId.CRITICAL)
        return ordered

    def _apply_state_override(
        self,
        budget: dict[str, Any],
        state: RuntimeStateId,
        reasons: list[str],
    ) -> None:
        override = self.defaults.runtime_state_overrides[state.value]
        multipliers = override.get("multipliers", {})
        if "cpu" in multipliers:
            budget["cpu"]["assistant_max_percent"] = _scaled_int(
                budget["cpu"]["assistant_max_percent"],
                multipliers["cpu"],
            )
        if "ram" in multipliers:
            budget["ram"]["assistant_max_mb"] = _scaled_int(
                budget["ram"]["assistant_max_mb"],
                multipliers["ram"],
            )
        if "vram" in multipliers:
            budget["vram"]["assistant_max_mb"] = _scaled_int(
                budget["vram"]["assistant_max_mb"],
                multipliers["vram"],
            )

        reserve_multipliers = override.get("required_free_mb", {})
        if "ram" in reserve_multipliers:
            budget["ram"]["required_free_mb"] = max(
                budget["ram"]["required_free_mb"],
                _scaled_int(budget["ram"]["required_free_mb"], reserve_multipliers["ram"]),
            )
        if "vram" in reserve_multipliers:
            budget["vram"]["required_free_mb"] = max(
                budget["vram"]["required_free_mb"],
                _scaled_int(budget["vram"]["required_free_mb"], reserve_multipliers["vram"]),
            )

        _cap_nested(budget, "cpu", "assistant_max_percent", override.get("max_cpu_percent"))
        _cap_nested(budget, "ram", "assistant_max_mb", override.get("max_ram_mb"))
        _cap_nested(budget, "vram", "assistant_max_mb", override.get("max_vram_mb"))
        _cap_nested(budget, "workers", "max_concurrent", override.get("max_workers"))
        _cap_nested(budget, "heavy_tasks", "max_heavy_tasks", override.get("max_heavy_tasks"))
        _cap_nested(budget, "browser", "max_tabs", override.get("max_browser_tabs"))
        if "worker_delta" in override:
            budget["workers"]["max_concurrent"] += int(override["worker_delta"])
        if "browser_tab_delta" in override:
            budget["browser"]["max_tabs"] += int(override["browser_tab_delta"])
        if "vision_quality_limit" in override:
            budget["vision"]["quality_limit"] = _lower_quality(
                budget["vision"]["quality_limit"],
                override["vision_quality_limit"],
            )
        if "voice_quality_limit" in override:
            budget["voice"]["quality_limit"] = _lower_quality(
                budget["voice"]["quality_limit"],
                override["voice_quality_limit"],
            )
        if "maximum_model_tier" in override:
            budget["models"]["maximum_model_tier"] = _lower_model_tier(
                budget["models"]["maximum_model_tier"],
                override["maximum_model_tier"],
            )
        if "allow_background_tasks" in override:
            budget["background"]["allow_background_tasks"] = (
                budget["background"]["allow_background_tasks"]
                and bool(override["allow_background_tasks"])
            )
        if "polling_limit" in override:
            budget["polling"]["polling_limit"] = _lower_polling(
                budget["polling"]["polling_limit"],
                override["polling_limit"],
            )
        if "reevaluate_after_seconds" in override:
            budget["reevaluate_after_seconds"] = min(
                int(budget["reevaluate_after_seconds"]),
                int(override["reevaluate_after_seconds"]),
            )
        if state is not RuntimeStateId.NORMAL:
            reasons.append(f"{state.value} runtime state tightened the budget.")

    def _apply_hardware_capacity_caps(
        self,
        budget: dict[str, Any],
        profile: HardwareProfile,
        reasons: list[str],
    ) -> None:
        if profile.total_ram_gb is not None:
            total_ram_mb = int(float(profile.total_ram_gb) * 1024)
            cap = max(256, total_ram_mb - budget["ram"]["required_free_mb"])
            if budget["ram"]["assistant_max_mb"] > cap:
                budget["ram"]["assistant_max_mb"] = cap
                reasons.append("RAM budget capped by detected total RAM and reserve.")
        if profile.dedicated_vram_gb is not None:
            total_vram_mb = int(float(profile.dedicated_vram_gb) * 1024)
            cap = max(128, total_vram_mb - budget["vram"]["required_free_mb"])
            if budget["vram"]["assistant_max_mb"] > cap:
                budget["vram"]["assistant_max_mb"] = cap
                reasons.append("VRAM budget capped by detected dedicated VRAM and reserve.")
        elif not profile.dedicated_gpu_present:
            budget["vram"]["assistant_max_mb"] = min(budget["vram"]["assistant_max_mb"], 128)
            budget["vision"]["quality_limit"] = _lower_quality(
                budget["vision"]["quality_limit"],
                QualityLimit.LOW.value,
            )
            reasons.append("No dedicated GPU detected; VRAM and vision limits are conservative.")

    def _apply_usage_pressure(
        self,
        budget: dict[str, Any],
        assistant: AssistantUsage,
        user_usage: UserApplicationUsage,
        reasons: list[str],
    ) -> None:
        pressure = self.defaults.usage_pressure
        multiplier = float(pressure["pressure_multiplier"])
        if user_usage.cpu_percent >= float(pressure["user_cpu_pressure_percent"]):
            budget["cpu"]["assistant_max_percent"] = _scaled_int(
                budget["cpu"]["assistant_max_percent"],
                multiplier,
            )
            reasons.append("User CPU workload pressure reduced assistant CPU budget.")
        if user_usage.gpu_percent >= float(pressure["user_gpu_pressure_percent"]):
            budget["vram"]["assistant_max_mb"] = _scaled_int(
                budget["vram"]["assistant_max_mb"],
                multiplier,
            )
            budget["vision"]["quality_limit"] = _lower_quality(
                budget["vision"]["quality_limit"],
                QualityLimit.LOW.value,
            )
            reasons.append("User GPU workload pressure reduced VRAM and vision budget.")
        if user_usage.ram_mb >= int(pressure["user_ram_pressure_mb"]):
            budget["ram"]["assistant_max_mb"] = _scaled_int(
                budget["ram"]["assistant_max_mb"],
                multiplier,
            )
            budget["ram"]["required_free_mb"] = _scaled_int(
                budget["ram"]["required_free_mb"],
                1.25,
            )
            reasons.append("User RAM workload pressure increased free RAM reserve.")
        if user_usage.vram_mb >= int(pressure["user_vram_pressure_mb"]):
            budget["vram"]["assistant_max_mb"] = _scaled_int(
                budget["vram"]["assistant_max_mb"],
                multiplier,
            )
            budget["vram"]["required_free_mb"] = _scaled_int(
                budget["vram"]["required_free_mb"],
                1.25,
            )
            reasons.append("User VRAM workload pressure increased free VRAM reserve.")
        if user_usage.browser_tab_count >= int(pressure["browser_tab_pressure_count"]):
            budget["browser"]["max_tabs"] = min(budget["browser"]["max_tabs"], 2)
            reasons.append("Existing user browser tab load reduced assistant tab budget.")

        high_fraction = float(pressure["assistant_high_usage_fraction"])
        if assistant.cpu_percent >= budget["cpu"]["assistant_max_percent"] * high_fraction:
            budget["cpu"]["assistant_max_percent"] = _scaled_int(
                budget["cpu"]["assistant_max_percent"],
                multiplier,
            )
            reasons.append("Current assistant CPU usage tightened CPU limit.")
        if assistant.ram_mb >= budget["ram"]["assistant_max_mb"] * high_fraction:
            budget["ram"]["assistant_max_mb"] = _scaled_int(
                budget["ram"]["assistant_max_mb"],
                multiplier,
            )
            reasons.append("Current assistant RAM usage tightened RAM limit.")
        if assistant.vram_mb >= budget["vram"]["assistant_max_mb"] * high_fraction:
            budget["vram"]["assistant_max_mb"] = _scaled_int(
                budget["vram"]["assistant_max_mb"],
                multiplier,
            )
            reasons.append("Current assistant VRAM usage tightened VRAM limit.")
        if assistant.worker_count >= max(1, int(budget["workers"]["max_concurrent"] * high_fraction)):
            budget["workers"]["max_concurrent"] = max(1, budget["workers"]["max_concurrent"] - 1)
            reasons.append("Current assistant worker usage tightened concurrent worker limit.")
        if assistant.heavy_task_count >= max(1, int(budget["heavy_tasks"]["max_heavy_tasks"] * high_fraction)):
            budget["heavy_tasks"]["max_heavy_tasks"] = 1
            reasons.append("Current assistant heavy-task usage tightened heavy-task limit.")
        if assistant.browser_tabs >= max(1, int(budget["browser"]["max_tabs"] * high_fraction)):
            budget["browser"]["max_tabs"] = max(1, budget["browser"]["max_tabs"] - 1)
            reasons.append("Current assistant browser usage tightened tab limit.")

    def _apply_policy(
        self,
        budget: dict[str, Any],
        policy: UserRuntimePolicy | None,
        reasons: list[str],
    ) -> None:
        if policy is None:
            return
        _cap_nested(budget, "cpu", "assistant_max_percent", policy.max_cpu_percent)
        _cap_nested(budget, "ram", "assistant_max_mb", policy.max_ram_mb)
        _cap_nested(budget, "vram", "assistant_max_mb", policy.max_vram_mb)
        _cap_nested(budget, "workers", "max_concurrent", policy.max_workers)
        _cap_nested(budget, "heavy_tasks", "max_heavy_tasks", policy.max_heavy_tasks)
        _cap_nested(budget, "browser", "max_tabs", policy.max_browser_tabs)
        if policy.maximum_model_tier is not None:
            budget["models"]["maximum_model_tier"] = _lower_model_tier(
                budget["models"]["maximum_model_tier"],
                policy.maximum_model_tier.value,
            )
        if policy.vision_quality_limit is not None:
            budget["vision"]["quality_limit"] = _lower_quality(
                budget["vision"]["quality_limit"],
                policy.vision_quality_limit.value,
            )
        if policy.voice_quality_limit is not None:
            budget["voice"]["quality_limit"] = _lower_quality(
                budget["voice"]["quality_limit"],
                policy.voice_quality_limit.value,
            )
        if policy.allow_background_tasks is not None:
            budget["background"]["allow_background_tasks"] = (
                budget["background"]["allow_background_tasks"]
                and policy.allow_background_tasks
            )
        reasons.append("User runtime policy ceilings were applied.")

    def _apply_power_thermal_policy(self, budget: dict[str, Any], decision: Any, reasons: list[str]) -> None:
        """Apply optional policy ceilings; this calculator retains final budget ownership."""
        if decision is None:
            return
        data = decision.to_dict() if hasattr(decision, "to_dict") else dict(decision)
        limits = data.get("resource_budget_modifiers", {})
        if not isinstance(limits, dict):
            raise ResourceBudgetValidationError("power thermal resource modifiers must be an object")
        def cap(name: str, group: str, key: str) -> None:
            value = limits.get(name)
            if value is not None: budget[group][key] = min(budget[group][key], max(1, int(value)))
        cap("max_background_workers", "workers", "max_concurrent")
        cap("max_heavy_tasks", "heavy_tasks", "max_heavy_tasks")
        for name, group in (("cpu_budget_multiplier", "cpu"), ("ram_budget_multiplier", "ram"), ("vram_budget_multiplier", "vram")):
            if name in limits:
                multiplier = min(1.0, max(0.01, float(limits[name])))
                budget[group]["assistant_max_percent" if group == "cpu" else "assistant_max_mb"] = _scaled_int(budget[group]["assistant_max_percent" if group == "cpu" else "assistant_max_mb"], multiplier)
        if "browser_tab_multiplier" in limits:
            budget["browser"]["max_tabs"] = _scaled_int(budget["browser"]["max_tabs"], min(1.0, max(0.01, float(limits["browser_tab_multiplier"]))))
        if "model_tier_ceiling" in limits: budget["models"]["maximum_model_tier"] = _lower_model_tier(budget["models"]["maximum_model_tier"], limits["model_tier_ceiling"])
        if "vision_quality_ceiling" in limits: budget["vision"]["quality_limit"] = _lower_quality(budget["vision"]["quality_limit"], limits["vision_quality_ceiling"])
        if "telemetry_polling_minimum_interval" in limits:
            polling = "MINIMAL" if int(limits["telemetry_polling_minimum_interval"]) >= 90 else "NORMAL"
            budget["polling"]["polling_limit"] = _lower_polling(budget["polling"]["polling_limit"], polling)
        reasons.append("Power/thermal policy ceilings tightened the budget.")

    def _normalize_minimums(self, budget: dict[str, Any]) -> None:
        budget["cpu"]["assistant_max_percent"] = _clamp_int(
            budget["cpu"]["assistant_max_percent"],
            1,
            100,
        )
        for section, field_name, minimum in (
            ("ram", "assistant_max_mb", 128),
            ("ram", "required_free_mb", 128),
            ("vram", "assistant_max_mb", 64),
            ("vram", "required_free_mb", 64),
            ("workers", "max_concurrent", 1),
            ("heavy_tasks", "max_heavy_tasks", 1),
            ("browser", "max_tabs", 1),
            ("safety", "cpu_margin", 1),
            ("safety", "ram_margin", 128),
            ("safety", "vram_margin", 64),
        ):
            budget[section][field_name] = max(minimum, int(budget[section][field_name]))
        budget["reevaluate_after_seconds"] = max(1, int(budget["reevaluate_after_seconds"]))

    @staticmethod
    def _budget_id(
        timestamp_text: str,
        tier: str,
        active_states: list[RuntimeStateId],
        budget: dict[str, Any],
    ) -> str:
        source = json.dumps(
            {
                "timestamp": timestamp_text,
                "tier": tier,
                "states": [state.value for state in active_states],
                "budget": budget,
            },
            sort_keys=True,
        )
        digest = hashlib.sha256(source.encode("utf-8")).hexdigest()[:12]
        return f"resource-budget-{digest}"

    @staticmethod
    def _resolve_defaults(
        defaults: ResourceBudgetDefaults | dict[str, Any] | None,
        defaults_path: str | Path | None,
    ) -> ResourceBudgetDefaults:
        if isinstance(defaults, ResourceBudgetDefaults):
            return defaults
        if isinstance(defaults, dict):
            return ResourceBudgetDefaults.from_dict(defaults)
        if defaults_path and Path(defaults_path).exists():
            return ResourceBudgetDefaults.from_json_file(defaults_path)
        raise ResourceBudgetValidationError("resource budget defaults are required")


def calculate_resource_budget(
    hardware_profile: HardwareProfile | dict[str, Any],
    runtime_state: RuntimeState | dict[str, Any],
    **kwargs: Any,
) -> ResourceBudget:
    """Calculate the current resource budget using default configuration."""

    return ResourceBudgeter().calculate(hardware_profile, runtime_state, **kwargs)


def _validate_budget_dict(path: str, data: dict[str, Any]) -> None:
    ResourceBudget(
        resource_budget_id=f"{path}-validation",
        timestamp="1970-01-01T00:00:00+00:00",
        hardware_tier=path,
        runtime_state=RuntimeStateId.NORMAL.value,
        cpu=CpuBudget(**data["cpu"]),
        ram=MemoryBudget(**data["ram"]),
        vram=MemoryBudget(**data["vram"]),
        workers=WorkerBudget(**data["workers"]),
        heavy_tasks=HeavyTaskBudget(**data["heavy_tasks"]),
        browser=BrowserBudget(**data["browser"]),
        vision=QualityBudget(**data["vision"]),
        voice=QualityBudget(**data["voice"]),
        models=ModelBudget(**data["models"]),
        background=BackgroundBudget(**data["background"]),
        polling=PollingBudget(**data["polling"]),
        safety=SafetyBudget(**data["safety"]),
        reasons=["validation"],
        reevaluate_after_seconds=data["reevaluate_after_seconds"],
    )


def _coerce_profile(value: HardwareProfile | dict[str, Any]) -> HardwareProfile:
    return value if isinstance(value, HardwareProfile) else HardwareProfile.from_dict(value)


def _coerce_runtime_state(value: RuntimeState | dict[str, Any]) -> RuntimeState:
    return value if isinstance(value, RuntimeState) else RuntimeState.from_dict(value)


def _coerce_foreground(
    value: ForegroundActivitySnapshot | dict[str, Any] | None,
) -> ForegroundActivitySnapshot | None:
    if value is None:
        return None
    return value if isinstance(value, ForegroundActivitySnapshot) else ForegroundActivitySnapshot.from_dict(value)


def _coerce_assistant_usage(value: AssistantUsage | dict[str, Any] | None) -> AssistantUsage:
    if value is None:
        return AssistantUsage()
    return value if isinstance(value, AssistantUsage) else AssistantUsage(**value)


def _coerce_user_usage(
    value: UserApplicationUsage | dict[str, Any] | None,
) -> UserApplicationUsage:
    if value is None:
        return UserApplicationUsage()
    return value if isinstance(value, UserApplicationUsage) else UserApplicationUsage(**value)


def _coerce_user_policy(value: UserRuntimePolicy | dict[str, Any] | None) -> UserRuntimePolicy | None:
    if value is None:
        return None
    return value if isinstance(value, UserRuntimePolicy) else UserRuntimePolicy(**value)


def _coerce_timestamp(value: datetime | str | None) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not value:
        return None
    try:
        normalized = str(value).replace("Z", "+00:00")
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _scaled_int(value: Any, multiplier: Any) -> int:
    return max(1, int(round(float(value) * float(multiplier))))


def _clamp_int(value: Any, minimum: int, maximum: int) -> int:
    return max(minimum, min(maximum, int(value)))


def _cap_nested(
    budget: dict[str, Any],
    section: str,
    key: str,
    cap: int | None,
) -> None:
    if cap is None:
        return
    budget[section][key] = min(int(budget[section][key]), int(cap))


def _lower_quality(current: str | QualityLimit, candidate: str | QualityLimit) -> str:
    current_value = current if isinstance(current, QualityLimit) else QualityLimit(str(current))
    candidate_value = candidate if isinstance(candidate, QualityLimit) else QualityLimit(str(candidate))
    return min(current_value, candidate_value, key=QUALITY_ORDER.index).value


def _lower_model_tier(current: str | ModelTierLimit, candidate: str | ModelTierLimit) -> str:
    current_value = current if isinstance(current, ModelTierLimit) else ModelTierLimit(str(current))
    candidate_value = candidate if isinstance(candidate, ModelTierLimit) else ModelTierLimit(str(candidate))
    return min(current_value, candidate_value, key=MODEL_ORDER.index).value


def _lower_polling(current: str | PollingLimit, candidate: str | PollingLimit) -> str:
    current_value = current if isinstance(current, PollingLimit) else PollingLimit(str(current))
    candidate_value = candidate if isinstance(candidate, PollingLimit) else PollingLimit(str(candidate))
    return min(current_value, candidate_value, key=POLLING_ORDER.index).value


def _manual_profile(tier: str = CapabilityTier.HIGH.value) -> dict[str, Any]:
    return {
        "profile_version": "manual",
        "generated_at": "2026-01-01T00:00:00+00:00",
        "operating_system": "Windows",
        "operating_system_version": "manual",
        "architecture": "x86_64",
        "platform_details": "manual",
        "total_ram_gb": 32.0,
        "dedicated_gpu_present": True,
        "dedicated_vram_gb": 8.0,
        "capability_tier": tier,
    }


def _manual_state(primary: str, active: list[str] | None = None) -> dict[str, Any]:
    states = active or [primary]
    return {
        "primary_state": primary,
        "active_states": states,
        "confidence": 0.9,
        "reasons": [f"manual {primary} scenario"],
        "timestamp": "2026-01-01T00:00:00+00:00",
    }


def _manual_foreground(category: str) -> dict[str, Any]:
    return {
        "timestamp": "2026-01-01T00:00:00+00:00",
        "process_name": "manual.exe",
        "pid": 1,
        "window_title": "Manual Scenario",
        "category": category,
        "confidence": 0.95,
    }


def _print_manual_test() -> None:
    budgeter = ResourceBudgeter()
    scenarios = [
        (
            "NORMAL workstation",
            _manual_profile(CapabilityTier.WORKSTATION.value),
            _manual_state(RuntimeStateId.NORMAL.value),
            None,
            {},
        ),
        (
            "Gaming mode",
            _manual_profile(CapabilityTier.HIGH.value),
            _manual_state(RuntimeStateId.GAMING.value),
            _manual_foreground(ApplicationCategory.GAME.value),
            {},
        ),
        (
            "Memory pressure",
            _manual_profile(CapabilityTier.HIGH.value),
            _manual_state(
                RuntimeStateId.MEMORY_PRESSURE.value,
                [RuntimeStateId.MEMORY_PRESSURE.value, RuntimeStateId.BUSY.value],
            ),
            None,
            {"user_application_usage": {"ram_mb": 12000, "cpu_percent": 45.0}},
        ),
        (
            "Critical mode",
            _manual_profile(CapabilityTier.BALANCED.value),
            _manual_state(RuntimeStateId.CRITICAL.value),
            None,
            {},
        ),
    ]
    for name, profile, runtime_state, foreground, kwargs in scenarios:
        budget = budgeter.calculate(
            profile,
            runtime_state,
            foreground_activity=foreground,
            timestamp="2026-01-01T00:00:00+00:00",
            **kwargs,
        )
        print(f"\n{name}")
        print(budget.to_json(indent=2))


if __name__ == "__main__":
    _print_manual_test()
