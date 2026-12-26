# SPDX-License-Identifier: MPL-2.0
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields, is_dataclass
from enum import Enum
from typing import Any


SCHEMA_VERSION = "1.0"


class ResourceBudgetValidationError(ValueError):
    """Raised when resource budget schema input is invalid."""


class RequestAllocationKind(str, Enum):
    MAIN_WEIGHTS = "MAIN_WEIGHTS"
    CONTEXT = "CONTEXT"
    KV_CACHE = "KV_CACHE"
    RUNTIME_BUFFERS = "RUNTIME_BUFFERS"
    VISION = "VISION"
    STT = "STT"
    TTS = "TTS"
    BODY = "BODY"


@dataclass(frozen=True, slots=True)
class RequestAllocationV1:
    """Declared bounded footprint data, never observed capacity or admission."""
    kind: RequestAllocationKind
    ram_bytes: int
    vram_bytes: int
    source_reference: str

    def __post_init__(self):
        if type(self.kind) is not RequestAllocationKind:
            raise ResourceBudgetValidationError("typed_request_allocation_kind_required")
        if any(type(v) is not int or not 0 <= v <= 2**40 for v in (self.ram_bytes, self.vram_bytes)):
            raise ResourceBudgetValidationError("request_allocation_byte_bound")
        if (type(self.source_reference) is not str or not 1 <= len(self.source_reference) <= 256
                or not self.source_reference.isascii() or any(c.isspace() or ord(c) < 32 for c in self.source_reference)):
            raise ResourceBudgetValidationError("request_allocation_source_reference_invalid")


@dataclass(frozen=True, slots=True)
class RequestResourceDemandV1:
    """One serial main-model default; logical roles share its weights.

    All context/cache/buffer/vision/audio/body allocations are counted together.
    A declaration cannot instantiate a model or override original ResourceControl.
    """
    allocations: tuple[RequestAllocationV1, ...]
    main_model_copies: int = 0
    logical_role_count: int = 1

    def __post_init__(self):
        if (type(self.allocations) is not tuple or not 1 <= len(self.allocations) <= len(RequestAllocationKind)
                or any(type(v) is not RequestAllocationV1 for v in self.allocations)):
            raise ResourceBudgetValidationError("bounded_typed_request_allocations_required")
        for v in self.allocations:
            RequestAllocationV1(v.kind, v.ram_bytes, v.vram_bytes, v.source_reference)
        if len({v.kind for v in self.allocations}) != len(self.allocations):
            raise ResourceBudgetValidationError("duplicate_request_allocation_kind")
        if (type(self.main_model_copies) is not int or not 0 <= self.main_model_copies <= 1
                or type(self.logical_role_count) is not int or not 1 <= self.logical_role_count <= 32):
            raise ResourceBudgetValidationError("single_serial_main_model_default_required")
        weights = sum(v.ram_bytes+v.vram_bytes for v in self.allocations if v.kind is RequestAllocationKind.MAIN_WEIGHTS)
        if bool(weights) != bool(self.main_model_copies):
            raise ResourceBudgetValidationError("declared_main_weights_copy_count_mismatch")

    @classmethod
    def from_mapping(cls, value):
        """Exact bounded queue/transport data, never callback or authority data."""
        if (type(value) is not dict or len(value) != 3 or any(type(key) is not str or len(key) > 64 for key in value)
                or set(value) != {"allocations", "main_model_copies", "logical_role_count"}
                or type(value["allocations"]) is not list or not 1 <= len(value["allocations"]) <= 8):
            raise ResourceBudgetValidationError("request_resource_demand_shape_invalid")
        allocations = []
        for row in value["allocations"]:
            if (type(row) is not dict or len(row) != 4 or any(type(key) is not str or len(key) > 64 for key in row)
                    or set(row) != {"kind", "ram_bytes", "vram_bytes", "source_reference"}
                    or type(row["kind"]) is not str or not 1 <= len(row["kind"]) <= 32):
                raise ResourceBudgetValidationError("request_resource_allocation_shape_invalid")
            allocations.append(RequestAllocationV1(RequestAllocationKind(row["kind"]), row["ram_bytes"],
                row["vram_bytes"], row["source_reference"]))
        return cls(tuple(allocations), value["main_model_copies"], value["logical_role_count"])


class QualityLimit(str, Enum):
    OFF = "OFF"
    MINIMAL = "MINIMAL"
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class ModelTierLimit(str, Enum):
    NONE = "NONE"
    SMALL = "SMALL"
    MEDIUM = "MEDIUM"
    LARGE = "LARGE"
    VERY_LARGE = "VERY_LARGE"


class PollingLimit(str, Enum):
    OFF = "OFF"
    MINIMAL = "MINIMAL"
    NORMAL = "NORMAL"
    FREQUENT = "FREQUENT"


