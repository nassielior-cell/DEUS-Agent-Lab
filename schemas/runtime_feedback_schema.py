# SPDX-License-Identifier: MPL-2.0
"""Structured input contract for Manager runtime feedback presentation."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class CancellationFeedbackCategory(str, Enum):
    SPEECH_STOPPED = "speech_stopped"
    STOP_REQUESTED = "stop_requested"
    ACTION_CANCELLED = "action_cancelled"
    ACTION_CANCEL_REQUESTED = "action_cancel_requested"
    WORKFLOW_CANCELLED = "workflow_cancelled"
    NOTHING_ACTIVE = "nothing_active"
    UNSUPPORTED = "unsupported"
    REJECTED = "rejected"
    TIMED_OUT = "timed_out"
    FAILED = "failed"
    PARTIALLY_COMPLETED = "partially_completed"


@dataclass(frozen=True, slots=True)
class CancellationFeedback:
    """Fixed cancellation acknowledgement; it carries no internal identity."""

    category: CancellationFeedbackCategory
    message: str
    terminal: bool

    def __post_init__(self) -> None:
        if not isinstance(self.category, CancellationFeedbackCategory):
            raise ValueError("invalid cancellation feedback category")
        if not isinstance(self.message, str) or not self.message or len(self.message) > 160:
            raise ValueError("invalid cancellation feedback message")
        if not isinstance(self.terminal, bool):
            raise ValueError("invalid cancellation feedback terminal flag")

    def to_dict(self) -> dict[str, Any]:
        return {
            "category": self.category.value,
            "message": self.message,
            "terminal": self.terminal,
        }


@dataclass(frozen=True)
class RuntimeFeedbackDecision:
    """Runtime facts supplied to the Manager; this schema makes no decisions."""

    runtime_state: str = ""
    decision: str = ""
    reason: str = ""
    paused_tasks: list[str] = field(default_factory=list)
    quality_profile: str = ""
    communication_mode: str = ""
    requires_user_choice: bool = False
    alternatives: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        for name in ("runtime_state", "decision", "reason", "quality_profile", "communication_mode"):
            value = getattr(self, name)
            if not isinstance(value, str):
                raise ValueError(f"{name} must be a string")
        if not isinstance(self.paused_tasks, list) or any(not isinstance(item, str) or not item.strip() for item in self.paused_tasks):
            raise ValueError("paused_tasks must be a list of non-empty strings")
        if not isinstance(self.alternatives, list) or any(not isinstance(item, str) or not item.strip() for item in self.alternatives):
            raise ValueError("alternatives must be a list of non-empty strings")
        if not isinstance(self.requires_user_choice, bool):
            raise ValueError("requires_user_choice must be a boolean")

    @classmethod
    def from_mapping(cls, value: dict[str, Any]) -> "RuntimeFeedbackDecision":
        paused = value.get("paused_tasks", value.get("pause_tasks", []))
        if paused is None:
            paused = []
        normalized_paused = [
            str(item.get("task_id", item.get("task", ""))).strip() if isinstance(item, dict) else str(item).strip()
            for item in paused
        ]
        reason = value.get("reason", "")
        if not reason and isinstance(value.get("reasons"), list) and value["reasons"]:
            reason = value["reasons"][0]
        decision = str(value.get("decision", value.get("admission", "")) or "")
        requires_user_choice = value.get("requires_user_choice", False)
        return cls(
            runtime_state=str(value.get("runtime_state", "") or ""),
            decision=decision,
            reason=str(reason or ""),
            paused_tasks=[item for item in normalized_paused if item],
            quality_profile=str(value.get("quality_profile", "") or ""),
            communication_mode=str(value.get("communication_mode", "") or ""),
            requires_user_choice=requires_user_choice or decision.upper() == "REQUIRE_USER_CHOICE",
            alternatives=[str(item).strip() for item in value.get("alternatives", []) if str(item).strip()],
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
