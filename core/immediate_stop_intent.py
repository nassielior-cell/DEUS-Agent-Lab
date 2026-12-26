# SPDX-License-Identifier: MPL-2.0
"""Pure, bounded classification of immediate stop intent.

This module deliberately has no operational authority.  It does not import or
call voice, UI, event, task, workflow, manager, or execution components.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum
import hashlib
import math
import re
import unicodedata


MAX_SOURCE_TEXT_CODEPOINTS = 512
MAX_ANALYZED_TOKENS = 16
MAX_DEDUPLICATION_FINGERPRINTS = 8
DEDUPLICATION_WINDOW_SECONDS = 1.0
FINGERPRINT_HEX_LENGTH = 16


class StopIntentClassification(str, Enum):
    NO_IMMEDIATE_ACTION = "no_immediate_action"
    NO_MATCH = "no_immediate_action"
    STOP_SPEAKING = "stop_speaking"
    SPEECH_STOP_REQUEST = "stop_speaking"
    CANCEL_FOREGROUND = "cancel_foreground"
    VOICE_INTERACTION_STOP_REQUEST = "voice_interaction_stop_request"
    AMBIGUOUS_STOP_REQUEST = "ambiguous_stop_request"


class StopIntentConfidence(str, Enum):
    NONE = "none"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class StopIntentSource(str, Enum):
    TEXT = "text"
    VOICE_FINAL = "voice_final"
    VOICE_INTERIM = "voice_interim"


@dataclass(frozen=True, slots=True)
class ImmediateStopContext:
    source: StopIntentSource
    assistant_speaking: bool = False
    voice_interaction_active: bool = False
    foreground_interaction_active: bool = False
    language_hint: str | None = None
    utterance_id: str | None = None
    observed_at_monotonic: float | None = None


@dataclass(frozen=True, slots=True)
class ImmediateStopDecision:
    classification: StopIntentClassification
    confidence: StopIntentConfidence
    should_suppress_manager_routing: bool
    ambiguous: bool
    duplicate_suppressed: bool
    normalized_language: str
    normalized_token_fingerprint: str
    reason_code: str


_TOKEN_RE = re.compile(r"[a-z]+|[֐-׿]+", re.IGNORECASE)
_QUOTES = frozenset(("\"", "'", "׳", "״", "\u2018", "\u2019", "\u201c", "\u201d"))
_HEBREW_NEGATIONS = frozenset({
    "אל תעצור", "לא לעצור", "אל תפסיק", "אל תבטל",
})
_ENGLISH_NEGATIONS = frozenset({"do not stop", "don't stop", "do not cancel", "don't cancel"})

_SPEECH_PHRASES = frozenset({
    "stop talking", "stop speaking", "be quiet",
    "תפסיק לדבר", "תפסיקי לדבר", "אל תדבר", "אל תדברי", "שתוק",
})
_FOREGROUND_CANCEL_PHRASES = frozenset({
    "cancel current action",
    "stop current task",
    "cancel this task",
    "בטל את הפעולה הנוכחית",
    "תעצור את המשימה",
    "בטל את המשימה הזאת",
})
_VOICE_INTERACTION_PHRASES = frozenset({
    "stop listening", "stop conversation", "end session", "cancel listening",
})
_AMBIGUOUS_PHRASES = frozenset({
    "stop", "cancel", "never mind", "leave it",
    "עצור", "די", "חלאס", "תפסיק", "עזוב",
})
_STUTTER_PREFIXES = {
    "stop": frozenset({"st"}),
    "cancel": frozenset({"c"}),
    "עצור": frozenset({"ע"}),
    "תפסיק": frozenset({"ת"}),
}


def detect_immediate_stop(
    text: str,
    context: ImmediateStopContext | None = None,
) -> ImmediateStopDecision:
    """Classify one bounded text input without retaining it or taking action.

    ``should_suppress_manager_routing`` only tells a future input boundary that
    the utterance is sufficiently clear not to route as a normal request.  It
    never means anything was stopped or cancelled.
    """
    if not isinstance(text, str):
        raise TypeError("text must be a str")
    active_context = _validated_context(context)
    if len(text) > MAX_SOURCE_TEXT_CODEPOINTS:
        return _no_match("unknown", "", "input_too_long")
    if not text.strip():
        return _no_match("unknown", "", "empty_input")
    if any(unicodedata.category(character) == "Cc" for character in text):
        return _no_match("unknown", "", "input_contains_control_character")

    normalized = unicodedata.normalize("NFKC", text).casefold()
    if not normalized.strip():
        return _no_match("unknown", "", "empty_input")
    if _contains_quote(normalized):
        return _no_match(_language_for(normalized), "", "quoted_input")

    tokens, exceeded = _bounded_tokens(normalized)
    language = _language_for(normalized)
    if exceeded:
        return _no_match(language, "", "token_limit_exceeded")
    if not tokens:
        return _no_match(language, "", "no_word_tokens")

    phrase = " ".join(tokens)
    fingerprint = _fingerprint(_canonical_tokens(tokens))
    if phrase in _HEBREW_NEGATIONS or phrase in _ENGLISH_NEGATIONS:
        return _no_match(language, fingerprint, "negated_stop_request")

    canonical_tokens = _canonical_tokens(tokens)
    canonical_phrase = " ".join(canonical_tokens)
    fingerprint = _fingerprint(canonical_tokens)
    if canonical_phrase in _SPEECH_PHRASES:
        # Typed and final input are authoritative command boundaries.  Interim
        # speech keeps Task 113's narrower policy and requires trusted proof
        # that assistant playback is active.
        if (
            active_context.source is not StopIntentSource.VOICE_INTERIM
            or active_context.assistant_speaking
        ):
            return ImmediateStopDecision(
                StopIntentClassification.STOP_SPEAKING,
                StopIntentConfidence.HIGH,
                True,
                False,
                False,
                language,
                fingerprint,
                "explicit_speech_stop_with_trusted_speaking_context",
            )
        return _ambiguous(language, fingerprint, "speech_stop_without_trusted_speaking_context")
    if canonical_phrase in _FOREGROUND_CANCEL_PHRASES:
        if active_context.source is StopIntentSource.VOICE_INTERIM:
            return _ambiguous(
                language,
                fingerprint,
                "foreground_cancel_forbidden_from_interim_voice",
            )
        return ImmediateStopDecision(
            StopIntentClassification.CANCEL_FOREGROUND,
            StopIntentConfidence.HIGH,
            True,
            False,
            False,
            language,
            fingerprint,
            "explicit_foreground_cancel_from_final_input",
        )
    if canonical_phrase in _VOICE_INTERACTION_PHRASES:
        if active_context.voice_interaction_active:
            return ImmediateStopDecision(
                StopIntentClassification.VOICE_INTERACTION_STOP_REQUEST,
                StopIntentConfidence.HIGH,
                True,
                False,
                False,
                language,
                fingerprint,
                "explicit_voice_interaction_stop_with_trusted_context",
            )
        return _ambiguous(language, fingerprint, "voice_interaction_stop_without_trusted_context")
    if canonical_phrase in _AMBIGUOUS_PHRASES:
        return _ambiguous(language, fingerprint, "explicit_but_scope_ambiguous_stop_request")
    return _no_match(language, fingerprint, "no_exact_stop_phrase")


class StopIntentDeduplicator:
    """Caller-owned, bounded duplicate suppression for timestamped decisions.

    It retains only fingerprints and monotonic timestamps.  Inputs without an
    injected timestamp are intentionally never retained across calls.
    """

    def __init__(self) -> None:
        self._seen: dict[tuple[str, str], float] = {}

    @property
    def retained_count(self) -> int:
        return len(self._seen)

    def apply(
        self,
        decision: ImmediateStopDecision,
        context: ImmediateStopContext | None,
    ) -> ImmediateStopDecision:
        if not isinstance(decision, ImmediateStopDecision):
            raise TypeError("decision must be an ImmediateStopDecision")
        active_context = _validated_context(context)
        observed_at = active_context.observed_at_monotonic
        if observed_at is None or not decision.normalized_token_fingerprint:
            return decision
        if not isinstance(observed_at, (int, float)) or isinstance(observed_at, bool):
            raise TypeError("observed_at_monotonic must be a finite number or None")
        if not math.isfinite(observed_at):
            raise ValueError("observed_at_monotonic must be finite")

        self._expire(observed_at)
        key = (active_context.source.value, decision.normalized_token_fingerprint)
        previous = self._seen.get(key)
        self._seen[key] = float(observed_at)
        self._trim()
        if previous is not None and 0.0 <= observed_at - previous <= DEDUPLICATION_WINDOW_SECONDS:
            return replace(
                decision,
                should_suppress_manager_routing=False,
                duplicate_suppressed=True,
                reason_code="duplicate_suppressed",
            )
        return decision

    def _expire(self, observed_at: float) -> None:
        expired = [
            key for key, recorded_at in self._seen.items()
            if observed_at - recorded_at > DEDUPLICATION_WINDOW_SECONDS
        ]
        for key in expired:
            del self._seen[key]

    def _trim(self) -> None:
        while len(self._seen) > MAX_DEDUPLICATION_FINGERPRINTS:
            oldest = min(self._seen, key=self._seen.__getitem__)
            del self._seen[oldest]


def _validated_context(context: ImmediateStopContext | None) -> ImmediateStopContext:
    if context is None:
        return ImmediateStopContext(source=StopIntentSource.TEXT)
    if not isinstance(context, ImmediateStopContext):
        raise TypeError("context must be an ImmediateStopContext or None")
    if not isinstance(context.source, StopIntentSource):
        raise ValueError("context.source must be a StopIntentSource")
    for name in ("assistant_speaking", "voice_interaction_active", "foreground_interaction_active"):
        if not isinstance(getattr(context, name), bool):
            raise TypeError(f"context.{name} must be bool")
    return context


def _bounded_tokens(normalized: str) -> tuple[tuple[str, ...], bool]:
    tokens: list[str] = []
    for match in _TOKEN_RE.finditer(normalized):
        tokens.append(match.group(0))
        if len(tokens) > MAX_ANALYZED_TOKENS:
            return (), True
    return tuple(tokens), False


def _canonical_tokens(tokens: tuple[str, ...]) -> tuple[str, ...]:
    collapsed: list[str] = []
    for token in tokens:
        if not collapsed or collapsed[-1] != token:
            collapsed.append(token)
    for command, prefixes in _STUTTER_PREFIXES.items():
        if len(collapsed) >= 2 and collapsed[-1] == command:
            prefix_tokens = collapsed[:-1]
            if prefix_tokens and all(token in prefixes for token in prefix_tokens):
                collapsed = [command]
                break
    return tuple(collapsed)


def _contains_quote(normalized: str) -> bool:
    return any(character in _QUOTES for character in normalized)


def _language_for(normalized: str) -> str:
    has_hebrew = any("֐" <= character <= "׿" for character in normalized)
    has_english = any("a" <= character <= "z" for character in normalized)
    if has_hebrew and has_english:
        return "mixed"
    if has_hebrew:
        return "he"
    if has_english:
        return "en"
    return "unknown"


def _fingerprint(tokens: tuple[str, ...]) -> str:
    if not tokens:
        return ""
    digest = hashlib.blake2s(
        "\x1f".join(tokens).encode("utf-8"),
        digest_size=FINGERPRINT_HEX_LENGTH // 2,
        person=b"stopint1",
    ).hexdigest()
    return digest


def _no_match(language: str, fingerprint: str, reason_code: str) -> ImmediateStopDecision:
    return ImmediateStopDecision(
        StopIntentClassification.NO_MATCH,
        StopIntentConfidence.NONE,
        False,
        False,
        False,
        language,
        fingerprint,
        reason_code,
    )


def _ambiguous(language: str, fingerprint: str, reason_code: str) -> ImmediateStopDecision:
    return ImmediateStopDecision(
        StopIntentClassification.AMBIGUOUS_STOP_REQUEST,
        StopIntentConfidence.MEDIUM,
        False,
        True,
        False,
        language,
        fingerprint,
        reason_code,
    )