@dataclass(frozen=True)
class AssistantUsage:
    """Current assistant resource usage observed by upstream telemetry."""

    cpu_percent: float = 0.0
    ram_mb: int = 0
    vram_mb: int = 0
    worker_count: int = 0
    heavy_task_count: int = 0
    browser_tabs: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "cpu_percent", _bounded_float("cpu_percent", self.cpu_percent, 0.0, 100.0))
        for name in ("ram_mb", "vram_mb", "worker_count", "heavy_task_count", "browser_tabs"):
            object.__setattr__(self, name, _non_negative_int(name, getattr(self, name)))


@dataclass(frozen=True)
class UserApplicationUsage:
    """Current non-assistant workload pressure supplied by upstream detection."""

    cpu_percent: float = 0.0
    ram_mb: int = 0
    vram_mb: int = 0
    gpu_percent: float = 0.0
    active_application_count: int = 0
    browser_tab_count: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "cpu_percent", _bounded_float("cpu_percent", self.cpu_percent, 0.0, 100.0))
        object.__setattr__(self, "gpu_percent", _bounded_float("gpu_percent", self.gpu_percent, 0.0, 100.0))
        for name in ("ram_mb", "vram_mb", "active_application_count", "browser_tab_count"):
            object.__setattr__(self, name, _non_negative_int(name, getattr(self, name)))


@dataclass(frozen=True)
class UserRuntimePolicy:
    """Optional user policy ceilings. These are limits, not execution choices."""

    max_cpu_percent: int | None = None
    max_ram_mb: int | None = None
    max_vram_mb: int | None = None
    max_workers: int | None = None
    max_heavy_tasks: int | None = None
    max_browser_tabs: int | None = None
    maximum_model_tier: ModelTierLimit | str | None = None
    allow_background_tasks: bool | None = None
    vision_quality_limit: QualityLimit | str | None = None
    voice_quality_limit: QualityLimit | str | None = None

    def __post_init__(self) -> None:
        for name in (
            "max_cpu_percent",
            "max_ram_mb",
            "max_vram_mb",
            "max_workers",
            "max_heavy_tasks",
            "max_browser_tabs",
        ):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, _positive_int(name, value))
        if self.maximum_model_tier is not None:
            object.__setattr__(
                self,
                "maximum_model_tier",
                _enum_value(ModelTierLimit, self.maximum_model_tier),
            )
        if self.vision_quality_limit is not None:
            object.__setattr__(
                self,
                "vision_quality_limit",
                _enum_value(QualityLimit, self.vision_quality_limit),
            )
        if self.voice_quality_limit is not None:
            object.__setattr__(
                self,
                "voice_quality_limit",
                _enum_value(QualityLimit, self.voice_quality_limit),
            )
        if self.allow_background_tasks is not None and not isinstance(self.allow_background_tasks, bool):
            raise ResourceBudgetValidationError("allow_background_tasks must be a boolean")


@dataclass(frozen=True)
class CpuBudget:
    assistant_max_percent: int

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "assistant_max_percent",
            _bounded_int("assistant_max_percent", self.assistant_max_percent, 1, 100),
        )


@dataclass(frozen=True)
class MemoryBudget:
    assistant_max_mb: int
    required_free_mb: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "assistant_max_mb", _positive_int("assistant_max_mb", self.assistant_max_mb))
        object.__setattr__(self, "required_free_mb", _positive_int("required_free_mb", self.required_free_mb))


@dataclass(frozen=True)
class WorkerBudget:
    max_concurrent: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "max_concurrent", _positive_int("max_concurrent", self.max_concurrent))


@dataclass(frozen=True)
class HeavyTaskBudget:
    max_heavy_tasks: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "max_heavy_tasks", _positive_int("max_heavy_tasks", self.max_heavy_tasks))


@dataclass(frozen=True)
class BrowserBudget:
    max_tabs: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "max_tabs", _positive_int("max_tabs", self.max_tabs))


@dataclass(frozen=True)
class QualityBudget:
    quality_limit: QualityLimit

    def __post_init__(self) -> None:
        object.__setattr__(self, "quality_limit", _enum_value(QualityLimit, self.quality_limit))


@dataclass(frozen=True)
class ModelBudget:
    maximum_model_tier: ModelTierLimit

    def __post_init__(self) -> None:
        object.__setattr__(self, "maximum_model_tier", _enum_value(ModelTierLimit, self.maximum_model_tier))


@dataclass(frozen=True)
class BackgroundBudget:
    allow_background_tasks: bool

    def __post_init__(self) -> None:
        if not isinstance(self.allow_background_tasks, bool):
            raise ResourceBudgetValidationError("allow_background_tasks must be a boolean")


@dataclass(frozen=True)
class PollingBudget:
    polling_limit: PollingLimit

    def __post_init__(self) -> None:
        object.__setattr__(self, "polling_limit", _enum_value(PollingLimit, self.polling_limit))


