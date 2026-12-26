# SPDX-License-Identifier: MPL-2.0
from core.adaptive_quality_controller import AdaptiveQualityController
from schemas.quality_profile_schema import AdaptiveQualityProfile, QualityLevel


def test_schema_round_trip_is_json_safe():
    result = AdaptiveQualityController().select_quality(runtime_state="NORMAL", current_time=1000)
    restored = AdaptiveQualityProfile.from_dict(result.to_dict())
    assert restored.to_dict() == result.to_dict()


def test_gaming_reduces_foreground_expensive_capabilities():
    result = AdaptiveQualityController().select_quality(runtime_state="GAMING", hardware_tier="HIGH", admission_decision="RUN_FULL", voice_enabled=True, current_time=1000)
    assert result.capabilities["speech_recognition"].quality_level != QualityLevel.DISABLED
    for name in ("tts", "vision", "browser", "context", "ui_refresh"):
        assert result.capabilities[name].quality_level in {QualityLevel.MINIMAL, QualityLevel.REDUCED, QualityLevel.DISABLED}


def test_pressure_and_text_only_policy():
    controller = AdaptiveQualityController()
    memory = controller.select_quality(runtime_state="MEMORY_PRESSURE", hardware_tier="HIGH", admission_decision="RUN_FULL", current_time=1000)
    assert memory.capabilities["local_llm"].quality_level in {QualityLevel.MINIMAL, QualityLevel.REDUCED}
    assert memory.capabilities["context"].quality_level in {QualityLevel.MINIMAL, QualityLevel.REDUCED}
    text = controller.select_quality(runtime_state="NORMAL", hardware_tier="HIGH", admission_decision="RUN_FULL", current_time=1100, user_overrides={"text_only_mode": True})
    assert text.capabilities["speech_recognition"].quality_level == QualityLevel.DISABLED
    assert text.capabilities["tts"].quality_level == QualityLevel.DISABLED


def test_admission_cap_recovery_and_identical_evaluation():
    controller = AdaptiveQualityController()
    capped = controller.select_quality(runtime_state="NORMAL", hardware_tier="HIGH", admission_decision="RUN_REDUCED", current_time=1000)
    assert all(item.quality_level != QualityLevel.FULL for item in capped.capabilities.values())
    critical = controller.select_quality(runtime_state="CRITICAL", current_time=2000)
    early = controller.select_quality(runtime_state="NORMAL", hardware_tier="HIGH", admission_decision="RUN_FULL", current_time=2001)
    later = controller.select_quality(runtime_state="NORMAL", hardware_tier="HIGH", admission_decision="RUN_FULL", current_time=2031)
    repeated = controller.select_quality(runtime_state="NORMAL", hardware_tier="HIGH", admission_decision="RUN_FULL", current_time=2031)
    assert critical.overall_quality_level == QualityLevel.MINIMAL
    assert early.overall_quality_level == QualityLevel.MINIMAL
    assert later.overall_quality_level == QualityLevel.REDUCED
    assert not any(item.changed for item in repeated.capabilities.values())


def test_identical_effective_input_has_no_false_capability_changes():
    controller = AdaptiveQualityController()
    inputs = {
        "runtime_state": "GAMING",
        "hardware_tier": "HIGH",
        "admission_decision": "RUN_REDUCED",
        "voice_enabled": True,
    }
    first = controller.select_quality(**inputs, current_time=1000.0)
    repeated = controller.select_quality(**inputs, current_time=1010.0)

    assert not any(item.changed for item in repeated.capabilities.values())
    assert {name: (item.quality_level, item.settings) for name, item in first.capabilities.items()} == {
        name: (item.quality_level, item.settings) for name, item in repeated.capabilities.items()
    }


def test_text_only_override_has_explicit_non_recovery_reasons_and_is_stable():
    controller = AdaptiveQualityController()
    inputs = {
        "runtime_state": "NORMAL",
        "hardware_tier": "HIGH",
        "admission_decision": "RUN_FULL",
        "user_overrides": {"text_only_mode": True},
    }
    first = controller.select_quality(**inputs, current_time=1000.0)
    repeated = controller.select_quality(**inputs, current_time=1010.0)

    assert repeated.capabilities["speech_recognition"].quality_level == QualityLevel.DISABLED
    assert repeated.capabilities["tts"].quality_level == QualityLevel.DISABLED
    assert "Text-only mode disables speech recognition." in repeated.capabilities["speech_recognition"].reasons
    assert "Text-only mode disables TTS." in repeated.capabilities["tts"].reasons
    assert not any("recovery" in reason.lower() for reason in repeated.capabilities["speech_recognition"].reasons)
    assert not any("recovery" in reason.lower() for reason in repeated.capabilities["tts"].reasons)
    assert any("Text-only" in reason for reason in repeated.reasons)
    assert not any(item.changed for item in repeated.capabilities.values())
    assert first.capabilities["speech_recognition"].settings == repeated.capabilities["speech_recognition"].settings
