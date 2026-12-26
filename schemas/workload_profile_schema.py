# SPDX-License-Identifier: MPL-2.0
from __future__ import annotations

import json
from copy import deepcopy
from dataclasses import asdict, dataclass, field, fields, is_dataclass, replace
from enum import Enum
from pathlib import Path
from typing import Any


SCHEMA_VERSION = "1.0"
DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "default_workload_profiles.json"


class WorkloadProfileValidationError(ValueError):
    """Raised when workload profile schema input is invalid."""


class WorkloadType(str, Enum):
    AGENT = "AGENT"
    CAPABILITY = "CAPABILITY"
    TASK = "TASK"
    SERVICE = "SERVICE"
    MODEL_INFERENCE = "MODEL_INFERENCE"
    MAINTENANCE = "MAINTENANCE"
    UNKNOWN = "UNKNOWN"


class ResourceEstimateLevel(str, Enum):
    NONE = "NONE"
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    VERY_HIGH = "VERY_HIGH"


class ExpectedDuration(str, Enum):
    INSTANT = "INSTANT"
    SHORT = "SHORT"
    MEDIUM = "MEDIUM"
    LONG = "LONG"
    INDEFINITE = "INDEFINITE"
    UNKNOWN = "UNKNOWN"


class LatencySensitivity(str, Enum):
    REALTIME = "REALTIME"
    INTERACTIVE = "INTERACTIVE"
    NORMAL = "NORMAL"
    BACKGROUND = "BACKGROUND"
    INSENSITIVE = "INSENSITIVE"


class PriorityClass(str, Enum):
    CRITICAL_SYSTEM = "CRITICAL_SYSTEM"
    SECURITY = "SECURITY"
    USER_INTERACTIVE = "USER_INTERACTIVE"
    FOREGROUND_TASK = "FOREGROUND_TASK"
    BACKGROUND_TASK = "BACKGROUND_TASK"
    MAINTENANCE = "MAINTENANCE"
    OPTIONAL = "OPTIONAL"


class ModelSize(str, Enum):
    NONE = "NONE"
    SMALL = "SMALL"
    MEDIUM = "MEDIUM"
    LARGE = "LARGE"
    VERY_LARGE = "VERY_LARGE"
    UNKNOWN = "UNKNOWN"


class ConcurrencyClass(str, Enum):
    EXCLUSIVE = "EXCLUSIVE"
    HEAVY = "HEAVY"
    STANDARD = "STANDARD"
    LIGHTWEIGHT = "LIGHTWEIGHT"
    BACKGROUND = "BACKGROUND"
    SERVICE = "SERVICE"


