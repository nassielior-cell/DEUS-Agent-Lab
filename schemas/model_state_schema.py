# SPDX-License-Identifier: MPL-2.0
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any


class ModelState(str, Enum):
    UNLOADED = "UNLOADED"
    LOADING = "LOADING"
    READY = "READY"
    ACTIVE = "ACTIVE"
    IDLE = "IDLE"
    UNLOADING = "UNLOADING"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"


class LifecycleAction(str, Enum):
    LOAD = "LOAD"
    REUSE = "REUSE"
    WAIT = "WAIT"
    UNLOAD = "UNLOAD"
    NONE = "NONE"
    BACKEND_UNAVAILABLE = "BACKEND_UNAVAILABLE"


@dataclass
class ModelRecord:
    model_id: str
    model_name: str
    provider: str
    purpose: str
    model_family: str = "unknown"
    quantization: str = "unknown"
    estimated_ram_mb: int = 0
    estimated_vram_mb: int = 0
    preferred_device: str = "cpu"
    supports_cpu: bool = True
    supports_gpu: bool = False
    quality_modes: list[str] = field(default_factory=lambda: ["balanced"])
    warm_timeout_seconds: int = 300
    unload_supported: bool = True
    current_state: ModelState = ModelState.UNLOADED
    active_reference_count: int = 0
    last_loaded: str | None = None
    last_used: str | None = None
    backend_available: bool = True

    def __post_init__(self) -> None:
        self.model_id = self.model_id.strip()
        if not self.model_id:
            raise ValueError("model_id is required")
        if not self.model_name.strip() or not self.provider.strip() or not self.purpose.strip():
            raise ValueError("model_name, provider, and purpose are required")
        self.current_state = _model_state(self.current_state)
        self.estimated_ram_mb = max(0, int(self.estimated_ram_mb))
        self.estimated_vram_mb = max(0, int(self.estimated_vram_mb))
        self.warm_timeout_seconds = max(0, int(self.warm_timeout_seconds))
        self.active_reference_count = max(0, int(self.active_reference_count))
        self.quality_modes = list(dict.fromkeys(str(mode) for mode in self.quality_modes))
        _validate_timestamp(self.last_loaded, "last_loaded")
        _validate_timestamp(self.last_used, "last_used")

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["current_state"] = self.current_state.value
        return result

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ModelRecord":
        return cls(**data)


@dataclass(frozen=True)
class LifecycleDecision:
    action: LifecycleAction
    requested_model_id: str | None
    selected_model_id: str | None
    reason: str
    backend_available: bool
    state: ModelState = ModelState.UNKNOWN
    alternatives: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action.value,
            "requested_model_id": self.requested_model_id,
            "selected_model_id": self.selected_model_id,
            "reason": self.reason,
            "backend_available": self.backend_available,
            "state": self.state.value,
            "alternatives": list(self.alternatives),
        }

    def to_json(self, *, indent: int | None = None) -> str:
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=True)


def _model_state(value: ModelState | str) -> ModelState:
    if isinstance(value, ModelState):
        return value
    try:
        return ModelState(str(value).upper())
    except ValueError as exc:
        raise ValueError(f"invalid ModelState: {value}") from exc


def _validate_timestamp(value: str | None, name: str) -> None:
    if value is None:
        return
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{name} must be an ISO-8601 timestamp") from exc
