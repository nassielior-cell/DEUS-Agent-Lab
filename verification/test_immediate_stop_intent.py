# SPDX-License-Identifier: MPL-2.0
from __future__ import annotations

from dataclasses import FrozenInstanceError
import importlib
import sys

import pytest

from core.immediate_stop_intent import (
    DEDUPLICATION_WINDOW_SECONDS,
    MAX_ANALYZED_TOKENS,
    MAX_DEDUPLICATION_FINGERPRINTS,
    MAX_SOURCE_TEXT_CODEPOINTS,
    ImmediateStopContext,
    StopIntentClassification,
    StopIntentConfidence,
    StopIntentDeduplicator,
    StopIntentSource,
    detect_immediate_stop,
)


def speech_context(**kwargs: object) -> ImmediateStopContext:
    return ImmediateStopContext(StopIntentSource.VOICE_FINAL, assistant_speaking=True, **kwargs)


@pytest.mark.parametrize("text", ["תפסיק לדבר", "תפסיקי לדבר", "אל תדבר", "אל תדברי", "stop talking", "stop speaking", "be quiet"])
def test_exact_speech_commands_require_trusted_speaking_context(text: str) -> None:
    decision = detect_immediate_stop(text, speech_context())
    assert decision.classification is StopIntentClassification.SPEECH_STOP_REQUEST
    assert decision.confidence is StopIntentConfidence.HIGH
    assert decision.should_suppress_manager_routing


@pytest.mark.parametrize("text", ["stop listening", "stop conversation", "end session", "cancel listening"])
def test_exact_english_voice_interaction_commands(text: str) -> None:
    decision = detect_immediate_stop(text, ImmediateStopContext(StopIntentSource.VOICE_FINAL, voice_interaction_active=True))
    assert decision.classification is StopIntentClassification.VOICE_INTERACTION_STOP_REQUEST
    assert decision.confidence is StopIntentConfidence.HIGH
    assert decision.should_suppress_manager_routing


@pytest.mark.parametrize("text", ["stop", "cancel", "never mind", "leave it", "עצור", "די", "חלאס", "תפסיק", "עזוב"])
def test_bare_stop_terms_are_ambiguous(text: str) -> None:
    decision = detect_immediate_stop(text)
    assert decision.classification is StopIntentClassification.AMBIGUOUS_STOP_REQUEST
    assert decision.ambiguous
    assert not decision.should_suppress_manager_routing


@pytest.mark.parametrize("text", ["אל תעצור", "לא לעצור", "אל תפסיק", "אל תבטל", "do not stop", "don't stop", "do not cancel", "don't cancel"])
def test_negations_are_rejected(text: str) -> None:
    assert detect_immediate_stop(text).classification is StopIntentClassification.NO_MATCH


@pytest.mark.parametrize("text", [
    '"stop"', "'cancel'", 'המילה "עצור"', "תסביר מה זה stop bit", "פתח את קובץ cancel.py",
    "כתוב את המילה עצור", "תגיד עצור", "האם אפשר לבטל?", "מה פירוש cancel",
    "stop condition", "cancel button", "stop signal", "stop bit", "cancel.py",
    "how do I stop a process", "say stop", "write the word stop",
])
def test_quoted_explanatory_technical_and_filename_uses_are_rejected(text: str) -> None:
    decision = detect_immediate_stop(text)
    assert decision.classification is StopIntentClassification.NO_MATCH
    assert not decision.should_suppress_manager_routing


@pytest.mark.parametrize("text, expected", [
    ("ע ע עצור", "עצור"), ("די די די", "די"), ("ת ת תפסיק", "תפסיק"),
    ("st stop", "stop"), ("c cancel", "cancel"), ("stop stop", "stop"),
    ("cancel cancel", "cancel"),
])
def test_bounded_stutter_and_adjacent_repetition(text: str, expected: str) -> None:
    assert detect_immediate_stop(text).normalized_token_fingerprint == detect_immediate_stop(expected).normalized_token_fingerprint
    assert detect_immediate_stop(text).classification is StopIntentClassification.AMBIGUOUS_STOP_REQUEST


@pytest.mark.parametrize("text", ["storage stop condition", "candidate cancel button", "תוכנית עצור והמשך"])
def test_nonadjacent_or_unrelated_words_are_not_collapsed(text: str) -> None:
    assert detect_immediate_stop(text).classification is StopIntentClassification.NO_MATCH


def test_interim_voice_never_becomes_broad_cancellation() -> None:
    decision = detect_immediate_stop("cancel", ImmediateStopContext(StopIntentSource.VOICE_INTERIM))
    assert decision.classification is StopIntentClassification.AMBIGUOUS_STOP_REQUEST
    assert not decision.should_suppress_manager_routing


def test_interim_explicit_speech_stop_stays_narrow() -> None:
    decision = detect_immediate_stop("stop talking", ImmediateStopContext(StopIntentSource.VOICE_INTERIM, assistant_speaking=True))
    assert decision.classification is StopIntentClassification.SPEECH_STOP_REQUEST


@pytest.mark.parametrize("text", [
    "cancel current action", "stop current task", "cancel this task",
    "בטל את הפעולה הנוכחית", "תעצור את המשימה", "בטל את המשימה הזאת",
    "  CANCEL   CURRENT ACTION!!!  ", "בטל   את הפעולה הנוכחית!",
])
def test_exact_foreground_cancel_phrases_are_final_input_only(text: str) -> None:
    final = detect_immediate_stop(text, ImmediateStopContext(StopIntentSource.VOICE_FINAL))
    assert final.classification is StopIntentClassification.CANCEL_FOREGROUND
    assert final.should_suppress_manager_routing
    interim = detect_immediate_stop(text, ImmediateStopContext(StopIntentSource.VOICE_INTERIM))
    assert interim.classification is StopIntentClassification.AMBIGUOUS_STOP_REQUEST
    assert not interim.should_suppress_manager_routing