@dataclass(frozen=True)
class WorkloadProfile:
    """Static expected cost and runtime characteristics for a workload."""

    workload_id: str
    workload_type: WorkloadType
    target_agent: str
    estimated_cpu: ResourceEstimateLevel
    estimated_ram_mb: int
    estimated_gpu: ResourceEstimateLevel
    estimated_vram_mb: int
    disk_io: ResourceEstimateLevel
    network_io: ResourceEstimateLevel
    expected_duration: ExpectedDuration
    latency_sensitivity: LatencySensitivity
    priority_class: PriorityClass
    pausable: bool
    checkpointable: bool
    degradable: bool
    cancelable: bool
    requires_model: bool
    model_size: ModelSize
    uses_voice: bool
    uses_tts: bool
    uses_vision: bool
    uses_browser: bool
    concurrency_class: ConcurrencyClass
    historical_confidence: float
    description: str = ""
    schema_version: str = SCHEMA_VERSION
    tags: list[str] = field(default_factory=list)
    notes: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "workload_id", _required_string("workload_id", self.workload_id))
        object.__setattr__(self, "target_agent", _required_string("target_agent", self.target_agent))
        object.__setattr__(self, "workload_type", _enum_value(WorkloadType, self.workload_type))
        object.__setattr__(self, "estimated_cpu", _enum_value(ResourceEstimateLevel, self.estimated_cpu))
        object.__setattr__(self, "estimated_gpu", _enum_value(ResourceEstimateLevel, self.estimated_gpu))
        object.__setattr__(self, "disk_io", _enum_value(ResourceEstimateLevel, self.disk_io))
        object.__setattr__(self, "network_io", _enum_value(ResourceEstimateLevel, self.network_io))
        object.__setattr__(self, "expected_duration", _enum_value(ExpectedDuration, self.expected_duration))
        object.__setattr__(self, "latency_sensitivity", _enum_value(LatencySensitivity, self.latency_sensitivity))
        object.__setattr__(self, "priority_class", _enum_value(PriorityClass, self.priority_class))
        object.__setattr__(self, "model_size", _enum_value(ModelSize, self.model_size))
        object.__setattr__(self, "concurrency_class", _enum_value(ConcurrencyClass, self.concurrency_class))
        object.__setattr__(self, "estimated_ram_mb", _non_negative_int("estimated_ram_mb", self.estimated_ram_mb))
        object.__setattr__(self, "estimated_vram_mb", _non_negative_int("estimated_vram_mb", self.estimated_vram_mb))
        object.__setattr__(
            self,
            "historical_confidence",
            _bounded_float("historical_confidence", self.historical_confidence, 0.0, 1.0),
        )
        for bool_field in (
            "pausable",
            "checkpointable",
            "degradable",
            "cancelable",
            "requires_model",
            "uses_voice",
            "uses_tts",
            "uses_vision",
            "uses_browser",
        ):
            value = getattr(self, bool_field)
            if not isinstance(value, bool):
                raise WorkloadProfileValidationError(f"{bool_field} must be a boolean")
        if not isinstance(self.tags, list) or any(not isinstance(tag, str) for tag in self.tags):
            raise WorkloadProfileValidationError("tags must be a list of strings")
        if not self.schema_version:
            raise WorkloadProfileValidationError("schema_version is required")
        self.validate()

    def validate(self) -> None:
        """Validate cross-field workload profile constraints."""

        if self.estimated_cpu == ResourceEstimateLevel.NONE and self.estimated_ram_mb == 0:
            raise WorkloadProfileValidationError(
                "profiles may not claim both zero CPU and zero RAM cost"
            )
        if self.estimated_gpu == ResourceEstimateLevel.NONE and self.estimated_vram_mb > 0:
            raise WorkloadProfileValidationError(
                "estimated_vram_mb must be 0 when estimated_gpu is NONE"
            )
        if self.model_size not in (ModelSize.NONE, ModelSize.UNKNOWN) and not self.requires_model:
            raise WorkloadProfileValidationError(
                "requires_model must be true when model_size is not NONE"
            )

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-safe dictionary with string enum values."""

        return _json_safe(asdict(self))

    def to_json(self, *, indent: int | None = None) -> str:
        """Return this profile serialized as JSON."""

        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=True)

    def with_overrides(self, **overrides: Any) -> "WorkloadProfile":
        """Return a validated copy with overrides, leaving this profile unchanged."""

        allowed_fields = {field_def.name for field_def in fields(self)}
        unknown_fields = set(overrides) - allowed_fields
        if unknown_fields:
            raise WorkloadProfileValidationError(
                f"unknown override field(s): {', '.join(sorted(unknown_fields))}"
            )
        return replace(self, **deepcopy(overrides))

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "WorkloadProfile":
        """Build a workload profile from a dictionary without mutating the source."""

        if not isinstance(data, dict):
            raise WorkloadProfileValidationError("workload profile must be a JSON object")
        copied = deepcopy(data)
        known_fields = {field_def.name for field_def in fields(cls)}
        unknown_fields = set(copied) - known_fields
        if unknown_fields:
            raise WorkloadProfileValidationError(
                f"unknown workload profile field(s): {', '.join(sorted(unknown_fields))}"
            )
        missing_fields = {
            name
            for name in (
                "workload_id",
                "workload_type",
                "target_agent",
                "estimated_cpu",
                "estimated_ram_mb",
                "estimated_gpu",
                "estimated_vram_mb",
                "disk_io",
                "network_io",
                "expected_duration",
                "latency_sensitivity",
                "priority_class",
                "pausable",
                "checkpointable",
                "degradable",
                "cancelable",
                "requires_model",
                "model_size",
                "uses_voice",
                "uses_tts",
                "uses_vision",
                "uses_browser",
                "concurrency_class",
                "historical_confidence",
            )
            if name not in copied
        }
        if missing_fields:
            raise WorkloadProfileValidationError(
                f"missing required workload profile field(s): {', '.join(sorted(missing_fields))}"
            )
        return cls(**copied)

    @classmethod
    def from_json(cls, text: str) -> "WorkloadProfile":
        """Build a workload profile from JSON text."""

        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise WorkloadProfileValidationError(f"invalid workload profile JSON: {exc}") from exc
        return cls.from_dict(data)

    @classmethod
    def conservative_unknown(
        cls,
        workload_id: str = "unknown",
        *,
        target_agent: str = "unknown",
        priority_class: PriorityClass | str = PriorityClass.BACKGROUND_TASK,
    ) -> "WorkloadProfile":
        """Return a fresh conservative fallback profile for unknown workloads."""

        return cls(
            workload_id=workload_id,
            workload_type=WorkloadType.UNKNOWN,
            target_agent=target_agent,
            estimated_cpu=ResourceEstimateLevel.HIGH,
            estimated_ram_mb=1024,
            estimated_gpu=ResourceEstimateLevel.MEDIUM,
            estimated_vram_mb=512,
            disk_io=ResourceEstimateLevel.MEDIUM,
            network_io=ResourceEstimateLevel.MEDIUM,
            expected_duration=ExpectedDuration.UNKNOWN,
            latency_sensitivity=LatencySensitivity.NORMAL,
            priority_class=priority_class,
            pausable=False,
            checkpointable=False,
            degradable=False,
            cancelable=True,
            requires_model=False,
            model_size=ModelSize.UNKNOWN,
            uses_voice=False,
            uses_tts=False,
            uses_vision=False,
            uses_browser=False,
            concurrency_class=ConcurrencyClass.HEAVY,
            historical_confidence=0.0,
            description="Conservative fallback for workloads without a confirmed profile.",
            tags=["unknown", "fallback"],
            notes="Static estimate only; not derived from live telemetry.",
        )


def build_conservative_unknown_profile(
    workload_id: str = "unknown",
    *,
    target_agent: str = "unknown",
    priority_class: PriorityClass | str = PriorityClass.BACKGROUND_TASK,
) -> WorkloadProfile:
    """Build a fresh conservative unknown workload profile."""

    return WorkloadProfile.conservative_unknown(
        workload_id=workload_id,
        target_agent=target_agent,
        priority_class=priority_class,
    )


def load_default_workload_profiles(
    path: str | Path | None = None,
) -> dict[str, WorkloadProfile]:
    """Load default workload profiles from JSON and return them by workload_id."""

    config_path = Path(path) if path is not None else DEFAULT_CONFIG_PATH
    try:
        raw_text = config_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise WorkloadProfileValidationError(
            f"unable to read workload profile config {config_path}: {exc}"
        ) from exc
    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise WorkloadProfileValidationError(
            f"invalid workload profile config JSON in {config_path}: {exc}"
        ) from exc
    if not isinstance(data, dict):
        raise WorkloadProfileValidationError("workload profile config must contain a JSON object")
    if not data.get("schema_version"):
        raise WorkloadProfileValidationError("workload profile config requires schema_version")
    profiles_data = data.get("profiles")
    if not isinstance(profiles_data, list):
        raise WorkloadProfileValidationError("workload profile config requires a profiles list")

    profiles: dict[str, WorkloadProfile] = {}
    for index, profile_data in enumerate(profiles_data):
        try:
            profile = WorkloadProfile.from_dict(profile_data)
        except WorkloadProfileValidationError as exc:
            raise WorkloadProfileValidationError(
                f"invalid workload profile at index {index}: {exc}"
            ) from exc
        if profile.workload_id in profiles:
            raise WorkloadProfileValidationError(
                f"duplicate workload_id in default profiles: {profile.workload_id}"
            )
        profiles[profile.workload_id] = profile
    if not profiles:
        raise WorkloadProfileValidationError("workload profile config must include at least one profile")
    return profiles


def get_workload_profile(
    workload_id: str,
    profiles: dict[str, WorkloadProfile] | None = None,
) -> WorkloadProfile:
    """Return a profile by ID, or a fresh conservative unknown profile if missing."""

    loaded_profiles = profiles if profiles is not None else load_default_workload_profiles()
    profile = loaded_profiles.get(workload_id)
    if profile is None:
        return build_conservative_unknown_profile(workload_id=workload_id)
    return WorkloadProfile.from_dict(profile.to_dict())


def _enum_value(enum_type: type[Enum], value: Any) -> Any:
    if isinstance(value, enum_type):
        return value
    try:
        return enum_type(str(value))
    except ValueError as exc:
        allowed = ", ".join(item.value for item in enum_type)
        raise WorkloadProfileValidationError(
            f"invalid {enum_type.__name__}: {value!r}; expected one of: {allowed}"
        ) from exc


def _required_string(name: str, value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise WorkloadProfileValidationError(f"{name} must be a non-empty string")
    return value.strip()


def _non_negative_int(name: str, value: Any) -> int:
    if isinstance(value, bool):
        raise WorkloadProfileValidationError(f"{name} must be a non-negative integer")
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise WorkloadProfileValidationError(f"{name} must be a non-negative integer") from exc
    if parsed < 0:
        raise WorkloadProfileValidationError(f"{name} cannot be negative")
    return parsed


def _bounded_float(name: str, value: Any, minimum: float, maximum: float) -> float:
    if isinstance(value, bool):
        raise WorkloadProfileValidationError(f"{name} must be a number")
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise WorkloadProfileValidationError(f"{name} must be a number") from exc
    if not minimum <= parsed <= maximum:
        raise WorkloadProfileValidationError(
            f"{name} must be between {minimum} and {maximum}, inclusive"
        )
    return parsed


def _json_safe(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value):
        return _json_safe(asdict(value))
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    return value
