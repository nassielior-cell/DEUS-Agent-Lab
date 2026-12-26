# SPDX-License-Identifier: MPL-2.0
"""Structured output contract for deterministic workload admission."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


SCHEMA_VERSION = "1.0"


class AdmissionDecisionType(str, Enum):
    RUN_FULL = "RUN_FULL"
    RUN_BALANCED = "RUN_BALANCED"
    RUN_REDUCED = "RUN_REDUCED"
    QUEUE = "QUEUE"
    PAUSE_OTHER_TASK = "PAUSE_OTHER_TASK"
    REQUIRE_USER_CHOICE = "REQUIRE_USER_CHOICE"
    REJECT_TEMPORARILY = "REJECT_TEMPORARILY"
    REJECT_UNSUPPORTED = "REJECT_UNSUPPORTED"


@dataclass(frozen=True)
class AdmissionDecision:
    """A decision only; this object grants no permission and performs no action."""

    decision: AdmissionDecisionType
    reason: str
    required_changes: list[str] = field(default_factory=list)
    suggested_user_message: str = ""
    reevaluation_condition: str = ""
    confidence: float = 1.0
    evaluation_time: str = ""
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not isinstance(self.decision, AdmissionDecisionType):
            object.__setattr__(self, "decision", AdmissionDecisionType(str(self.decision)))
        if not isinstance(self.reason, str) or not self.reason.strip():
            raise ValueError("reason must be a non-empty string")
        if not isinstance(self.required_changes, list) or any(
            not isinstance(item, str) or not item.strip() for item in self.required_changes
        ):
            raise ValueError("required_changes must be a list of non-empty strings")
        if not isinstance(self.suggested_user_message, str):
            raise ValueError("suggested_user_message must be a string")
        if not isinstance(self.reevaluation_condition, str):
            raise ValueError("reevaluation_condition must be a string")
        confidence = float(self.confidence)
        if not 0.0 <= confidence <= 1.0:
            raise ValueError("confidence must be between 0.0 and 1.0")
        object.__setattr__(self, "confidence", confidence)
        if not isinstance(self.evaluation_time, str):
            raise ValueError("evaluation_time must be a string")

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["decision"] = self.decision.value
        return data

    def to_json(self, *, indent: int | None = None) -> str:
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=True)

