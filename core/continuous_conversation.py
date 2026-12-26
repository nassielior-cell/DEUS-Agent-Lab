# SPDX-License-Identifier: MPL-2.0
from __future__ import annotations

import time
import re
from collections import deque
from dataclasses import dataclass, replace
from typing import Callable

from core.immediate_stop_intent import (
    ImmediateStopContext,
    ImmediateStopDecision,
    StopIntentClassification,
    StopIntentSource,
    detect_immediate_stop,
)
import logging

logger = logging.getLogger(__name__)


DEFAULT_CONTINUOUS_CONVERSATION_TIMEOUT_SECONDS = 30 * 60
DEFAULT_PRE_WAKE_RETENTION_SECONDS = 24.0
MAX_PRE_WAKE_UTTERANCES = 8
MAX_PRE_WAKE_CHARACTERS = 4096

_DISMISSAL_PHRASES = {
    "i was not talking to you", "i wasn't talking to you", "not talking to you",
    "that was not for you", "לא דיברתי אליך", "לא דיברתי איתך", "זה לא היה אליך",
}
_WAKE_FILLERS = {"hey", "hi", "hello", "okay", "ok", "please", "תגיד", "היי", "שלום", "בבקשה"}

CONTINUATION_PHRASES = {
    "continue",
    "go on",
    "resume",
    "do the next step",
}

@dataclass(frozen=True)
class ContinuousConversationResult:
    should_process: bool
    session_active: bool
    intent: str
    text: str
    reason: str

    def to_dict(self) -> dict[str, object]:
        return {
            "should_process": self.should_process,
            "session_active": self.session_active,
            "intent": self.intent,
            "text": self.text,
            "reason": self.reason,
        }


@dataclass(frozen=True, slots=True)
class ImmediateStopControlResponse:
    """Bounded, transcript-free result for a suppressed input boundary."""

    handled: bool
    control_intent: str
    classification: str
    confidence: str
    manager_routing_suppressed: bool
    session_stopped: bool
    speech_stop_supported: bool
    speech_stop_confirmed: bool
    reason_code: str
    message: str

    def to_dict(self) -> dict[str, object]:
        return {
            "handled": self.handled,
            "control_intent": self.control_intent,
            "classification": self.classification,
            "confidence": self.confidence,
            "manager_routing_suppressed": self.manager_routing_suppressed,
            "session_stopped": self.session_stopped,
            "speech_stop_supported": self.speech_stop_supported,
            "speech_stop_confirmed": self.speech_stop_confirmed,
            "reason_code": self.reason_code,
            "message": self.message,
        }


@dataclass(frozen=True, slots=True)
class ImmediateStopBoundaryResult:
    decision: ImmediateStopDecision
    should_continue_manager_routing: bool
    control_response: ImmediateStopControlResponse | None


def evaluate_immediate_stop_boundary(
    text: str,
    context: ImmediateStopContext,
) -> ImmediateStopBoundaryResult:
    """Classify one trusted input boundary without performing cancellation."""
    decision = detect_immediate_stop(text, context)
    return immediate_stop_boundary_from_decision(decision)


def immediate_stop_boundary_from_decision(
    decision: ImmediateStopDecision,
) -> ImmediateStopBoundaryResult:
    """Build the legacy Task 113 boundary result from one existing decision."""
    if not isinstance(decision, ImmediateStopDecision):
        raise TypeError("decision must be an ImmediateStopDecision")
    should_continue = not decision.should_suppress_manager_routing
    control_response = None
    if not should_continue:
        message = (
            "Stop request recognized, but live speech interruption is not available in this mode."
            if decision.classification is StopIntentClassification.SPEECH_STOP_REQUEST
            else "Stop request recognized, but no continuous session was stopped."
        )
        control_response = ImmediateStopControlResponse(
            handled=True,
            control_intent=decision.classification.value,
            classification=decision.classification.value,
            confidence=decision.confidence.value,
            manager_routing_suppressed=True,
            session_stopped=False,
            speech_stop_supported=False,
            speech_stop_confirmed=False,
            reason_code=decision.reason_code,
            message=message,
        )
    return ImmediateStopBoundaryResult(decision, should_continue, control_response)


