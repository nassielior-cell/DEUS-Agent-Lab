# SPDX-License-Identifier: MPL-2.0
"""Deterministic conversion of runtime decisions into Manager-facing text."""
from __future__ import annotations

import sys
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any, Mapping

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from schemas.cancellation_contract import (
    CancellationAction,
    CancellationResult,
    CancellationScope,
    CancellationState,
)
from schemas.runtime_feedback_schema import (
    CancellationFeedback,
    CancellationFeedbackCategory,
    RuntimeFeedbackDecision,
)


_DEFAULT_CHOICES = (
    "Queue the task.",
    "Run it with reduced quality.",
    "Pause another background task.",
)
_TEXT_MODES = {"TEXT", "TEXT_OVERLAY", "TEXT_PANEL", "TEXT_ONLY"}


class ManagerRuntimeFeedbackAdapter:
    """Presentation-only adapter. It does not change or infer runtime decisions."""

    def explain(self, runtime_decision: RuntimeFeedbackDecision | Mapping[str, Any] | Any, *, detailed: bool = False) -> str:
        decision = self._coerce(runtime_decision)
        if decision.requires_user_choice:
            return self._approval_request(decision)

        short_lines = self._short_lines(decision)
        if not detailed:
            return "\n".join(short_lines)

        detailed_lines: list[str] = []
        if decision.reason:
            detailed_lines.extend(("Reason:", decision.reason, ""))
        actions = self._actions(decision)
        if actions:
            detailed_lines.append("Actions:")
            detailed_lines.extend(f"- {action}" for action in actions)
        return "\n".join(detailed_lines or short_lines)

    def cancellation_feedback(self, result: CancellationResult) -> CancellationFeedback:
        """Present Coordinator truth through fixed, content-free templates."""

        if not isinstance(result, CancellationResult):
            raise TypeError("cancellation result must be CancellationResult")
        speech = result.action is CancellationAction.STOP_SPEAKING
        terminal = result.finished_at is not None
        target_count = len(result.resolved_operation_ids)

        if result.state in {
            CancellationState.REQUESTED,
            CancellationState.RESOLVING_TARGET,
        }:
            if speech:
                return CancellationFeedback(
                    CancellationFeedbackCategory.STOP_REQUESTED,
                    "Speech stop request received.",
                    False,
                )
            return CancellationFeedback(
                CancellationFeedbackCategory.ACTION_CANCEL_REQUESTED,
                "Cancellation request received.",
                False,
            )
        if result.state is CancellationState.CANCELLED:
            if speech:
                return CancellationFeedback(
                    CancellationFeedbackCategory.SPEECH_STOPPED,
                    "Speech stopped.",
                    True,
                )
            if result.scope is CancellationScope.WORKFLOW:
                return CancellationFeedback(
                    CancellationFeedbackCategory.WORKFLOW_CANCELLED,
                    "Workflow cancelled.",
                    True,
                )
            return CancellationFeedback(
                CancellationFeedbackCategory.ACTION_CANCELLED,
                "Action cancelled.",
                True,
            )
        if result.state in {CancellationState.ACCEPTED, CancellationState.CANCELLING}:
            if speech:
                return CancellationFeedback(
                    CancellationFeedbackCategory.STOP_REQUESTED,
                    "Speech stop requested.",
                    False,
                )
            return CancellationFeedback(
                CancellationFeedbackCategory.ACTION_CANCEL_REQUESTED,
                "Cancellation requested.",
                False,
            )
        if result.state is CancellationState.PAUSING:
            return CancellationFeedback(
                CancellationFeedbackCategory.ACTION_CANCEL_REQUESTED,
                "Pause requested.",
                False,
            )
        if result.state is CancellationState.PAUSED:
            return CancellationFeedback(
                CancellationFeedbackCategory.ACTION_CANCEL_REQUESTED,
                "Pause completed.",
                True,
            )
        if result.state is CancellationState.RESUMING:
            return CancellationFeedback(
                CancellationFeedbackCategory.ACTION_CANCEL_REQUESTED,
                "Resume completed." if result.effect_observed else "Resume requested.",
                False,
            )
        if result.state is CancellationState.COMPLETED_BEFORE_CANCEL:
            message = (
                "Nothing is speaking."
                if speech
                else "Nothing active."
                if target_count == 0
                else "The action had already completed."
            )
            return CancellationFeedback(
                CancellationFeedbackCategory.NOTHING_ACTIVE,
                message,
                True,
            )
        if result.state is CancellationState.UNSUPPORTED:
            return CancellationFeedback(
                CancellationFeedbackCategory.UNSUPPORTED,
                "This cancellation is unsupported.",
                True,
            )
        if result.state is CancellationState.REJECTED:
            return CancellationFeedback(
                CancellationFeedbackCategory.REJECTED,
                "Cancellation was rejected.",
                True,
            )
        if result.state is CancellationState.TIMED_OUT:
            return CancellationFeedback(
                CancellationFeedbackCategory.TIMED_OUT,
                "Cancellation timed out.",
                True,
            )
        if (
            result.state is CancellationState.FAILED
            and target_count > 1
            and (result.signal_delivered or result.target_acknowledged)
        ):
            return CancellationFeedback(
                CancellationFeedbackCategory.PARTIALLY_COMPLETED,
                "Cancellation was only partially completed.",
                True,
            )
        return CancellationFeedback(
            CancellationFeedbackCategory.FAILED,
            "Cancellation failed.",
            terminal,
        )

    def explain_cancellation(self, result: CancellationResult) -> str:
        return self.cancellation_feedback(result).message

    @staticmethod
    def _coerce(value: RuntimeFeedbackDecision | Mapping[str, Any] | Any) -> RuntimeFeedbackDecision:
        if isinstance(value, RuntimeFeedbackDecision):
            return value
        if hasattr(value, "to_dict"):
            value = value.to_dict()
        elif is_dataclass(value):
            value = asdict(value)
        if not isinstance(value, Mapping):
            raise TypeError("runtime decision must be a mapping or RuntimeFeedbackDecision")
        return RuntimeFeedbackDecision.from_mapping(dict(value))

    def _short_lines(self, decision: RuntimeFeedbackDecision) -> list[str]:
        lines: list[str] = []
        if decision.runtime_state.upper() == "GAMING":
            lines.append("I'm keeping your game responsive.")
        elif decision.runtime_state.upper() == "MEMORY_PRESSURE":
            lines.append("I'm reducing assistant load while memory is under pressure.")
        elif decision.decision.upper() == "RUN_REDUCED":
            lines.append("I'm running this in reduced mode.")
        if decision.paused_tasks:
            lines.append(f"I temporarily paused {self._natural_list(decision.paused_tasks)}.")
        if decision.communication_mode.upper() in _TEXT_MODES:
            lines.append("I switched to text replies.")
        if decision.reason and not lines:
            lines.append(f"Reason: {decision.reason}")
        return lines

    def _actions(self, decision: RuntimeFeedbackDecision) -> list[str]:
        actions = [f"paused {task}" for task in decision.paused_tasks]
        if decision.decision.upper() == "RUN_REDUCED":
            actions.append("ran the request in reduced mode")
        if decision.communication_mode.upper() in _TEXT_MODES:
            actions.append("reduced communication to text")
        return actions

    def _approval_request(self, decision: RuntimeFeedbackDecision) -> str:
        choices = tuple(decision.alternatives) or _DEFAULT_CHOICES
        lines = ["The computer is currently busy.", "", "Would you like me to:", ""]
        lines.extend(f"{number}. {choice}" for number, choice in enumerate(choices, start=1))
        return "\n".join(lines)

    @staticmethod
    def _natural_list(values: list[str]) -> str:
        if len(values) == 1:
            return values[0]
        if len(values) == 2:
            return f"{values[0]} and {values[1]}"
        return f"{', '.join(values[:-1])}, and {values[-1]}"


def _manual_self_test() -> None:
    adapter = ManagerRuntimeFeedbackAdapter()
    gaming = adapter.explain({"runtime_state": "GAMING", "decision": "RUN_REDUCED", "reason": "High GPU usage", "paused_tasks": ["code analysis"], "quality_profile": "GAMING_MINIMAL", "communication_mode": "TEXT_OVERLAY"})
    memory = adapter.explain({"runtime_state": "MEMORY_PRESSURE", "reason": "Memory pressure"})
    approval = adapter.explain({"requires_user_choice": True})
    detailed = adapter.explain({"decision": "RUN_REDUCED", "reason": "GPU usage is above budget", "paused_tasks": ["code analysis"], "communication_mode": "TEXT_OVERLAY"}, detailed=True)
    missing = adapter.explain({"decision": "RUN_REDUCED"})
    assert "game responsive" in gaming and "code analysis" in gaming
    assert "memory" in memory.lower()
    assert "1. Queue the task." in approval
    assert "Reason:" in detailed and "Actions:" in detailed
    assert "paused" not in missing and "text" not in missing.lower()
    print("Manager runtime feedback manual tests: PASS (5/5)")


if __name__ == "__main__":
    _manual_self_test()
