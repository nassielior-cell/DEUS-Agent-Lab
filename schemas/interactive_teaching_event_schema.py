# SPDX-License-Identifier: MPL-2.0
"""Privacy-safe metadata contracts for Interactive Teaching runtime events.

These definitions describe facts that may travel on ``RuntimeEventBus``.  They
are deliberately not an event transport and never contain screen or input data.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from enum import Enum
import re
from typing import Any, Mapping

from schemas.runtime_event_schema import RuntimeEvent


class InteractiveTeachingEventType(str, Enum):
    TEACHING_SESSION_STARTED = "teaching_session_started"
    TEACHING_SESSION_PAUSED = "teaching_session_paused"
    TEACHING_SESSION_COMPLETED = "teaching_session_completed"
    VISUAL_SCENE_VALIDATED = "visual_scene_validated"
    VISUAL_SCENE_INVALIDATED = "visual_scene_invalidated"
    OVERLAY_DISPLAYED = "overlay_displayed"
    OVERLAY_CLEARED = "overlay_cleared"
    TARGET_CONFIRMATION_REQUESTED = "target_confirmation_requested"
    TARGET_CONFIRMED = "target_confirmed"
    TARGET_REJECTED = "target_rejected"
    LESSON_STEP_CHANGED = "lesson_step_changed"
    NOTEBOOK_UPDATED = "notebook_updated"
    PRACTICE_HINT_REQUESTED = "practice_hint_requested"
    USER_TOOK_CONTROL = "user_took_control"
    EXECUTION_VISIBILITY_DECIDED = "execution_visibility_decided"


SUPPORTED_INTERACTIVE_TEACHING_EVENT_TYPES = frozenset(item.value for item in InteractiveTeachingEventType)

# These are lifecycle and decision facts useful to the Manager.  High-frequency
# rendering and notebook bookkeeping events intentionally stay out of this set.
MANAGER_INTERACTIVE_TEACHING_EVENT_TYPES = frozenset({
    InteractiveTeachingEventType.TEACHING_SESSION_STARTED.value,
    InteractiveTeachingEventType.TEACHING_SESSION_PAUSED.value,
    InteractiveTeachingEventType.TEACHING_SESSION_COMPLETED.value,
    InteractiveTeachingEventType.VISUAL_SCENE_INVALIDATED.value,
    InteractiveTeachingEventType.TARGET_CONFIRMATION_REQUESTED.value,
    InteractiveTeachingEventType.TARGET_CONFIRMED.value,
    InteractiveTeachingEventType.TARGET_REJECTED.value,
    InteractiveTeachingEventType.USER_TOOK_CONTROL.value,
    InteractiveTeachingEventType.EXECUTION_VISIBILITY_DECIDED.value,
})

_REQUIRED_FIELDS = {
    "teaching_session_started": {"session_id", "lesson_reference"},
    "teaching_session_paused": {"session_id", "reason_code"},
    "teaching_session_completed": {"session_id", "completion_status"},
    "visual_scene_validated": {"scene_id", "validation_status"},
    "visual_scene_invalidated": {"scene_id", "reason_code"},
    "overlay_displayed": {"scene_id", "overlay_reference"},
    "overlay_cleared": {"scene_id", "reason_code"},
    "target_confirmation_requested": {"confirmation_id", "scene_id", "anchor_id"},
    "target_confirmed": {"confirmation_id", "scene_id", "anchor_id"},
    "target_rejected": {"confirmation_id", "scene_id", "anchor_id"},
    "lesson_step_changed": {"session_id", "step_reference", "step_index"},
    "notebook_updated": {"session_id", "notebook_reference", "revision"},
    "practice_hint_requested": {"session_id", "step_reference"},
    "user_took_control": {"session_id", "control_scope"},
    "execution_visibility_decided": {"task_reference", "visibility_mode", "interaction_strategy"},
}
_OPTIONAL_FIELDS = {
    "teaching_session_started": {"mode", "session_state"},
    "teaching_session_paused": {"session_state"},
    "teaching_session_completed": {"session_state", "step_count"},
    "visual_scene_validated": {"confidence", "scene_generation"},
    "visual_scene_invalidated": {"scene_generation", "invalidation_count"},
    "overlay_displayed": {"session_id", "primitive_count"},
    "overlay_cleared": {"session_id", "overlay_reference"},
    "target_confirmation_requested": {"confidence", "requires_revalidation"},
    "target_confirmed": {"confidence", "requires_revalidation"},
    "target_rejected": {"reason_code", "requires_revalidation"},
    "lesson_step_changed": {"previous_step_reference"},
    "notebook_updated": {"change_kind"},
    "practice_hint_requested": {"hint_reference"},
    "user_took_control": {"scene_id", "reason_code"},
    "execution_visibility_decided": {"decision_reference", "reason_codes"},
}
_FORBIDDEN_TERMS = frozenset({
    "ocr", "screenshot", "screen_content", "screencontent", "image", "pixel",
    "keystroke", "keyboard", "pointer", "mouse", "cursor", "text", "transcript",
})
_METADATA_TOKEN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$")


def is_interactive_teaching_event_type(event_type: Any) -> bool:
    value = event_type.value if isinstance(event_type, Enum) else event_type
    return isinstance(value, str) and value in SUPPORTED_INTERACTIVE_TEACHING_EVENT_TYPES


def is_safe_interactive_teaching_token(value: Any) -> bool:
    """Whether a component/reference value cannot carry free-form content."""
    return isinstance(value, str) and _METADATA_TOKEN.fullmatch(value) is not None


def validate_interactive_teaching_metadata(event_type: Any, metadata: Mapping[str, Any]) -> dict[str, Any]:
    """Return a copied, safe metadata mapping or raise ``ValueError``.

    The allow-list makes accidental raw visual/input payloads invalid rather
    than relying only on redaction after an event has already been retained.
    """
    value = event_type.value if isinstance(event_type, InteractiveTeachingEventType) else event_type
    if not is_interactive_teaching_event_type(value):
        raise ValueError("unsupported interactive teaching event type")
    if not isinstance(metadata, Mapping):
        raise ValueError("interactive teaching metadata must be a mapping")
    data = dict(metadata)
    allowed = _REQUIRED_FIELDS[value] | _OPTIONAL_FIELDS[value]
    if not _REQUIRED_FIELDS[value].issubset(data) or set(data) - allowed:
        raise ValueError("interactive teaching metadata has missing or unsupported fields")
    for key, item in data.items():
        normalized = key.lower().replace("-", "_").replace(" ", "_")
        if any(term in normalized for term in _FORBIDDEN_TERMS):
            raise ValueError("sensitive visual or input data is not allowed in event metadata")
        _validate_value(key, item)
    return deepcopy(data)


def _validate_value(name: str, value: Any) -> None:
    if name in {"step_index", "revision", "step_count", "scene_generation", "invalidation_count", "primitive_count"}:
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f"{name} must be a non-negative integer")
    elif name == "confidence":
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= float(value) <= 1:
            raise ValueError("confidence must be between 0 and 1")
    elif name == "requires_revalidation":
        if not isinstance(value, bool):
            raise ValueError("requires_revalidation must be a boolean")
    elif name == "reason_codes":
        if not isinstance(value, (tuple, list)) or not all(isinstance(item, str) and _METADATA_TOKEN.fullmatch(item) for item in value):
            raise ValueError("reason_codes must be a bounded list of codes")
    elif not isinstance(value, str) or not _METADATA_TOKEN.fullmatch(value):
        raise ValueError(f"{name} must be a bounded metadata token")


@dataclass(frozen=True)
class InteractiveTeachingEvent:
    """Validated metadata that can be converted to the existing runtime event."""

    event_type: InteractiveTeachingEventType | str
    source: str
    metadata: Mapping[str, Any] = field(default_factory=dict)
    priority: int = 0

    def __post_init__(self) -> None:
        event_type = self.event_type.value if isinstance(self.event_type, InteractiveTeachingEventType) else self.event_type
        if not is_interactive_teaching_event_type(event_type):
            raise ValueError("unsupported interactive teaching event type")
        if not is_safe_interactive_teaching_token(self.source):
            raise ValueError("source must be a bounded component token")
        object.__setattr__(self, "event_type", InteractiveTeachingEventType(event_type))
        object.__setattr__(self, "source", self.source.strip())
        object.__setattr__(self, "metadata", validate_interactive_teaching_metadata(event_type, self.metadata))
        if isinstance(self.priority, bool) or not isinstance(self.priority, int) or self.priority < 0:
            raise ValueError("priority must be a non-negative integer")

    def to_runtime_event(self) -> RuntimeEvent:
        return RuntimeEvent.create(self.event_type.value, self.source, self.metadata, priority=self.priority)


__all__ = [
    "InteractiveTeachingEvent", "InteractiveTeachingEventType",
    "MANAGER_INTERACTIVE_TEACHING_EVENT_TYPES", "SUPPORTED_INTERACTIVE_TEACHING_EVENT_TYPES",
    "is_interactive_teaching_event_type", "is_safe_interactive_teaching_token",
    "validate_interactive_teaching_metadata",
]
