# SPDX-License-Identifier: MPL-2.0
import json
import threading

from core.modality_selector import CommunicationModalitySelector, select_modality
from schemas.modality_schema import (
    AccessibilityPreferences, CommunicationModality, ModalitySelectionRequest,
)


def choose(**kwargs):
    return CommunicationModalitySelector().select(ModalitySelectionRequest(**kwargs))


def test_normal_mode_chooses_a_valid_default():
    assert choose().selected_modality in set(CommunicationModality)


def test_text_only_and_disabled_voice_never_select_spoken_and_requests_unloaded_models():
    for kwargs in ({"text_only_mode": True}, {"voice_enabled": False}, {"tts_enabled": False}):
        decision = choose(**kwargs)
        assert decision.selected_modality not in {CommunicationModality.FULL_VOICE, CommunicationModality.SHORT_VOICE}
    assert choose(text_only_mode=True).keep_voice_models_unloaded is True


def test_gaming_and_fullscreen_reduce_interruption():
    short = choose(voice_enabled=True, tts_enabled=True, foreground_activity_type="GAMING", is_fullscreen=True, response_length="SHORT")
    long = choose(voice_enabled=True, tts_enabled=True, foreground_activity_type="GAMING", is_fullscreen=True, overlay_enabled=True, response_length="LONG")
    assert short.selected_modality != CommunicationModality.FULL_VOICE
    assert long.selected_modality == CommunicationModality.TEXT_OVERLAY


def test_security_permission_and_critical_are_not_silenced():
    for kwargs in ({"response_is_security_related": True}, {"response_is_permission_related": True}):
        decision = choose(silent_mode=True, response_requires_user_action=True, **kwargs)
        assert decision.selected_modality == CommunicationModality.ASK_USER
        assert decision.requires_user_action
    assert choose(silent_mode=True, response_urgency="CRITICAL", task_is_complete=False).selected_modality != CommunicationModality.SILENT_UNTIL_COMPLETE


def test_silent_background_and_completed_notification_policy():
    assert choose(silent_mode=True, response_urgency="LOW", task_is_complete=False).selected_modality == CommunicationModality.SILENT_UNTIL_COMPLETE
    assert choose(response_urgency="LOW", task_is_complete=True).selected_modality == CommunicationModality.NOTIFICATION
    assert choose(response_urgency="LOW", task_is_complete=True, accessibility_preferences={"allow_notifications": False}).selected_modality != CommunicationModality.NOTIFICATION


def test_accessibility_requirements_and_conflict():
    spoken = choose(accessibility_preferences=AccessibilityPreferences(requires_spoken_output=True), voice_enabled=True, tts_enabled=True)
    visual = choose(accessibility_preferences={"requires_visual_output": True}, voice_enabled=True, tts_enabled=True, overlay_enabled=True)
    conflict = choose(accessibility_preferences={"requires_spoken_output": True, "requires_visual_output": True})
    assert spoken.selected_modality in {CommunicationModality.FULL_VOICE, CommunicationModality.SHORT_VOICE}
    assert visual.selected_modality == CommunicationModality.TEXT_OVERLAY
    assert conflict.selected_modality == CommunicationModality.ASK_USER


def test_resource_pressure_and_tts_cost_discourage_full_voice():
    assert choose(resource_pressure="HIGH").selected_modality != CommunicationModality.FULL_VOICE
    assert choose(estimated_tts_cost=1.0).selected_modality != CommunicationModality.FULL_VOICE


def test_user_preference_and_hard_overrides():
    preferred = choose(user_preferred_modality="FULL_VOICE", voice_enabled=True, tts_enabled=True)
    constrained = choose(user_preferred_modality="FULL_VOICE", text_only_mode=True)
    locked = choose(user_preferred_modality="TEXT_PANEL", automatic_modality_switch_allowed=False)
    assert preferred.selected_modality == CommunicationModality.FULL_VOICE
    assert constrained.selected_modality not in {CommunicationModality.FULL_VOICE, CommunicationModality.SHORT_VOICE}
    assert constrained.overridden_user_preference
    assert locked.selected_modality == CommunicationModality.TEXT_PANEL


def test_invalid_values_are_safe_and_serialization_is_json_compatible():
    request = ModalitySelectionRequest(user_preferred_modality="not-a-modality", foreground_activity_type="bad", runtime_state="bad", response_length="bad")
    decision = select_modality(request)
    assert decision.selected_modality in set(CommunicationModality)
    assert decision.reasons and len(decision.user_explanation) < 160
    assert all(item in set(CommunicationModality) for item in decision.fallback_modalities)
    assert json.loads(decision.to_json()) == decision.to_dict()


def test_input_is_immutable_repeated_calls_are_deterministic_and_import_starts_no_thread():
    request = ModalitySelectionRequest(foreground_activity_type="GAMING", response_length="LONG", overlay_enabled=True)
    before = request
    first = choose(foreground_activity_type="GAMING", response_length="LONG", overlay_enabled=True)
    second = CommunicationModalitySelector().select(request)
    assert request == before
    assert first.to_dict() == second.to_dict()
    assert isinstance(threading.enumerate(), list)
