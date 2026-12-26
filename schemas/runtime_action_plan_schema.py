# SPDX-License-Identifier: MPL-2.0
"""Output contract for the deterministic Runtime Orchestrator."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any


SCHEMA_VERSION = "1.0"


class RuntimeActionPlanValidationError(ValueError):
    pass


@dataclass(frozen=True)
class RuntimeActionPlan:
    """A plan of requested actions; this contract grants no execution authority."""

    runtime_state: str
    runtime_budget: str
    admission: str
    quality_profile: str
    communication_mode: str
    pause_tasks: list[dict[str, Any]] = field(default_factory=list)
    degrade_tasks: list[dict[str, Any]] = field(default_factory=list)
    model_actions: list[dict[str, Any]] = field(default_factory=list)
    scheduler_feedback: dict[str, Any] = field(default_factory=dict)
    executor_feedback: dict[str, Any] = field(default_factory=dict)
    reasons: list[str] = field(default_factory=list)
    timestamp: str = ""
    source_decisions: dict[str, Any] = field(default_factory=dict)
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        for name in ("runtime_state", "runtime_budget", "admission", "quality_profile", "communication_mode"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise RuntimeActionPlanValidationError(f"{name} must be a non-empty string")
        for name in ("pause_tasks", "degrade_tasks", "model_actions"):
            value = getattr(self, name)
            if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
                raise RuntimeActionPlanValidationError(f"{name} must be a list of objects")
        for name in ("scheduler_feedback", "executor_feedback", "source_decisions"):
            if not isinstance(getattr(self, name), dict):
                raise RuntimeActionPlanValidationError(f"{name} must be an object")
        if not isinstance(self.reasons, list) or any(not isinstance(item, str) or not item for item in self.reasons):
            raise RuntimeActionPlanValidationError("reasons must be a list of non-empty strings")
        try:
            datetime.fromisoformat(self.timestamp.replace("Z", "+00:00"))
        except (AttributeError, ValueError) as exc:
            raise RuntimeActionPlanValidationError("timestamp must be ISO-8601") from exc

    @property
    def reason(self) -> str:
        return self.reasons[0] if self.reasons else ""

    def to_dict(self) -> dict[str, Any]:
        return _json_safe(asdict(self))

    def to_json(self, *, indent: int | None = None) -> str:
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=True, sort_keys=True)


def _json_safe(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value
