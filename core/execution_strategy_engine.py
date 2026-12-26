# SPDX-License-Identifier: MPL-2.0
"""Deterministic execution visibility and interaction policy (Task 74).

This module only classifies metadata and returns a declarative decision.  It has
no execution, browser, UI, Manager, Executor, Scheduler, or runtime integration.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from schemas.execution_strategy_schema import (
    ExecutionStrategyDecision,
    ExecutionStrategyInput,
    InteractionStrategy,
    SafetyLevel,
    VisibilityMode,
)


@dataclass(frozen=True)
class StrategyPolicy:
    """Reviewable thresholds used by the deterministic rules."""

    low_confidence_threshold: float = 0.60
    large_research_source_threshold: int = 8
    high_tab_cost_threshold: int = 6
    low_resource_percent_threshold: float = 20.0


class ExecutionStrategyEngine:
    """Pure policy engine: equal inputs and policy always produce equal output."""

    def __init__(self, policy: StrategyPolicy | None = None) -> None:
        self.policy = policy or StrategyPolicy()

    def decide(
        self,
        metadata: ExecutionStrategyInput | Mapping[str, Any] | None = None,
        **kwargs: Any,
    ) -> ExecutionStrategyDecision:
        """Return a declarative strategy without performing or scheduling work."""
        request = self._request(metadata, kwargs)
        flags = _classify(request, self.policy)
        strategy = self._strategy(request, flags)
        visibility = self._visibility(request, flags)
        return ExecutionStrategyDecision(
            visibility_mode=visibility,
            interaction_strategy=strategy,
            required_visible_steps=self._visible_steps(request, visibility, flags),
            background_preparation_steps=self._background_steps(request, strategy, flags),
            evidence_retention_requirements=self._evidence(request, flags),
            reasons=self._reasons(request, visibility, strategy, flags),
            revalidation_conditions=self._revalidation(request, flags),
        )

    @staticmethod
    def _request(
        metadata: ExecutionStrategyInput | Mapping[str, Any] | None,
        kwargs: Mapping[str, Any],
    ) -> ExecutionStrategyInput:
        if isinstance(metadata, ExecutionStrategyInput):
            if kwargs:
                raise TypeError("keyword metadata cannot be combined with ExecutionStrategyInput")
            return metadata
        values = dict(metadata or {})
        values.update(kwargs)
        return ExecutionStrategyInput(**values)

    def _strategy(self, request: ExecutionStrategyInput, flags: dict[str, bool]) -> InteractionStrategy:
        if flags["user_driven"] or flags["full_navigation"]:
            return InteractionStrategy.GUIDED_NAVIGATION
        if request.user_requested_demonstration:
            return InteractionStrategy.VISIBLE_BROWSER if flags["browser_task"] else InteractionStrategy.VISIBLE_DESKTOP
        if flags["confirmation_required"]:
            return InteractionStrategy.HYBRID
        if request.direct_path_available:
            return InteractionStrategy.DIRECT
        if request.api_available:
            return InteractionStrategy.API_FIRST
        if flags["text_task"]:
            return InteractionStrategy.TEXT_EXTRACTION
        if flags["large_research"] or flags["high_tab_cost"]:
            return InteractionStrategy.BACKGROUND_RESEARCH
        if flags["web_task"]:
            return InteractionStrategy.SEARCH_THEN_OPEN
        return InteractionStrategy.DIRECT

    @staticmethod
    def _visibility(request: ExecutionStrategyInput, flags: dict[str, bool]) -> VisibilityMode:
        if flags["confirmation_required"]:
            return VisibilityMode.VISUAL_CONFIRMATION_REQUIRED
        if flags["user_driven"]:
            return VisibilityMode.USER_DRIVEN
        if flags["full_navigation"] or request.user_requested_demonstration:
            return VisibilityMode.SHOW_ALL_STEPS
        if flags["high_safety"]:
            return VisibilityMode.SHOW_KEY_STEPS
        if flags["large_research"] or flags["high_tab_cost"]:
            return VisibilityMode.BACKGROUND_ONLY
        if flags["low_resources"]:
            return VisibilityMode.MINIMAL_VISIBLE
        if flags["web_task"] and not request.api_available:
            return VisibilityMode.SHOW_KEY_STEPS
        return VisibilityMode.RESULT_ONLY

    @staticmethod
    def _visible_steps(
        request: ExecutionStrategyInput,
        visibility: VisibilityMode,
        flags: dict[str, bool],
    ) -> list[str]:
        if visibility is VisibilityMode.BACKGROUND_ONLY or visibility is VisibilityMode.RESULT_ONLY:
            return []
        if visibility is VisibilityMode.VISUAL_CONFIRMATION_REQUIRED:
            return ["Present the target and proposed operation before any execution.", "Obtain visual verification or explicit user confirmation."]
        if visibility is VisibilityMode.USER_DRIVEN:
            return ["Present the next navigation step.", "Wait for the user to perform and acknowledge each step."]
        if visibility is VisibilityMode.SHOW_ALL_STEPS:
            return ["Show the starting location.", "Show every navigation transition.", "Show the final result state."]
        if visibility is VisibilityMode.SHOW_KEY_STEPS:
            return ["Show source selection.", "Show the final target or proposed change."]
        if flags["low_resources"]:
            return ["Show only the final verification step when resources permit."]
        return ["Show the final interaction step."]

    @staticmethod
    def _background_steps(
        request: ExecutionStrategyInput,
        strategy: InteractionStrategy,
        flags: dict[str, bool],
    ) -> list[str]:
        steps: list[str] = []
        if strategy is InteractionStrategy.API_FIRST:
            steps.append("Prepare an API request plan and expected response fields.")
        elif strategy in (InteractionStrategy.BACKGROUND_RESEARCH, InteractionStrategy.SEARCH_THEN_OPEN):
            steps.append("Rank candidate sources before opening any source.")
            steps.append("Deduplicate candidate sources and cap the planned source set.")
        elif strategy is InteractionStrategy.TEXT_EXTRACTION:
            steps.append("Plan text extraction without rendering interactive content.")
        elif strategy is InteractionStrategy.DIRECT and request.direct_path_available:
            steps.append("Validate the supplied direct path metadata.")
        elif strategy is InteractionStrategy.HYBRID:
            steps.append("Prepare non-interactive facts before the visible confirmation step.")
        if flags["low_resources"]:
            steps.append("Defer optional preparation until the resource budget recovers.")
        return steps

    @staticmethod
    def _evidence(request: ExecutionStrategyInput, flags: dict[str, bool]) -> list[str]:
        requirements = ["Retain the input metadata and deterministic decision reasons."]
        if flags["web_task"] or request.number_of_candidate_sources:
            requirements.append("Retain selected source identifiers and selection rationale.")
        if flags["confirmation_required"] or flags["high_safety"]:
            requirements.append("Retain the confirmation requirement and the verified target description.")
        if request.api_available:
            requirements.append("Retain the planned API endpoint identity and response provenance.")
        return requirements

    @staticmethod
    def _reasons(
        request: ExecutionStrategyInput,
        visibility: VisibilityMode,
        strategy: InteractionStrategy,
        flags: dict[str, bool],
    ) -> list[str]:
        reasons = [f"Selected {strategy.value} from deterministic task metadata.", f"Selected {visibility.value} visibility."]
        if request.direct_path_available:
            reasons.append("A direct path is available.")
        if request.api_available:
            reasons.append("An API path is available and avoids unnecessary visible interaction.")
        if flags["full_navigation"]:
            reasons.append("The user explicitly requested full navigation.")
        elif request.user_requested_demonstration:
            reasons.append("The user requested a demonstration.")
        if flags["large_research"]:
            reasons.append("The candidate source count meets the large-research threshold.")
        if flags["high_tab_cost"]:
            reasons.append("Expected browser tab cost meets the high-cost threshold.")
        if flags["high_safety"]:
            reasons.append("The declared safety level requires visible oversight.")
        if request.visual_verification_required:
            reasons.append("Task metadata explicitly requires visual verification.")
        if flags["low_confidence"]:
            reasons.append("Assistant confidence is below the visual-confirmation threshold.")
        if flags["low_resources"]:
            reasons.append("Runtime state or resource budget indicates low available resources.")
        return reasons

    @staticmethod
    def _revalidation(request: ExecutionStrategyInput, flags: dict[str, bool]) -> list[str]:
        conditions = ["Revalidate if task metadata changes before execution."]
        if request.direct_path_available:
            conditions.append("Revalidate if the direct path is missing, moved, or no longer accessible.")
        if request.api_available:
            conditions.append("Revalidate if API availability, authorization, or response shape changes.")
        if flags["low_resources"]:
            conditions.append("Revalidate when runtime resources recover or degrade further.")
        if flags["web_task"]:
            conditions.append("Revalidate if candidate source count or browser tab cost materially changes.")
        if flags["confirmation_required"]:
            conditions.append("Revalidate after visual verification or explicit user confirmation.")
        return conditions


def decide_execution_strategy(
    metadata: ExecutionStrategyInput | Mapping[str, Any] | None = None,
    **kwargs: Any,
) -> ExecutionStrategyDecision:
    """Convenience wrapper around the default deterministic policy."""
    return ExecutionStrategyEngine().decide(metadata, **kwargs)


def _classify(request: ExecutionStrategyInput, policy: StrategyPolicy) -> dict[str, bool]:
    intent = _normalized(request.user_intent)
    task = _normalized(request.task_type)
    web_task = any(token in task for token in ("web", "browser", "research", "search", "url"))
    browser_task = web_task or any(token in intent for token in ("website", "browser", "web ", "online"))
    low_confidence = request.assistant_confidence < policy.low_confidence_threshold
    high_safety = request.safety_level in (SafetyLevel.HIGH, SafetyLevel.CRITICAL)
    return {
        "web_task": web_task,
        "browser_task": browser_task,
        "text_task": any(token in task for token in ("text", "extract", "document", "summar")),
        "large_research": web_task and request.number_of_candidate_sources >= policy.large_research_source_threshold,
        "high_tab_cost": web_task and request.expected_browser_tab_cost >= policy.high_tab_cost_threshold,
        "low_resources": _low_resources(request.runtime_state, request.resource_budget, policy),
        "low_confidence": low_confidence,
        "high_safety": high_safety,
        "confirmation_required": request.visual_verification_required or high_safety or low_confidence,
        "full_navigation": any(phrase in intent for phrase in ("full navigation", "all steps", "every step", "step by step")),
        "user_driven": any(phrase in intent for phrase in ("guide me", "i will click", "user driven", "let me do")),
    }


def _low_resources(runtime: Mapping[str, Any], budget: Mapping[str, Any], policy: StrategyPolicy) -> bool:
    state_words = " ".join(str(value).upper() for value in _flatten(runtime))
    if any(word in state_words for word in ("LOW_RESOURCE", "MEMORY_PRESSURE", "CRITICAL", "BATTERY_SAVER", "THERMAL_PRESSURE")):
        return True
    for key in ("available_percent", "headroom_percent", "remaining_percent", "cpu_headroom_percent", "memory_headroom_percent"):
        value = _find_number(budget, key)
        if value is not None and value <= policy.low_resource_percent_threshold:
            return True
    return budget.get("low_resources") is True or runtime.get("low_resources") is True


def _flatten(value: Any) -> list[Any]:
    if isinstance(value, Mapping):
        result: list[Any] = []
        for item in value.values():
            result.extend(_flatten(item))
        return result
    if isinstance(value, (list, tuple, set)):
        result = []
        for item in value:
            result.extend(_flatten(item))
        return result
    return [value]


def _find_number(value: Any, wanted_key: str) -> float | None:
    if not isinstance(value, Mapping):
        return None
    for key, item in value.items():
        if str(key).lower() == wanted_key and isinstance(item, (int, float)) and not isinstance(item, bool):
            return float(item)
        nested = _find_number(item, wanted_key)
        if nested is not None:
            return nested
    return None


def _normalized(value: str) -> str:
    return " ".join(value.lower().replace("_", " ").replace("-", " ").split())


__all__ = ["ExecutionStrategyEngine", "StrategyPolicy", "decide_execution_strategy"]
