# SPDX-License-Identifier: MPL-2.0
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields, is_dataclass
from enum import Enum
from typing import Any


class CapabilityTier(str, Enum):
    MINIMUM = "MINIMUM"
    LOW = "LOW"
    BALANCED = "BALANCED"
    HIGH = "HIGH"
    WORKSTATION = "WORKSTATION"


class DetectionConfidence(str, Enum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    UNKNOWN = "UNKNOWN"


class PowerSource(str, Enum):
    AC = "AC"
    BATTERY = "BATTERY"
    UNKNOWN = "UNKNOWN"
    NOT_APPLICABLE = "NOT_APPLICABLE"


@dataclass
class GpuDevice:
    name: str = "unknown"
    type: str = "unknown"
    vendor: str = "unknown"
    dedicated: bool | None = None
    integrated: bool | None = None
    vram_bytes: int | None = None
    vram_gb: float | None = None
    detection_source: str = "unknown"
    detection_confidence: DetectionConfidence = DetectionConfidence.UNKNOWN


@dataclass
class SafeDefaultLimits:
    max_assistant_cpu_percent: int
    max_assistant_ram_mb: int
    required_free_ram_mb: int
    max_assistant_ram_fraction: float
    max_assistant_vram_mb: int
    required_free_vram_mb: int
    max_concurrent_workers: int
    max_heavy_tasks: int
    max_background_tasks: int
    max_assistant_browser_tabs: int
    default_model_tier: str
    default_vision_mode: str
    default_voice_quality: str
    allow_large_local_model_by_default: bool
    allow_continuous_full_screen_vision: bool
    recommended_telemetry_interval_seconds: int
    safety_notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return _json_safe(asdict(self))


@dataclass
class HardwareProfile:
    profile_version: str
    generated_at: str
    operating_system: str
    operating_system_version: str
    architecture: str
    platform_details: str
    hostname: str | None = None
    cpu_model: str | None = None
    physical_cores: int | None = None
    logical_cores: int | None = None
    processor_architecture: str | None = None
    cpu_frequency_mhz: float | None = None
    cpu_detection_source: str = "unknown"
    cpu_detection_confidence: DetectionConfidence = DetectionConfidence.UNKNOWN
    total_ram_bytes: int | None = None
    total_ram_gb: float | None = None
    available_ram_bytes: int | None = None
    available_ram_gb: float | None = None
    memory_detection_source: str = "unknown"
    memory_detection_confidence: DetectionConfidence = DetectionConfidence.UNKNOWN
    gpu_devices: list[GpuDevice] = field(default_factory=list)
    gpu_model: str | None = None
    dedicated_gpu_present: bool = False
    integrated_gpu_present: bool = False
    dedicated_vram_bytes: int | None = None
    dedicated_vram_gb: float | None = None
    gpu_detection_source: str = "unknown"
    gpu_detection_confidence: DetectionConfidence = DetectionConfidence.UNKNOWN
    system_drive: str | None = None
    system_drive_total_bytes: int | None = None
    system_drive_free_bytes: int | None = None
    system_drive_free_gb: float | None = None
    system_drive_free_percent: float | None = None
    battery_present: bool | None = None
    power_source: PowerSource = PowerSource.UNKNOWN
    battery_percent: float | None = None
    battery_detection_source: str = "unknown"
    supported_sensors: list[str] = field(default_factory=list)
    thermal_sensor_available: bool = False
    gpu_metrics_available: bool = False
    vram_metrics_available: bool = False
    battery_metrics_available: bool = False
    capability_tier: CapabilityTier = CapabilityTier.MINIMUM
    capability_score_components: dict[str, Any] = field(default_factory=dict)
    tier_reasons: list[str] = field(default_factory=list)
    limiting_factors: list[str] = field(default_factory=list)
    strengths: list[str] = field(default_factory=list)
    detection_warnings: list[str] = field(default_factory=list)
    safe_default_limits: SafeDefaultLimits | None = None

    def __post_init__(self) -> None:
        self.cpu_detection_confidence = _enum_value(
            DetectionConfidence, self.cpu_detection_confidence
        )
        self.memory_detection_confidence = _enum_value(
            DetectionConfidence, self.memory_detection_confidence
        )
        self.gpu_detection_confidence = _enum_value(
            DetectionConfidence, self.gpu_detection_confidence
        )
        self.power_source = _enum_value(PowerSource, self.power_source)
        self.capability_tier = _enum_value(CapabilityTier, self.capability_tier)
        self.gpu_devices = [
            device if isinstance(device, GpuDevice) else GpuDevice(**device)
            for device in self.gpu_devices
        ]
        if isinstance(self.safe_default_limits, dict):
            self.safe_default_limits = SafeDefaultLimits(**self.safe_default_limits)
        self.validate()

    def validate(self) -> None:
        if not self.profile_version:
            raise ValueError("profile_version is required")
        if not self.generated_at:
            raise ValueError("generated_at is required")
        if self.physical_cores is not None and self.physical_cores < 0:
            raise ValueError("physical_cores cannot be negative")
        if self.logical_cores is not None and self.logical_cores < 0:
            raise ValueError("logical_cores cannot be negative")
        if self.total_ram_bytes is not None and self.total_ram_bytes < 0:
            raise ValueError("total_ram_bytes cannot be negative")
        if self.available_ram_bytes is not None and self.available_ram_bytes < 0:
            raise ValueError("available_ram_bytes cannot be negative")

    def to_dict(self) -> dict[str, Any]:
        return _json_safe(asdict(self))

    def to_json(self, *, indent: int | None = None) -> str:
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=True)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "HardwareProfile":
        known_fields = {field.name for field in fields(cls)}
        filtered = {key: value for key, value in data.items() if key in known_fields}
        return cls(**filtered)

    @classmethod
    def from_json(cls, text: str) -> "HardwareProfile":
        data = json.loads(text)
        if not isinstance(data, dict):
            raise ValueError("hardware profile JSON must contain an object")
        return cls.from_dict(data)


def _enum_value(enum_type: type[Enum], value: Any) -> Any:
    if isinstance(value, enum_type):
        return value
    try:
        return enum_type(str(value))
    except ValueError as exc:
        raise ValueError(f"invalid {enum_type.__name__}: {value}") from exc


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
