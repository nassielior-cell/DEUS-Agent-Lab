# SPDX-License-Identifier: MPL-2.0
"""Pure deterministic selection of a recommended communication modality."""
from __future__ import annotations

from schemas.modality_schema import (
    CommunicationModality, DecisionConfidence, ForegroundActivityType,
    ModalityDecision, ModalitySelectionRequest, ResourcePressure,
    ResponseLength, ResponseUrgency,
)
from schemas.runtime_state_schema import RuntimeStateId

_SPOKEN = {CommunicationModality.FULL_VOICE, CommunicationModality.SHORT_VOICE}
_PRESSURED_STATES = {RuntimeStateId.MEMORY_PRESSURE, RuntimeStateId.GPU_PRESSURE, RuntimeStateId.THERMAL_PRESSURE, RuntimeStateId.CRITICAL}


class CommunicationModalitySelector:
    """Side-effect-free policy component which returns a communication recommendation."""

    def select(self, request: ModalitySelectionRequest) -> ModalityDecision:
        """Select one modality using stable, documented precedence rules."""
        if not isinstance(request, ModalitySelectionRequest):
            request = ModalitySelectionRequest(**request) if isinstance(request, dict) else ModalitySelectionRequest()
        reasons: list[str] = []
        voice_allowed = request.voice_enabled and request.tts_enabled and not request.text_only_mode
        visual_required = request.accessibility_preferences.requires_visual_output
        user_action = request.response_requires_user_action or request.response_is_security_related or request.response_is_permission_related
        unloaded = request.text_only_mode or not request.voice_enabled or not request.tts_enabled

        if user_action:
            kind = "security" if request.response_is_security_related else "permission" if request.response_is_permission_related else "user action"
            has_preference = request.user_preferred_modality is not None
            return self._decision(CommunicationModality.ASK_USER, DecisionConfidence.HIGH, [f"{kind.capitalize()} confirmation requires a user decision."], "Your confirmation is required before continuing.", voice_allowed, True, True, unloaded, request, override=has_preference, override_reason="Confirmation requests require ASK_USER." if has_preference else None)

        prefs = request.accessibility_preferences
        if prefs.requires_spoken_output and prefs.requires_visual_output:
            return self._decision(CommunicationModality.ASK_USER, DecisionConfidence.MEDIUM, ["Spoken and visual output are both required, but this single-modality recommendation cannot guarantee both."], "Please choose how you would like this response presented.", voice_allowed, True, False, unloaded, request)

        if request.text_only_mode:
            modality = self._visual(request)
            has_spoken_preference = request.user_preferred_modality in _SPOKEN
            return self._decision(modality, DecisionConfidence.HIGH, ["Text-only mode is a hard constraint.", "Voice resources should remain unloaded."], "Using text because text-only mode is enabled.", False, visual_required, False, True, request, override=has_spoken_preference, override_reason="Text-only mode does not allow spoken output." if has_spoken_preference else None)

        if not voice_allowed:
            modality = self._visual(request)
            reason = "Voice output is unavailable because voice or TTS is disabled."
            return self._decision(modality, DecisionConfidence.HIGH, [reason], "Using text because spoken output is unavailable.", False, visual_required, False, unloaded, request, override=request.user_preferred_modality in _SPOKEN, override_reason=reason if request.user_preferred_modality in _SPOKEN else None)

        if prefs.requires_visual_output:
            return self._decision(self._visual(request), DecisionConfidence.HIGH, ["Accessibility settings require visual output."], "Using text to meet your visual-output preference.", voice_allowed, True, False, unloaded, request, override=request.user_preferred_modality in _SPOKEN, override_reason="Accessibility settings require visual output." if request.user_preferred_modality in _SPOKEN else None)

        if prefs.requires_spoken_output:
            chosen = CommunicationModality.SHORT_VOICE if self._interrupt_sensitive(request) or request.response_length is ResponseLength.SHORT else CommunicationModality.FULL_VOICE
            return self._decision(chosen, DecisionConfidence.HIGH, ["Accessibility settings require spoken output."], "Using spoken output to meet your accessibility preference.", True, False, False, unloaded, request)

        preference = request.user_preferred_modality
        if preference and self._preference_safe(preference, request):
            if not request.automatic_modality_switch_allowed:
                return self._decision(preference, DecisionConfidence.HIGH, ["A valid user-selected modality is protected because automatic switching is disabled."], "Using your selected communication style.", voice_allowed, False, False, unloaded, request)
            if preference is CommunicationModality.FULL_VOICE and self._interrupt_sensitive(request):
                reasons.append("Full voice preference is deferred to reduce interruption in the active foreground context.")
            elif not self._resource_constrained(request) or preference not in _SPOKEN:
                return self._decision(preference, DecisionConfidence.HIGH, ["Using the valid user-selected modality preference."], "Using your selected communication style.", voice_allowed, False, False, unloaded, request)

        if request.silent_mode and not request.task_is_complete and request.response_urgency is ResponseUrgency.LOW:
            return self._decision(CommunicationModality.SILENT_UNTIL_COMPLETE, DecisionConfidence.HIGH, reasons + ["Silent mode suppresses low-urgency updates while background work is incomplete."], "Waiting silently until the background task finishes.", voice_allowed, False, False, unloaded, request)

        if request.task_is_complete and request.response_urgency is ResponseUrgency.LOW and prefs.allow_notifications:
            return self._decision(CommunicationModality.NOTIFICATION, DecisionConfidence.HIGH, reasons + ["A completed low-urgency task can use a brief notification."], "The background task is complete.", voice_allowed, False, False, unloaded, request)

        if self._gaming_or_fullscreen(request):
            if request.response_length is ResponseLength.LONG:
                return self._decision(self._visual(request), DecisionConfidence.HIGH, reasons + ["Long responses avoid interruption during gaming or full-screen activity."], "Using text to avoid interrupting the full-screen application.", voice_allowed, False, False, unloaded, request)
            if request.response_urgency is ResponseUrgency.LOW and not request.task_is_complete:
                return self._decision(CommunicationModality.NOTIFICATION if prefs.allow_notifications else CommunicationModality.SILENT_UNTIL_COMPLETE, DecisionConfidence.MEDIUM, reasons + ["A brief low-urgency update minimizes interruption during gaming or full-screen activity."], "Keeping this update brief while you use a full-screen application.", voice_allowed, False, False, unloaded, request)
            return self._decision(CommunicationModality.SHORT_VOICE, DecisionConfidence.HIGH, reasons + ["Short voice minimizes interruption during gaming or full-screen activity."], "Using a short voice reply to avoid interrupting the full-screen application.", voice_allowed, False, False, unloaded, request)

        if self._resource_constrained(request):
            modality = CommunicationModality.NOTIFICATION if request.response_length is ResponseLength.SHORT and prefs.allow_notifications else self._visual(request)
            return self._decision(modality, DecisionConfidence.HIGH, reasons + ["Resource pressure or TTS cost discourages full voice output."], "Using a lightweight text update because system resources are limited.", voice_allowed, False, False, unloaded, request)

        if prefs.prefers_visual_output or request.response_length is ResponseLength.LONG:
            return self._decision(self._visual(request), DecisionConfidence.MEDIUM, reasons + ["A visual response is clearer for the requested response length or preference."], "Using text so the response is easy to review.", voice_allowed, False, False, unloaded, request)
        if prefs.prefers_spoken_output or request.response_length is ResponseLength.SHORT:
            return self._decision(CommunicationModality.SHORT_VOICE, DecisionConfidence.MEDIUM, reasons + ["A short spoken response is suitable for this request."], "Using a short voice reply.", voice_allowed, False, False, unloaded, request)
        return self._decision(CommunicationModality.TEXT_PANEL, DecisionConfidence.MEDIUM, reasons + ["Text panel is the safe normal-mode default."], "Using text for a clear, reviewable response.", voice_allowed, False, False, unloaded, request)

    @staticmethod
    def _visual(request: ModalitySelectionRequest) -> CommunicationModality:
        return CommunicationModality.TEXT_OVERLAY if request.overlay_enabled else CommunicationModality.TEXT_PANEL

    @staticmethod
    def _gaming_or_fullscreen(request: ModalitySelectionRequest) -> bool:
        return request.is_fullscreen or request.foreground_activity_type is ForegroundActivityType.GAMING or request.runtime_state is RuntimeStateId.GAMING

    def _interrupt_sensitive(self, request: ModalitySelectionRequest) -> bool:
        return self._gaming_or_fullscreen(request) or request.foreground_activity_type in {ForegroundActivityType.MEDIA_PLAYBACK, ForegroundActivityType.PRESENTATION, ForegroundActivityType.PROTECTED_APPLICATION}

    @staticmethod
    def _resource_constrained(request: ModalitySelectionRequest) -> bool:
        return request.resource_pressure in {ResourcePressure.HIGH, ResourcePressure.CRITICAL} or request.runtime_state in _PRESSURED_STATES or request.estimated_tts_cost >= 0.75

    def _preference_safe(self, modality: CommunicationModality, request: ModalitySelectionRequest) -> bool:
        if modality in _SPOKEN and not (request.voice_enabled and request.tts_enabled and not request.text_only_mode):
            return False
        if modality is CommunicationModality.TEXT_OVERLAY and not request.overlay_enabled:
            return False
        if modality is CommunicationModality.NOTIFICATION and not request.accessibility_preferences.allow_notifications:
            return False
        return modality not in {CommunicationModality.ASK_USER, CommunicationModality.SILENT_UNTIL_COMPLETE}

    def _decision(self, modality: CommunicationModality, confidence: DecisionConfidence, reasons: list[str], explanation: str, voice_allowed: bool, visual_required: bool, user_action: bool, unloaded: bool, request: ModalitySelectionRequest, *, override: bool = False, override_reason: str | None = None) -> ModalityDecision:
        fallbacks = [self._visual(request)]
        if request.accessibility_preferences.allow_notifications and modality is not CommunicationModality.NOTIFICATION:
            fallbacks.append(CommunicationModality.NOTIFICATION)
        if voice_allowed and modality not in _SPOKEN and not visual_required:
            fallbacks.append(CommunicationModality.SHORT_VOICE)
        return ModalityDecision(selected_modality=modality, confidence=confidence, reasons=reasons, user_explanation=explanation, voice_output_allowed=voice_allowed, visual_output_required=visual_required, requires_user_action=user_action, keep_voice_models_unloaded=unloaded, suggested_tts_length_limit=ResponseLength.SHORT if modality is CommunicationModality.SHORT_VOICE else ResponseLength.MEDIUM if modality is CommunicationModality.FULL_VOICE else None, overlay_recommended=modality is CommunicationModality.TEXT_OVERLAY, notification_recommended=modality is CommunicationModality.NOTIFICATION, reevaluate_on=["task_completion"] if modality is CommunicationModality.SILENT_UNTIL_COMPLETE else ["capability_or_context_change"], fallback_modalities=list(dict.fromkeys(fallbacks)), overridden_user_preference=override, override_reason=override_reason, metadata={"policy": "communication_modality_selector"})


def select_modality(request: ModalitySelectionRequest) -> ModalityDecision:
    """Convenience wrapper around :class:`CommunicationModalitySelector`."""
    return CommunicationModalitySelector().select(request)
