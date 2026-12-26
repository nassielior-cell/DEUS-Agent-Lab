# SPDX-License-Identifier: MPL-2.0
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class MemoryPressureLevel(str, Enum):
    NORMAL = "NORMAL"
    ELEVATED = "ELEVATED"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class MemoryProtectionAction(str, Enum):
    STOP_OPTIONAL_MAINTENANCE = "STOP_OPTIONAL_MAINTENANCE"
    REDUCE_CACHE = "REDUCE_CACHE"
    REDUCE_CONTEXT_SIZE = "REDUCE_CONTEXT_SIZE"
    UNLOAD_IDLE_MODELS = "UNLOAD_IDLE_MODELS"
    REDUCE_VISION_QUALITY = "REDUCE_VISION_QUALITY"
    REDUCE_BROWSER_CONCURRENCY = "REDUCE_BROWSER_CONCURRENCY"
    PAUSE_BACKGROUND_TASKS = "PAUSE_BACKGROUND_TASKS"
    REJECT_HEAVY_WORKLOADS = "REJECT_HEAVY_WORKLOADS"
    SAVE_CHECKPOINTS = "SAVE_CHECKPOINTS"
    ENTER_CRITICAL_RUNTIME_MODE = "ENTER_CRITICAL_RUNTIME_MODE"


@dataclass(frozen=True)
class MemoryPressureMetrics:
    total_ram_mb: float | None = None
    available_ram_mb: float | None = None
    ram_used_percent: float | None = None
    commit_used_percent: float | None = None
    page_file_used_percent: float | None = None
    assistant_memory_mb: float | None = None
    loaded_model_ram_mb: float = 0.0
    total_vram_mb: float | None = None
    available_vram_mb: float | None = None
    vram_used_percent: float | None = None
    loaded_model_vram_mb: float = 0.0
    working_set_trend_mb: float | None = None
    available_ram_trend_mb: float | None = None
    available_vram_trend_mb: float | None = None
    runtime_state: str = "UNKNOWN"
    gpu_metrics_available: bool = False


@dataclass(frozen=True)
class MemoryPressureDecision:
    level: MemoryPressureLevel
    reasons: tuple[str, ...]
    metrics: MemoryPressureMetrics
    recommended_actions: tuple[MemoryProtectionAction, ...]
    model_evictions: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    recovered: bool = False
    schema_version: str = "1.0"

    def to_dict(self) -> dict[str, Any]:
        return _json_safe(asdict(self))

    def to_json(self, *, indent: int | None = None) -> str:
        return json.dumps(self.to_dict(), indent=indent, sort_keys=True)


def _json_safe(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value
