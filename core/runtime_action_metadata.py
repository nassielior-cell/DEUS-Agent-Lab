# SPDX-License-Identifier: MPL-2.0
"""Immutable Stage 09 admission metadata for current live runtime routes."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from schemas.runtime_safety_schema import GovernedActionKind


@dataclass(frozen=True, slots=True)
class RuntimeActionMetadata:
    action_kind: GovernedActionKind
    required_capability: str | None
    critical_action_class: str | None = None
    effect_owner: str = "LOCALAGENT"


_OBSERVATION_ROUTES = {
    "system_health_agent",
    "resource_manager_agent",
    "file_finder_agent",
    "summary_agent",
    "ui_verification_agent",
}


def metadata_for_route(
    target_agent: object,
    action: object = "",
) -> RuntimeActionMetadata:
    """Return trusted route metadata; an unknown live route fails effectful."""
    target = str(target_agent or "")
    normalized_action = str(action or "").strip().lower()
    if target in _OBSERVATION_ROUTES:
        return RuntimeActionMetadata(GovernedActionKind.OBSERVATION, None)
    if target == "browser_agent":
        kind = (
            GovernedActionKind.SAFE_ACTION
            if normalized_action in {"open_url", "search_web"}
            else GovernedActionKind.OBSERVATION
        )
        return RuntimeActionMetadata(kind, "browser")
    if target == "vision_agent":
        return RuntimeActionMetadata(GovernedActionKind.SAFE_ACTION, "vision")
    if target == "computer_control_agent":
        kind = (
            GovernedActionKind.OBSERVATION
            if normalized_action
            in {"list_running_processes", "get_system_info", "get_process_info"}
            else GovernedActionKind.SAFE_ACTION
        )
        return RuntimeActionMetadata(kind, "computer_control")
    if target in {
        "memory_user_profile_agent",
        "long_term_memory_optimizer_agent",
        "task_history_agent",
        "conversation_session_agent",
    }:
        return RuntimeActionMetadata(GovernedActionKind.SAFE_ACTION, "memory")
    if target in {"code_agent", "code_test_agent", "CodeAgent", "CodeTestAgent"}:
        return RuntimeActionMetadata(GovernedActionKind.UNTRUSTED_CODE, "automation")
    if target == "download_files_agent":
        if normalized_action in {
            "delete_file", "delete_directory", "safe_delete", "purge_recovery",
            "edit_file", "move_file", "rename_file",
        }:
            return RuntimeActionMetadata(
                GovernedActionKind.CRITICAL_ACTION,
                "automation",
                "DELETE_OR_DESTRUCTIVE_FILE_ACTION",
            )
        if normalized_action == "download_file":
            return RuntimeActionMetadata(
                GovernedActionKind.CRITICAL_ACTION,
                "automation",
                "INSTALL_OR_SYSTEM_CHANGE",
            )
        return RuntimeActionMetadata(
            GovernedActionKind.SAFE_ACTION,
            "automation",
        )
    return RuntimeActionMetadata(GovernedActionKind.SAFE_ACTION, "automation")


def metadata_for_step(step: Mapping[str, Any]) -> RuntimeActionMetadata:
    if not isinstance(step, Mapping):
        raise TypeError("step_mapping_required")
    return metadata_for_route(
        step.get("target_agent") or step.get("assigned_agent"),
        step.get("action"),
    )


__all__ = ["RuntimeActionMetadata", "metadata_for_route", "metadata_for_step"]
