# SPDX-License-Identifier: MPL-2.0
"""JSON-safe result contract for the capability and resource score engine."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


SCHEMA_VERSION = "1.0"


class FeatureCost(str, Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    VERY_HIGH = "VERY_HIGH"


@dataclass(frozen=True)
class CapabilityScore:
    """An explainable estimate, not a measured capacity guarantee."""

    hardware_score: int
    headroom_score: int
    overall_score: int
    estimated_safe_heavy_tasks: int
    estimated_safe_background_tasks: int
    feature_costs: dict[str, FeatureCost | str] = field(default_factory=dict)
    recommendations: list[str] = field(default_factory=list)
    recommendation_reasons: dict[str, str] = field(default_factory=dict)
    reasons: list[str] = field(default_factory=list)
    recommended_runtime_settings: dict[str, Any] = field(default_factory=dict)
    timestamp: str = ""
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        for name in ("hardware_score", "headroom_score", "overall_score"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 100:
                raise ValueError(f"{name} must be an integer from 0 to 100")
        for name in ("estimated_safe_heavy_tasks", "estimated_safe_background_tasks"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} must be a non-negative integer")
        if not self.timestamp:
            raise ValueError("timestamp is required")
        normalized: dict[str, FeatureCost] = {}
        for name, cost in self.feature_costs.items():
            normalized[str(name)] = cost if isinstance(cost, FeatureCost) else FeatureCost(str(cost).upper())
        object.__setattr__(self, "feature_costs", normalized)
        missing_reasons = set(self.recommendations) - set(self.recommendation_reasons)
        if missing_reasons:
            raise ValueError("every recommendation must have a recommendation_reasons entry")

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["feature_costs"] = {key: value.value for key, value in self.feature_costs.items()}
        return data

    def to_json(self, *, indent: int | None = None) -> str:
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=True)

