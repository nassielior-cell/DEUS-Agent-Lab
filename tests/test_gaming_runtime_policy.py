# SPDX-License-Identifier: MPL-2.0
from core.adaptive_quality_controller import AdaptiveQualityController
from core.capability_score_engine import CapabilityScoreEngine
from core.gaming_runtime_policy import GamingRuntimePolicy
from core.runtime_orchestrator import RuntimeOrchestrator


TIME = "2026-07-12T00:00:00+00:00"
HARDWARE = {"logical_cores": 8, "total_ram_gb": 16, "dedicated_gpu_present": True, "dedicated_vram_gb": 8, "system_drive_free_percent": 50}


def state(primary, active=None):
    return {"primary_state": primary, "active_states": active or [primary], "confidence": 0.9, "reasons": ["test"], "timestamp": TIME}


def test_idle_policy_does_not_constrain_assistant():
    decision = GamingRuntimePolicy().decide(state("IDLE"))
    assert decision.mode.value == "NORMAL"
    assert not decision.active
    assert decision.maintenance == "ENABLED"


def test_gaming_policy_preserves_interactive_assistance_and_pauses_maintenance():
    policy = GamingRuntimePolicy().decide(state("GAMING"), foreground_activity={"category": "GAME", "fullscreen": True})
    assert policy.active and policy.mode.value == "GAMING"
    assert policy.interactive_assistance == "ENABLED"
    assert policy.maintenance == "PAUSED"
    assert policy.browser == "SERIAL" and policy.vision == "REGION_ONLY"
    assert any("Never inject" in safeguard for safeguard in policy.safeguards)


def test_busy_heavy_foreground_uses_policy_and_updates_existing_components():
    policy = GamingRuntimePolicy().decide(state("BUSY"), foreground_activity={"category": "CREATIVE", "gpu_heavy_hint": True})
    assert policy.mode.value == "HEAVY_FOREGROUND"
    quality = AdaptiveQualityController().select_quality(runtime_state="BUSY", hardware_tier="HIGH", gaming_policy=policy, current_time=1000)
    assert quality.capabilities["vision"].quality_level.value in {"MINIMAL", "DISABLED"}
    score = CapabilityScoreEngine().calculate(hardware_profile=HARDWARE, runtime_state=state("BUSY"), gaming_policy=policy, timestamp=TIME)
    assert score.estimated_safe_background_tasks <= 1
    assert score.recommended_runtime_settings["preferred_model_tier"] == "SMALL"
    idle_score = CapabilityScoreEngine().calculate(hardware_profile=HARDWARE, runtime_state=state("IDLE"), timestamp=TIME)
    assert score.headroom_score < idle_score.headroom_score



def test_recovery_hysteresis_restores_after_stable_observations():
    runtime = GamingRuntimePolicy(stable_recovery_observations=2)
    runtime.decide(state("GPU_PRESSURE"))
    first = runtime.decide(state("NORMAL"))
    restored = runtime.decide(state("NORMAL"))
    assert first.mode.value == "RECOVERY" and first.active
    assert restored.mode.value == "NORMAL" and not restored.active
    plan = RuntimeOrchestrator().create_plan(
        runtime_state=state("GAMING"), resource_budget={"resource_budget_id": "test"}, admission_decision={"decision": "RUN_REDUCED"},
        quality_profile={"profile_id": "test", "overall_quality_level": "REDUCED"}, modality_decision={"selected_modality": "TEXT_PANEL"}, gaming_policy=first,
    )
    # Recovery policy is assistant-only; the plan exposes it as input rather than touching an app.
    assert "gaming_policy" in plan.source_decisions
