# SPDX-License-Identifier: MPL-2.0
"""Typed, JSON-safe contracts for deterministic execution strategy decisions.

The contracts in this module are descriptive only.  They neither authorize nor
perform execution, UI interaction, browser control, or runtime changes.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Mapping


SCHEMA_VERSION = "1.0"


class ExecutionStrategyValidationError(ValueError):
    """Raised when execution-strategy metadata is malformed."""


class VisibilityMode(str, Enum):
    BACKGROUND_ONLY = "BACKGROUND_ONLY"
    RESULT_ONLY = "RESULT_ONLY"
    MINIMAL_VISIBLE = "MINIMAL_VISIBLE"
    SHOW_KEY_STEPS = "SHOW_KEY_STEPS"
    SHOW_ALL_STEPS = "SHOW_ALL_STEPS"
    USER_DRIVEN = "USER_DRIVEN"
    VISUAL_CONFIRMATION_REQUIRED = "VISUAL_CONFIRMATION_REQUIRED"


class InteractionStrategy(str, Enum):
    DIRECT = "DIRECT"
    API_FIRST = "API_FIRST"
    SEARCH_THEN_OPEN = "SEARCH_THEN_OPEN"
    BACKGROUND_RESEARCH = "BACKGROUND_RESEARCH"
    TEXT_EXTRACTION = "TEXT_EXTRACTION"
    VISIBLE_BROWSER = "VISIBLE_BROWSER"
    VISIBLE_DESKTOP = "VISIBLE_DESKTOP"
    GUIDED_NAVIGATION = "GUIDED_NAVIGATION"
    HYBRID = "HYBRID"


class SafetyLevel(str, Enum):
    LOW = "LOW"
    NORMAL = "NORMAL"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


def _enum(value: Any, enum_type: type[Enum], name: str) -> Enum:
    try:
        return value if isinstance(value, enum_type) else enum_type(str(value).upper())
    except (TypeError, ValueError) as exc:
        raise ExecutionStrategyValidationError(f"invalid {name}") from exc


def _bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ExecutionStrategyValidationError(f"{name} must be a boolean")
    return value


def _non_negative_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ExecutionStrategyValidationError(f"{name} must be a non-negative integer")
    return value


def _string(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ExecutionStrategyValidationError(f"{name} must be a non-empty string")
    return value.strip()


def _string_list(value: Any, name: str, *, allow_empty: bool = True) -> list[str]:
    if not isinstance(value, (list, tuple)):
        raise ExecutionStrategyValidationError(f"{name} must be a list of strings")
    result = [_string(item, name) for item in value]
    if not allow_empty and not result:
        raise ExecutionStrategyValidationError(f"{name} must not be empty")
    return result


def _mapping(value: Any, name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ExecutionStrategyValidationError(f"{name} must be a mapping")
    return dict(value)


@dataclass(frozen=True)
class ExecutionStrategyInput:
    """Facts used by the policy engine; no field grants action authority."""

    user_intent: str
    task_type: str
    safety_level: SafetyLevel | str = SafetyLevel.NORMAL
    runtime_state: Mapping[str, Any] = field(default_factory=dict)
    resource_budget: Mapping[str, Any] = field(default_factory=dict)
    assistant_confidence: float = 1.0
    visual_verification_required: bool = False
    direct_path_available: bool = False
    api_available: bool = False
    user_requested_demonstration: bool = False
    number_of_candidate_sources: int = 0
    expected_browser_tab_cost: int = 0
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        object.__setattr__(self, "user_intent", _string(self.user_intent, "user_intent"))
        object.__setattr__(self, "task_type", _string(self.task_type, "task_type"))
        object.__setattr__(self, "safety_level", _enum(self.safety_level, SafetyLevel, "safety_level"))
        object.__setattr__(self, "runtime_state", _mapping(self.runtime_state, "runtime_state"))
        object.__setattr__(self, "resource_budget", _mapping(self.resource_budget, "resource_budget"))
        if isinstance(self.assistant_confidence, bool) or not isinstance(self.assistant_confidence, (int, float)):
            raise ExecutionStrategyValidationError("assistant_confidence must be a number from 0.0 to 1.0")
        confidence = float(self.assistant_confidence)
        if not 0.0 <= confidence <= 1.0:
            raise ExecutionStrategyValidationError("assistant_confidence must be a number from 0.0 to 1.0")
        object.__setattr__(self, "assistant_confidence", confidence)
        for name in (
            "visual_verification_required",
            "direct_path_available",
            "api_available",
            "user_requested_demonstration",
        ):
            object.__setattr__(self, name, _bool(getattr(self, name), name))
        for name in ("number_of_candidate_sources", "expected_browser_tab_cost"):
            object.__setattr__(self, name, _non_negative_int(getattr(self, name), name))
        if self.schema_version != SCHEMA_VERSION:
            raise ExecutionStrategyValidationError("unsupported schema_version")

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["safety_level"] = self.safety_level.value
        return data


@dataclass(frozen=True)
class ExecutionStrategyDecision:
    """Advisory policy result.  Consumers must separately authorize any action."""

    visibility_mode: VisibilityMode | str
    interaction_strategy: InteractionStrategy | str
    required_visible_steps: list[str] = field(default_factory=list)
    background_preparation_steps: list[str] = field(default_factory=list)
    evidence_retention_requirements: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    revalidation_conditions: list[str] = field(default_factory=list)
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        object.__setattr__(self, "visibility_mode", _enum(self.visibility_mode, VisibilityMode, "visibility_mode"))
        object.__setattr__(self, "interaction_strategy", _enum(self.interaction_strategy, InteractionStrategy, "interaction_strategy"))
        for name in (
            "required_visible_steps",
            "background_preparation_steps",
            "evidence_retention_requirements",
            "reasons",
            "revalidation_conditions",
        ):
            object.__setattr__(self, name, _string_list(getattr(self, name), name, allow_empty=name != "reasons"))
        if self.schema_version != SCHEMA_VERSION:
            raise ExecutionStrategyValidationError("unsupported schema_version")

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["visibility_mode"] = self.visibility_mode.value
        data["interaction_strategy"] = self.interaction_strategy.value
        return data


__all__ = [
    "ExecutionStrategyDecision",
    "ExecutionStrategyInput",
    "ExecutionStrategyValidationError",
    "InteractionStrategy",
    "SafetyLevel",
    "VisibilityMode",
]
