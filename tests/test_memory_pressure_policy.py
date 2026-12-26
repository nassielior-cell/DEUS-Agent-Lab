# SPDX-License-Identifier: MPL-2.0
from core.memory_pressure_policy import MemoryPressurePolicy, MB
from core.model_lifecycle_manager import ModelLifecycleManager
from core.model_registry import ModelRegistry
from schemas.memory_pressure_schema import MemoryPressureLevel, MemoryProtectionAction
from schemas.model_state_schema import ModelRecord, ModelState


def snapshot(*, available=4096, total=8192, commit=50, vram_free=None, vram_total=None, rss=300):
    return {
        "ram": {"available_bytes": available * MB, "total_bytes": total * MB},
        "commit": {"percent": commit},
        "assistant_process": {"memory_rss_bytes": rss * MB},
        "gpu": {"memory_free_bytes": None if vram_free is None else vram_free * MB,
                "memory_total_bytes": None if vram_total is None else vram_total * MB},
    }


def test_normal_memory_has_no_actions_and_missing_gpu_is_safe():
    decision = MemoryPressurePolicy().evaluate(telemetry_snapshot=snapshot())
    assert decision.level is MemoryPressureLevel.NORMAL
    assert decision.recommended_actions == ()
    assert not decision.metrics.gpu_metrics_available


def test_elevated_memory_reduces_optional_cache():
    decision = MemoryPressurePolicy().evaluate(telemetry_snapshot=snapshot(available=1800))
    assert decision.level is MemoryPressureLevel.ELEVATED
    assert decision.recommended_actions == (MemoryProtectionAction.REDUCE_CACHE,)


def test_high_memory_orders_idle_unload_vision_and_maintenance_actions():
    decision = MemoryPressurePolicy().evaluate(telemetry_snapshot=snapshot(available=900))
    assert decision.level is MemoryPressureLevel.HIGH
    actions = decision.recommended_actions
    assert actions.index(MemoryProtectionAction.STOP_OPTIONAL_MAINTENANCE) < actions.index(MemoryProtectionAction.UNLOAD_IDLE_MODELS)
    assert MemoryProtectionAction.REDUCE_VISION_QUALITY in actions
    assert MemoryProtectionAction.PAUSE_BACKGROUND_TASKS in actions


def test_critical_memory_protects_interactive_work_and_publishes_mode():
    decision = MemoryPressurePolicy().evaluate(telemetry_snapshot=snapshot(available=400, commit=96))
    assert decision.level is MemoryPressureLevel.CRITICAL
    assert MemoryProtectionAction.REJECT_HEAVY_WORKLOADS in decision.recommended_actions
    assert MemoryProtectionAction.SAVE_CHECKPOINTS in decision.recommended_actions
    assert decision.recommended_actions[-1] is MemoryProtectionAction.ENTER_CRITICAL_RUNTIME_MODE


def test_idle_model_eviction_and_active_model_protection():
    models = [
        ModelRecord("expired", "Expired", "fake", "chat", current_state=ModelState.IDLE,
                    last_used="2026-01-01T00:00:00+00:00", warm_timeout_seconds=10),
        ModelRecord("active", "Active", "fake", "chat", current_state=ModelState.ACTIVE,
                    active_reference_count=1, last_used="2026-01-01T00:00:00+00:00"),
    ]
    policy = MemoryPressurePolicy(lifecycle_manager=ModelLifecycleManager(ModelRegistry(models)))
    decision = policy.evaluate(telemetry_snapshot=snapshot(available=900), now="2026-01-01T00:01:00+00:00")
    ids = [item["selected_model_id"] for item in decision.model_evictions]
    assert ids == ["expired"]
    assert "active" not in ids


def test_recovery_is_deterministic():
    policy = MemoryPressurePolicy()
    policy.evaluate(telemetry_snapshot=snapshot(available=400))
    recovered = policy.evaluate(telemetry_snapshot=snapshot(available=4096))
    assert recovered.level is MemoryPressureLevel.NORMAL
    assert recovered.recovered is True


def test_history_trend_can_raise_elevated_pressure():
    old = snapshot(available=4096, rss=300)
    current = snapshot(available=3500, rss=900)
    decision = MemoryPressurePolicy().evaluate(telemetry_snapshot=current, history=[old])
    assert decision.level is MemoryPressureLevel.ELEVATED
