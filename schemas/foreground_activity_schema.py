# SPDX-License-Identifier: MPL-2.0
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields, is_dataclass
from enum import Enum
from typing import Any


class ApplicationCategory(str, Enum):
    GAME = "GAME"
    DEVELOPMENT = "DEVELOPMENT"
    CREATIVE = "CREATIVE"
    BROWSER = "BROWSER"
    OFFICE = "OFFICE"
    MEDIA = "MEDIA"
    SYSTEM = "SYSTEM"
    UNKNOWN = "UNKNOWN"


@dataclass
class ForegroundActivitySnapshot:
    timestamp: str
    process_name: str = "unknown"
    pid: int | str = "unknown"
    window_title: str = "unknown"
    category: ApplicationCategory = ApplicationCategory.UNKNOWN
    fullscreen: bool | str = "unknown"
    gpu_heavy_hint: bool | str = "unknown"
    protected_application: bool = False
    confidence: float = 0.0
    hwnd: int | str = "unknown"
    executable_path: str = "unknown"
    classification_reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.category = _enum_value(ApplicationCategory, self.category)
        self.confidence = max(0.0, min(1.0, float(self.confidence)))

    def to_dict(self) -> dict[str, Any]:
        return _json_safe(asdict(self))

    def to_json(self, *, indent: int | None = None) -> str:
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=True)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ForegroundActivitySnapshot":
        known_fields = {field.name for field in fields(cls)}
        filtered = {key: value for key, value in data.items() if key in known_fields}
        return cls(**filtered)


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
