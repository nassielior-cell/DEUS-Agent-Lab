# SPDX-License-Identifier: MPL-2.0
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields, is_dataclass
from enum import Enum
from typing import Any


class RuntimeStateId(str, Enum):
    IDLE = "IDLE"
    NORMAL = "NORMAL"
    BUSY = "BUSY"
    GAMING = "GAMING"
    CREATIVE_WORK = "CREATIVE_WORK"
    DEVELOPMENT = "DEVELOPMENT"
    BATTERY_SAVER = "BATTERY_SAVER"
    MEMORY_PRESSURE = "MEMORY_PRESSURE"
    GPU_PRESSURE = "GPU_PRESSURE"
    THERMAL_PRESSURE = "THERMAL_PRESSURE"
    CRITICAL = "CRITICAL"


@dataclass
class PressureMetrics:
    cpu_percent: float | None = None
    ram_percent: float | None = None
    available_ram_mb: float | None = None
    gpu_percent: float | None = None
    vram_percent: float | None = None
    temperature_available: bool = False
    temperature: float | None = None
    assistant_workers: int | None = None


@dataclass
class SafetyMargins:
    free_ram_margin_mb: float | None = None
    free_vram_margin_mb: float | None = None
    cpu_headroom_percent: float | None = None


@dataclass
class RuntimeState:
    primary_state: RuntimeStateId
    active_states: list[RuntimeStateId]
    confidence: float
    reasons: list[str]
    pressure_metrics: PressureMetrics = field(default_factory=PressureMetrics)
    safety_margins: SafetyMargins = field(default_factory=SafetyMargins)
    next_evaluation_seconds: int = 5
    timestamp: str = ""

    def __post_init__(self) -> None:
        self.primary_state = _enum_value(RuntimeStateId, self.primary_state)
        self.active_states = [
            _enum_value(RuntimeStateId, state) for state in self.active_states
        ]
        self.confidence = max(0.0, min(1.0, float(self.confidence)))
        if isinstance(self.pressure_metrics, dict):
            self.pressure_metrics = PressureMetrics(**self.pressure_metrics)
        if isinstance(self.safety_margins, dict):
            self.safety_margins = SafetyMargins(**self.safety_margins)
        self.next_evaluation_seconds = max(1, int(self.next_evaluation_seconds))
        self.validate()

    def validate(self) -> None:
        if not self.timestamp:
            raise ValueError("timestamp is required")
        if self.primary_state not in self.active_states:
            raise ValueError("primary_state must be present in active_states")

    def to_dict(self) -> dict[str, Any]:
        return _json_safe(asdict(self))

    def to_json(self, *, indent: int | None = None) -> str:
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=True)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RuntimeState":
        known_fields = {field.name for field in fields(cls)}
        filtered = {key: value for key, value in data.items() if key in known_fields}
        return cls(**filtered)

    @classmethod
    def from_json(cls, text: str) -> "RuntimeState":
        data = json.loads(text)
        if not isinstance(data, dict):
            raise ValueError("runtime state JSON must contain an object")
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