@dataclass(frozen=True)
class SafetyBudget:
    cpu_margin: int
    ram_margin: int
    vram_margin: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "cpu_margin", _positive_int("cpu_margin", self.cpu_margin))
        object.__setattr__(self, "ram_margin", _positive_int("ram_margin", self.ram_margin))
        object.__setattr__(self, "vram_margin", _positive_int("vram_margin", self.vram_margin))


@dataclass(frozen=True)
class ResourceBudget:
    resource_budget_id: str
    timestamp: str
    hardware_tier: str
    runtime_state: str
    cpu: CpuBudget
    ram: MemoryBudget
    vram: MemoryBudget
    workers: WorkerBudget
    heavy_tasks: HeavyTaskBudget
    browser: BrowserBudget
    vision: QualityBudget
    voice: QualityBudget
    models: ModelBudget
    background: BackgroundBudget
    polling: PollingBudget
    safety: SafetyBudget
    reasons: list[str]
    reevaluate_after_seconds: int
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not self.resource_budget_id:
            raise ResourceBudgetValidationError("resource_budget_id is required")
        if not self.timestamp:
            raise ResourceBudgetValidationError("timestamp is required")
        if not self.hardware_tier:
            raise ResourceBudgetValidationError("hardware_tier is required")
        if not self.runtime_state:
            raise ResourceBudgetValidationError("runtime_state is required")
        for name, value_type in (
            ("cpu", CpuBudget),
            ("ram", MemoryBudget),
            ("vram", MemoryBudget),
            ("workers", WorkerBudget),
            ("heavy_tasks", HeavyTaskBudget),
            ("browser", BrowserBudget),
            ("vision", QualityBudget),
            ("voice", QualityBudget),
            ("models", ModelBudget),
            ("background", BackgroundBudget),
            ("polling", PollingBudget),
            ("safety", SafetyBudget),
        ):
            value = getattr(self, name)
            if isinstance(value, dict):
                object.__setattr__(self, name, value_type(**value))
            elif not isinstance(value, value_type):
                raise ResourceBudgetValidationError(f"{name} must be {value_type.__name__}")
        if not isinstance(self.reasons, list) or any(not isinstance(reason, str) for reason in self.reasons):
            raise ResourceBudgetValidationError("reasons must be a list of strings")
        object.__setattr__(
            self,
            "reevaluate_after_seconds",
            _positive_int("reevaluate_after_seconds", self.reevaluate_after_seconds),
        )
        if not self.schema_version:
            raise ResourceBudgetValidationError("schema_version is required")

    def to_dict(self) -> dict[str, Any]:
        return _json_safe(asdict(self))

    def to_json(self, *, indent: int | None = None) -> str:
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=True)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ResourceBudget":
        if not isinstance(data, dict):
            raise ResourceBudgetValidationError("resource budget must be a JSON object")
        known_fields = {field_def.name for field_def in fields(cls)}
        unknown_fields = set(data) - known_fields
        if unknown_fields:
            raise ResourceBudgetValidationError(
                f"unknown resource budget field(s): {', '.join(sorted(unknown_fields))}"
            )
        return cls(**dict(data))


def _enum_value(enum_type: type[Enum], value: Any) -> Any:
    if isinstance(value, enum_type):
        return value
    try:
        return enum_type(str(value))
    except ValueError as exc:
        allowed = ", ".join(item.value for item in enum_type)
        raise ResourceBudgetValidationError(
            f"invalid {enum_type.__name__}: {value!r}; expected one of: {allowed}"
        ) from exc


def _non_negative_int(name: str, value: Any) -> int:
    if isinstance(value, bool):
        raise ResourceBudgetValidationError(f"{name} must be a non-negative integer")
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ResourceBudgetValidationError(f"{name} must be a non-negative integer") from exc
    if parsed < 0:
        raise ResourceBudgetValidationError(f"{name} cannot be negative")
    return parsed


def _positive_int(name: str, value: Any) -> int:
    parsed = _non_negative_int(name, value)
    if parsed <= 0:
        raise ResourceBudgetValidationError(f"{name} must be greater than zero")
    return parsed


def _bounded_int(name: str, value: Any, minimum: int, maximum: int) -> int:
    parsed = _positive_int(name, value)
    if not minimum <= parsed <= maximum:
        raise ResourceBudgetValidationError(f"{name} must be between {minimum} and {maximum}")
    return parsed


def _bounded_float(name: str, value: Any, minimum: float, maximum: float) -> float:
    if isinstance(value, bool):
        raise ResourceBudgetValidationError(f"{name} must be a number")
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise ResourceBudgetValidationError(f"{name} must be a number") from exc
    if not minimum <= parsed <= maximum:
        raise ResourceBudgetValidationError(f"{name} must be between {minimum} and {maximum}")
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