@pytest.mark.parametrize("text", [
    "please cancel current action", "cancel current action now", "cancel current action item",
    "לבטל את הפעולה הנוכחית", "בטל את הפעולה הנוכחית בבקשה",
])
def test_foreground_cancel_substring_traps_do_not_match(text: str) -> None:
    assert detect_immediate_stop(text).classification is StopIntentClassification.NO_IMMEDIATE_ACTION


def test_mixed_and_unknown_language_detection() -> None:
    assert detect_immediate_stop("עצור stop").normalized_language == "mixed"
    assert detect_immediate_stop("1234 !!!").normalized_language == "unknown"


@pytest.mark.parametrize("text, reason", [("", "empty_input"), (" \t\n ", "empty_input"), ("x" * (MAX_SOURCE_TEXT_CODEPOINTS + 1), "input_too_long")])
def test_empty_and_oversized_input(text: str, reason: str) -> None:
    decision = detect_immediate_stop(text)
    assert decision.classification is StopIntentClassification.NO_MATCH
    assert decision.reason_code == reason


@pytest.mark.parametrize("value", [None, 3, b"stop", ["stop"]])
def test_wrong_input_type_is_predictable(value: object) -> None:
    with pytest.raises(TypeError):
        detect_immediate_stop(value)  # type: ignore[arg-type]


def test_input_and_result_are_immutable_and_raw_text_is_not_exposed() -> None:
    context = ImmediateStopContext(StopIntentSource.TEXT)
    decision = detect_immediate_stop("top secret stop", context)
    with pytest.raises(FrozenInstanceError):
        context.assistant_speaking = True  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        decision.reason_code = "changed"  # type: ignore[misc]
    assert "top secret stop" not in repr(decision)
    assert "top secret stop" not in str(decision)
    assert not hasattr(decision, "text")


def test_equivalent_normalization_has_stable_fingerprint_and_meaningful_forms_differ() -> None:
    assert detect_immediate_stop(" STOP! ").normalized_token_fingerprint == detect_immediate_stop("stop").normalized_token_fingerprint
    assert detect_immediate_stop("stop").normalized_token_fingerprint != detect_immediate_stop("cancel").normalized_token_fingerprint


def test_token_bound_is_rejected() -> None:
    text = " ".join(["word"] * (MAX_ANALYZED_TOKENS + 1))
    decision = detect_immediate_stop(text)
    assert decision.reason_code == "token_limit_exceeded"


def test_optional_deduplication_expiry_and_bounded_state() -> None:
    deduplicator = StopIntentDeduplicator()
    context = speech_context(observed_at_monotonic=10.0)
    first = deduplicator.apply(detect_immediate_stop("stop talking", context), context)
    repeated = deduplicator.apply(detect_immediate_stop("stop talking", context), context)
    assert not first.duplicate_suppressed
    assert repeated.duplicate_suppressed
    assert not repeated.should_suppress_manager_routing
    later_context = speech_context(observed_at_monotonic=10.0 + DEDUPLICATION_WINDOW_SECONDS + 0.01)
    later = deduplicator.apply(detect_immediate_stop("stop talking", later_context), later_context)
    assert not later.duplicate_suppressed
    for index in range(MAX_DEDUPLICATION_FINGERPRINTS + 3):
        decision = detect_immediate_stop(f"word{chr(ord('a') + index)}")
        timestamped = ImmediateStopContext(StopIntentSource.TEXT, observed_at_monotonic=20.0 + index)
        deduplicator.apply(decision, timestamped)
    assert deduplicator.retained_count <= MAX_DEDUPLICATION_FINGERPRINTS


def test_missing_timestamp_disables_cross_call_retention() -> None:
    deduplicator = StopIntentDeduplicator()
    context = speech_context()
    first = deduplicator.apply(detect_immediate_stop("stop talking", context), context)
    second = deduplicator.apply(detect_immediate_stop("stop talking", context), context)
    assert not first.duplicate_suppressed
    assert not second.duplicate_suppressed
    assert deduplicator.retained_count == 0


def test_hidden_ui_and_runtime_dependencies_are_absent() -> None:
    before = set(sys.modules)
    module = importlib.import_module("core.immediate_stop_intent")
    assert module.detect_immediate_stop("stop").classification is StopIntentClassification.AMBIGUOUS_STOP_REQUEST
    imported = set(sys.modules) - before
    assert not any(name.startswith(prefix) for name in imported for prefix in ("voice", "ui", "agents", "main"))


def test_module_has_no_operational_dependency_imports() -> None:
    source = open("core/immediate_stop_intent.py", encoding="utf-8").read()
    for forbidden in ("subprocess", "socket", "requests", "threading", "voice.", "agents.", "runtime_event_bus", "agent_registry"):
        assert forbidden not in source


def test_bounded_batch_smoke() -> None:
    samples = ["stop", "cancel", "תפסיק לדבר", "stop listening", "stop condition", "ע ע עצור"] * 100
    decisions = [detect_immediate_stop(sample, speech_context()) for sample in samples]
    assert len(decisions) == len(samples)
    assert all(isinstance(item.classification, StopIntentClassification) for item in decisions)