class ContinuousConversationController:
    """Bounded voice attention and follow-up owner; it never stores raw audio."""

    def __init__(
        self,
        timeout_seconds: int = DEFAULT_CONTINUOUS_CONVERSATION_TIMEOUT_SECONDS,
        *,
        clock: Callable[[], float] | None = None,
        require_wake_word: bool = False,
        pre_wake_retention_seconds: float = DEFAULT_PRE_WAKE_RETENTION_SECONDS,
    ) -> None:
        self.timeout_seconds = max(1, int(timeout_seconds))
        self._clock = clock or time.monotonic
        self.require_wake_word = bool(require_wake_word)
        self.pre_wake_retention_seconds = max(1.0, min(60.0, float(pre_wake_retention_seconds)))
        self._active = False
        self._last_activity: float | None = None
        self._capture_authorized = True
        self._pre_wake: deque[tuple[float, str]] = deque(maxlen=MAX_PRE_WAKE_UTTERANCES)
        self._pre_wake_characters = 0
        self._pending_private_context: tuple[str, ...] = ()
        logger.info(
            "CONTINUOUS_CONVERSATION_EVENT loaded "
            f"timeout_seconds={self.timeout_seconds}"
        )

    def start_session(self) -> dict[str, object]:
        self._active = True
        self._last_activity = self._clock()
        logger.info("CONTINUOUS_CONVERSATION_EVENT session_started")
        return self.status()

    def refresh_session(self) -> dict[str, object]:
        if not self._active:
            return self.start_session()
        self._last_activity = self._clock()
        logger.info("CONTINUOUS_CONVERSATION_EVENT session_refreshed")
        return self.status()

    def set_timeout_seconds(self, timeout_seconds: int) -> dict[str, object]:
        """Apply saved active-conversation policy without touching pre-wake retention."""
        if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, int):
            raise TypeError("conversation_timeout_seconds_invalid")
        if not 1 <= timeout_seconds <= 60 * 60:
            raise ValueError("conversation_timeout_seconds_out_of_range")
        self.timeout_seconds = timeout_seconds
        self.has_timed_out()
        return self.status()

    def stop_session(self, reason: str = "stopped") -> dict[str, object]:
        self._active = False
        self._last_activity = None
        logger.info(f"CONTINUOUS_CONVERSATION_EVENT session_stopped reason={reason}")
        return self.status()

    def set_capture_authorization(
        self, *, microphone_enabled: bool, privacy_allowed: bool, local_stt_authorized: bool
    ) -> dict[str, object]:
        allowed = bool(microphone_enabled and privacy_allowed and local_stt_authorized)
        self._capture_authorized = allowed
        if not allowed:
            self._clear_private_context()
            self._active = False
            self._last_activity = None
        return self.status()

    def clear_for_lifecycle(self, reason: str) -> dict[str, object]:
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("conversation_attention_lifecycle_reason_required")
        self._clear_private_context()
        return self.stop_session(reason=reason.strip().lower().replace(" ", "_")[:64])

    def shutdown(self) -> dict[str, object]:
        return self.clear_for_lifecycle("shutdown")

    def on_microphone_disabled(self) -> dict[str, object]:
        return self.set_capture_authorization(
            microphone_enabled=False, privacy_allowed=True, local_stt_authorized=True
        )

    def on_privacy_revoked(self) -> dict[str, object]:
        return self.set_capture_authorization(
            microphone_enabled=True, privacy_allowed=False, local_stt_authorized=True
        )

    def on_profile_switched(self) -> dict[str, object]:
        return self.clear_for_lifecycle("profile_switched")

    def consume_private_context(self) -> tuple[str, ...]:
        """Return the bounded transcript-only wake context once, then erase it."""
        context = self._pending_private_context
        self._pending_private_context = ()
        return context

    def observe_addressee_confidence(
        self, *, directed_to_deus: bool | None, confidence: float
    ) -> dict[str, object]:
        if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
            raise TypeError("addressee_confidence_invalid")
        value = float(confidence)
        if not 0.0 <= value <= 1.0:
            raise ValueError("addressee_confidence_out_of_range")
        if directed_to_deus is False and value >= 0.90:
            return self.clear_for_lifecycle("directed_elsewhere")
        if directed_to_deus is True and value >= 0.90:
            return self.start_session()
        return self.status()

    def is_active(self) -> bool:
        if self.has_timed_out():
            return False
        return self._active

    def has_timed_out(self) -> bool:
        if not self._active or self._last_activity is None:
            return False
        timed_out = self._clock() - self._last_activity >= self.timeout_seconds
        if timed_out:
            self.clear_for_lifecycle("timeout")
            logger.info("CONTINUOUS_CONVERSATION_EVENT session_timeout")
        return timed_out

    def process_utterance(
        self,
        text: str,
        *,
        immediate_decision: ImmediateStopDecision | None = None,
    ) -> dict[str, object]:
        normalized = self._normalize(text)
        if not normalized:
            return ContinuousConversationResult(
                should_process=False,
                session_active=self.is_active(),
                intent="normal",
                text=normalized,
                reason="Empty utterance ignored.",
            ).to_dict()

        if not self._capture_authorized:
            return ContinuousConversationResult(
                should_process=False,
                session_active=False,
                intent="privacy_blocked",
                text="",
                reason="Conversation attention is not authorized.",
            ).to_dict()

        if self.has_timed_out():
            return ContinuousConversationResult(
                should_process=False,
                session_active=False,
                intent="timeout",
                text=normalized,
                reason="Continuous conversation timed out.",
            ).to_dict()

        stop_boundary = (
            immediate_stop_boundary_from_decision(immediate_decision)
            if immediate_decision is not None
            else evaluate_immediate_stop_boundary(
                str(text or ""),
                ImmediateStopContext(
                    source=StopIntentSource.VOICE_FINAL,
                    voice_interaction_active=True,
                ),
            )
        )
        if (
            not stop_boundary.should_continue_manager_routing
            and stop_boundary.decision.classification
            is StopIntentClassification.VOICE_INTERACTION_STOP_REQUEST
        ):
            self.clear_for_lifecycle("stop_phrase")
            logger.info("CONTINUOUS_CONVERSATION_EVENT stop_phrase_detected")
            result = ContinuousConversationResult(
                should_process=False,
                session_active=False,
                intent="stop",
                text="",
                reason="Stop phrase detected.",
            ).to_dict()
            control_response = stop_boundary.control_response
            if control_response is not None:
                result["immediate_stop"] = replace(
                    control_response,
                    session_stopped=True,
                    message="Continuous conversation stopped.",
                ).to_dict()
            return result

        if self._phrase_key(normalized) in _DISMISSAL_PHRASES:
            self._clear_private_context()
            self.stop_session(reason="explicit_dismissal")
            return ContinuousConversationResult(
                should_process=False,
                session_active=False,
                intent="dismissed",
                text="",
                reason="Explicit addressee dismissal accepted.",
            ).to_dict()

        if self.require_wake_word and not self.is_active():
            addressed, command = self._extract_wake_command(normalized)
            if not addressed:
                self._append_pre_wake(normalized)
                return ContinuousConversationResult(
                    should_process=False,
                    session_active=False,
                    intent="wake_required",
                    text="",
                    reason="Wake address was not established.",
                ).to_dict()
            self._pending_private_context = tuple(value for _, value in self._live_pre_wake())
            self._pre_wake.clear()
            self._pre_wake_characters = 0
            self.start_session()
            if not command:
                return ContinuousConversationResult(
                    should_process=False,
                    session_active=True,
                    intent="addressed",
                    text="",
                    reason="Wake address accepted; awaiting a request.",
                ).to_dict()
            normalized = command

        if normalized in CONTINUATION_PHRASES:
            active = self.is_active()
            logger.info(
                "CONTINUOUS_CONVERSATION_EVENT continuation_phrase_detected "
                f"active={active}"
            )
            return ContinuousConversationResult(
                should_process=active,
                session_active=active,
                intent="continue",
                text=normalized,
                reason=(
                    "Continuation phrase accepted."
                    if active
                    else "No active continuous conversation session."
                ),
            ).to_dict()

        active = self.is_active()
        return ContinuousConversationResult(
            should_process=True,
            session_active=active,
            intent="normal",
            text=normalized,
            reason=(
                "Normal utterance accepted within active session."
                if active
                else "Normal utterance accepted as a new voice command."
            ),
        ).to_dict()

    def status(self) -> dict[str, object]:
        self._live_pre_wake()
        return {
            "active": self._active,
            "last_activity": self._last_activity,
            "timeout_seconds": self.timeout_seconds,
            "wake_required": self.require_wake_word,
            "capture_authorized": self._capture_authorized,
            "pre_wake_utterance_count": len(self._pre_wake),
            "pre_wake_character_count": self._pre_wake_characters,
            "private_context_pending_count": len(self._pending_private_context),
        }

    def _append_pre_wake(self, text: str) -> None:
        self._live_pre_wake()
        while self._pre_wake and self._pre_wake_characters + len(text) > MAX_PRE_WAKE_CHARACTERS:
            _, removed = self._pre_wake.popleft()
            self._pre_wake_characters -= len(removed)
        if len(text) > MAX_PRE_WAKE_CHARACTERS:
            text = text[-MAX_PRE_WAKE_CHARACTERS:]
        if len(self._pre_wake) == self._pre_wake.maxlen:
            _, removed = self._pre_wake.popleft()
            self._pre_wake_characters -= len(removed)
        self._pre_wake.append((self._clock(), text))
        self._pre_wake_characters += len(text)

    def _live_pre_wake(self) -> tuple[tuple[float, str], ...]:
        cutoff = self._clock() - self.pre_wake_retention_seconds
        while self._pre_wake and self._pre_wake[0][0] < cutoff:
            _, removed = self._pre_wake.popleft()
            self._pre_wake_characters -= len(removed)
        return tuple(self._pre_wake)

    def _clear_private_context(self) -> None:
        self._pre_wake.clear()
        self._pre_wake_characters = 0
        self._pending_private_context = ()

    @staticmethod
    def _extract_wake_command(text: str) -> tuple[bool, str]:
        tokens = re.findall(r"[\w'-]+", text, flags=re.UNICODE)
        wake_index = next(
            (index for index, token in enumerate(tokens) if token.casefold() == "deus" or token == "דאוס"),
            None,
        )
        if wake_index is None:
            return False, ""
        before = {token.casefold() for token in tokens[:wake_index]}
        if before and not before.issubset(_WAKE_FILLERS):
            return False, ""
        command = " ".join(tokens[wake_index + 1:]).strip()
        return True, command

    @staticmethod
    def _normalize(text: str) -> str:
        return " ".join(str(text or "").strip().lower().split())

    @staticmethod
    def _phrase_key(text: str) -> str:
        return " ".join(re.findall(r"[\w']+", text.casefold(), flags=re.UNICODE))
