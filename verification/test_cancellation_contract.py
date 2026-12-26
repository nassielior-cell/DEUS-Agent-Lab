# SPDX-License-Identifier: MPL-2.0
"""Focused tests for the passive Task 117 cancellation contracts."""
from __future__ import annotations

import ast
from dataclasses import FrozenInstanceError
from datetime import datetime, timedelta, timezone
import importlib
import json
from pathlib import Path
import sys

import pytest

from schemas.cancellation_contract import (
    AdapterControlResult,
    CANCELLATION_SCHEMA_VERSION,
    CancellationAction,
    CancellationCapability,
    CancellationContractError,
    CancellationCorrelationHint,
    CancellationDiagnosticCode,
    CancellationOwnerScope,
    CancellationRequest,
    CancellationRequestReasonCode,
    CancellationResult,
    CancellationResultReasonCode,
    CancellationScope,
    CancellationSource,
    CancellationState,
    CancellationTarget,
    CancellationTargetSelector,
    CancellationTargetState,
    MAX_DEADLINE_MS,
    MAX_DIAGNOSTIC_CODES,
    MAX_IDENTIFIER_LENGTH,
    MAX_PUBLIC_REFERENCE_LENGTH,
    MAX_RESOLVED_OPERATION_IDS,
    MAX_RETRY_AFTER_MS,
    OperationCapabilities,
    OperationCorrelation,
    SessionKind,
)


NOW = datetime(2026, 7, 14, 9, 0, tzinfo=timezone.utc)
ACCEPTED = NOW + timedelta(milliseconds=1)
ACKNOWLEDGED = NOW + timedelta(milliseconds=2)
FINISHED = NOW + timedelta(milliseconds=3)


def root_correlation(**overrides: object) -> OperationCorrelation:
    values: dict[str, object] = {
        "operation_id": "op_root_1",
        "root_operation_id": "op_root_1",
        "request_id": "request_1",
        "generation": 0,
        "created_at": NOW,
    }
    values.update(overrides)
    return OperationCorrelation(**values)  # type: ignore[arg-type]


def current_target() -> CancellationTarget:
    return CancellationTarget(CancellationTargetSelector.CURRENT_FOREGROUND)


def request(**overrides: object) -> CancellationRequest:
    values: dict[str, object] = {
        "cancellation_request_id": "cancel_request_1",
        "action": CancellationAction.CANCEL,
        "scope": CancellationScope.FOREGROUND_ACTION,
        "target": current_target(),
        "source": CancellationSource.TEXT,
        "requested_at": NOW,
        "reason_code": CancellationRequestReasonCode.USER_REQUESTED,
    }
    values.update(overrides)
    return CancellationRequest(**values)  # type: ignore[arg-type]


def result(**overrides: object) -> CancellationResult:
    values: dict[str, object] = {
        "cancellation_request_id": "cancel_request_1",
        "public_reference": "cancel_ref_1",
        "action": CancellationAction.CANCEL,
        "scope": CancellationScope.TASK,
        "resolved_operation_ids": ("operation_1",),
        "state": CancellationState.CANCELLED,
        "target_state": CancellationTargetState.CANCELLED,
        "signal_delivered": True,
        "target_acknowledged": True,
        "effect_observed": True,
        "requested_at": NOW,
        "accepted_at": ACCEPTED,
        "acknowledged_at": ACKNOWLEDGED,
        "finished_at": FINISHED,
        "reason_code": CancellationResultReasonCode.EFFECT_OBSERVED,
        "diagnostic_codes": (
            CancellationDiagnosticCode.SIGNAL_DELIVERED,
            CancellationDiagnosticCode.EFFECT_OBSERVED,
        ),
    }
    values.update(overrides)
    return CancellationResult(**values)  # type: ignore[arg-type]


def test_exact_required_enum_values() -> None:
    assert [item.value for item in CancellationAction] == [
        "STOP_SPEAKING", "PAUSE", "RESUME", "CANCEL"
    ]
    assert [item.value for item in CancellationScope] == [
        "SPEECH", "FOREGROUND_ACTION", "TASK", "WORKFLOW",
        "BACKGROUND_OPERATION", "ALL_LOCALAGENT_WORK", "SHUTDOWN",
    ]
    assert [item.value for item in CancellationTargetSelector] == [
        "CURRENT_SPEECH", "CURRENT_FOREGROUND", "OPERATION_ID", "TASK_ID",
        "WORKFLOW_ID", "SESSION_ID", "BACKGROUND_NAME", "ALL_LOCALAGENT",
    ]
    assert [item.value for item in CancellationSource] == [
        "TEXT", "VOICE_FINAL", "VOICE_INTERIM", "UI", "API", "SHUTDOWN"
    ]
    assert [item.value for item in CancellationState] == [
        "REQUESTED", "RESOLVING_TARGET", "ACCEPTED", "CANCELLING",
        "PAUSING", "PAUSED", "RESUMING", "CANCELLED",
        "COMPLETED_BEFORE_CANCEL", "UNSUPPORTED", "REJECTED", "TIMED_OUT",
        "FAILED",
    ]
    assert [item.value for item in AdapterControlResult] == [
        "ACCEPTED", "ALREADY_REQUESTED", "ACKNOWLEDGED", "COMPLETED",
        "COMPLETED_BEFORE_REQUEST", "UNSUPPORTED", "REJECTED", "FAILED",
    ]
    assert [item.value for item in SessionKind] == [
        "conversation", "teaching", "guidance", "practice", "other"
    ]
    assert [item.value for item in CancellationOwnerScope] == [
        "LOCALAGENT_ONLY"
    ]


def test_valid_root_and_child_operation_correlations() -> None:
    root = root_correlation()
    child = root_correlation(
        operation_id="op_child_1",
        root_operation_id=root.operation_id,
        parent_operation_id=root.operation_id,
        execution_id="execution_1",
        task_id="task_1",
        workflow_id="workflow_1",
        session_id="session_1",
        session_kind=SessionKind.CONVERSATION,
        plan_id="plan_1",
        step_id="step_1",
        generation=2,
    )
    assert root.root_operation_id == root.operation_id
    assert child.parent_operation_id == root.operation_id
    assert child.root_operation_id == root.operation_id
    assert child.execution_id == "execution_1"


def test_request_id_is_optional_only_for_non_request_correlated_work() -> None:
    correlation = root_correlation(request_id=None)
    assert correlation.request_id is None
    with pytest.raises(CancellationContractError) as caught:
        correlation.validate_for_request()
    assert caught.value.code == "request_id_required"
    assert (
        root_correlation(request_id="control_request_1")
        .validate_for_request()
        .request_id
    )


def test_contracts_are_frozen_and_nested_collections_are_immutable() -> None:
    correlation = root_correlation()
    target = current_target()
    cancellation_request = request(target=target)
    capabilities = OperationCapabilities(can_pause=True)
    cancellation_result = result()
    for value, field, replacement in (
        (correlation, "operation_id", "changed"),
        (target, "value", "changed"),
        (cancellation_request, "action", CancellationAction.PAUSE),
        (capabilities, "can_cancel", True),
        (cancellation_result, "state", CancellationState.FAILED),
    ):
        with pytest.raises(FrozenInstanceError):
            setattr(value, field, replacement)
    assert isinstance(cancellation_result.resolved_operation_ids, tuple)
    assert isinstance(cancellation_result.diagnostic_codes, tuple)


def test_caller_mutation_cannot_change_nested_result_collections() -> None:
    operation_ids = ["operation_b", "operation_a", "operation_a"]
    diagnostics = [
        CancellationDiagnosticCode.SIGNAL_DELIVERED,
        CancellationDiagnosticCode.EFFECT_OBSERVED,
    ]
    value = result(
        resolved_operation_ids=operation_ids,
        diagnostic_codes=diagnostics,
    )
    operation_ids.append("operation_c")
    diagnostics.clear()
    assert value.resolved_operation_ids == ("operation_a", "operation_b")
    assert value.diagnostic_codes == (
        CancellationDiagnosticCode.EFFECT_OBSERVED,
        CancellationDiagnosticCode.SIGNAL_DELIVERED,
    )


def test_serialization_is_deterministic_nested_and_json_natural() -> None:
    hint = CancellationCorrelationHint(
        request_id="request_1", operation_id="operation_1"
    )
    value = request(correlation_hint=hint)
    encoded = value.to_json()
    assert encoded == value.to_json()
    assert json.loads(encoded) == value.to_dict()
    assert value.to_dict()["target"]["selector"] == "CURRENT_FOREGROUND"
    assert value.to_dict()["requested_at"] == NOW.isoformat()
    assert CancellationRequest.from_dict(value.to_dict()).to_dict() == value.to_dict()
    correlation = root_correlation()
    assert OperationCorrelation.from_dict(correlation.to_dict()) == correlation
    cancellation_result = result()
    assert CancellationResult.from_dict(cancellation_result.to_dict()) == cancellation_result


def test_deserialization_never_generates_missing_identity() -> None:
    with pytest.raises(CancellationContractError) as caught:
        OperationCorrelation.from_dict(
            {"root_operation_id": "operation_1", "created_at": NOW.isoformat()}
        )
    assert caught.value.field == "operation_id"
    with pytest.raises(CancellationContractError):
        CancellationRequest.from_dict(
            {
                "schema_version": CANCELLATION_SCHEMA_VERSION,
                "action": "CANCEL",
                "scope": "TASK",
                "target": {"selector": "TASK_ID", "value": "task_1"},
                "source": "TEXT",
                "requested_at": NOW.isoformat(),
                "reason_code": "user_requested",
            }
        )
    missing_version = request().to_dict()
    missing_version.pop("schema_version")
    with pytest.raises(CancellationContractError) as caught_version:
        CancellationRequest.from_dict(missing_version)
    assert caught_version.value.code == "schema_version_required"


@pytest.mark.parametrize(
    "identifier",
    [
        "",
        " leading",
        "line\nbreak",
        "tab\tvalue",
        r"C:\\secret\\file.txt",
        "/tmp/secret",
        "https://example.invalid/secret",
        "powershell -Command Stop-Process",
        "os.system",
        "x" * (MAX_IDENTIFIER_LENGTH + 1),
    ],
)
def test_identifiers_reject_blank_control_path_url_command_and_import_values(
    identifier: str,
) -> None:
    with pytest.raises(CancellationContractError):
        root_correlation(operation_id=identifier)
    rendered = str(
        pytest.raises(
            CancellationContractError,
            lambda: CancellationTarget(
                CancellationTargetSelector.OPERATION_ID, identifier
            ),
        ).value
    )
    if identifier:
        assert identifier not in rendered


def test_step_requires_plan_and_session_fields_are_paired() -> None:
    with pytest.raises(CancellationContractError):
        root_correlation(step_id="step_1")
    with pytest.raises(CancellationContractError):
        root_correlation(session_id="session_1")
    with pytest.raises(CancellationContractError):
        root_correlation(session_kind=SessionKind.TEACHING)


def test_parent_and_root_relationships_are_validated() -> None:
    with pytest.raises(CancellationContractError):
        root_correlation(parent_operation_id="op_root_1")
    with pytest.raises(CancellationContractError):
        root_correlation(root_operation_id="different_root")
    with pytest.raises(CancellationContractError):
        root_correlation(
            operation_id="op_child_1",
            parent_operation_id="op_root_1",
            root_operation_id="op_child_1",
        )


@pytest.mark.parametrize("generation", [True, -1, 1.5, "1"])
def test_generation_rejects_booleans_negative_and_non_integers(
    generation: object,
) -> None:
    with pytest.raises(CancellationContractError):
        root_correlation(generation=generation)
    with pytest.raises(CancellationContractError):
        CancellationTarget(
            CancellationTargetSelector.TASK_ID,
            "task_1",
            expected_generation=generation,  # type: ignore[arg-type]
        )


def test_timestamp_must_be_timezone_aware_utc() -> None:
    with pytest.raises(CancellationContractError):
        root_correlation(created_at=datetime(2026, 7, 14, 9, 0))
    with pytest.raises(CancellationContractError):
        root_correlation(
            created_at=datetime(
                2026, 7, 14, 11, 0, tzinfo=timezone(timedelta(hours=2))
            )
        )


@pytest.mark.parametrize(
    "selector",
    [
        CancellationTargetSelector.OPERATION_ID,
        CancellationTargetSelector.TASK_ID,
        CancellationTargetSelector.WORKFLOW_ID,
        CancellationTargetSelector.BACKGROUND_NAME,
    ],
)
def test_valued_target_selectors_require_a_value(
    selector: CancellationTargetSelector,
) -> None:
    with pytest.raises(CancellationContractError):
        CancellationTarget(selector)
    assert CancellationTarget(selector, "opaque_1").value == "opaque_1"


@pytest.mark.parametrize(
    "selector",
    [
        CancellationTargetSelector.CURRENT_SPEECH,
        CancellationTargetSelector.CURRENT_FOREGROUND,
        CancellationTargetSelector.ALL_LOCALAGENT,
    ],
)
def test_unvalued_target_selectors_reject_a_value(
    selector: CancellationTargetSelector,
) -> None:
    with pytest.raises(CancellationContractError):
        CancellationTarget(
            selector,
            "unexpected",
            include_descendants=selector
            is CancellationTargetSelector.ALL_LOCALAGENT,
        )


def test_session_target_requires_typed_session_kind() -> None:
    with pytest.raises(CancellationContractError):
        CancellationTarget(CancellationTargetSelector.SESSION_ID, "session_1")
    target = CancellationTarget(
        CancellationTargetSelector.SESSION_ID,
        "session_1",
        session_kind=SessionKind.TEACHING,
    )
    assert target.session_kind is SessionKind.TEACHING
    with pytest.raises(CancellationContractError):
        CancellationTarget(
            CancellationTargetSelector.TASK_ID,
            "task_1",
            session_kind=SessionKind.TEACHING,
        )


def test_all_target_requires_descendants_and_speech_cannot_broaden() -> None:
    with pytest.raises(CancellationContractError):
        CancellationTarget(CancellationTargetSelector.ALL_LOCALAGENT)
    all_target = CancellationTarget(
        CancellationTargetSelector.ALL_LOCALAGENT, include_descendants=True
    )
    assert all_target.include_descendants
    with pytest.raises(CancellationContractError):
        CancellationTarget(
            CancellationTargetSelector.CURRENT_SPEECH,
            include_descendants=True,
        )


def test_all_work_requires_confirmation_unless_shutdown_source() -> None:
    all_target = CancellationTarget(
        CancellationTargetSelector.ALL_LOCALAGENT, include_descendants=True
    )
    with pytest.raises(CancellationContractError):
        request(
            scope=CancellationScope.ALL_LOCALAGENT_WORK,
            target=all_target,
        )
    confirmed = request(
        scope=CancellationScope.ALL_LOCALAGENT_WORK,
        target=all_target,
        user_confirmed_broad_scope=True,
    )
    assert confirmed.user_confirmed_broad_scope
    shutdown = request(
        scope=CancellationScope.SHUTDOWN,
        target=all_target,
        source=CancellationSource.SHUTDOWN,
        reason_code=CancellationRequestReasonCode.SHUTDOWN_REQUESTED,
    )
    assert shutdown.source is CancellationSource.SHUTDOWN


def test_shutdown_source_has_narrow_contract_constraints() -> None:
    with pytest.raises(CancellationContractError):
        request(source=CancellationSource.SHUTDOWN)
    all_target = CancellationTarget(
        CancellationTargetSelector.ALL_LOCALAGENT, include_descendants=True
    )
    with pytest.raises(CancellationContractError):
        request(
            action=CancellationAction.PAUSE,
            scope=CancellationScope.SHUTDOWN,
            target=all_target,
            source=CancellationSource.SHUTDOWN,
            reason_code=CancellationRequestReasonCode.SHUTDOWN_REQUESTED,
        )


def test_voice_interim_never_authorizes_broad_cancellation() -> None:
    with pytest.raises(CancellationContractError):
        request(
            scope=CancellationScope.ALL_LOCALAGENT_WORK,
            target=CancellationTarget(
                CancellationTargetSelector.ALL_LOCALAGENT,
                include_descendants=True,
            ),
            source=CancellationSource.VOICE_INTERIM,
            user_confirmed_broad_scope=True,
        )


def test_stop_speaking_requires_speech_scope_and_current_speech_target() -> None:
    valid = request(
        action=CancellationAction.STOP_SPEAKING,
        scope=CancellationScope.SPEECH,
        target=CancellationTarget(CancellationTargetSelector.CURRENT_SPEECH),
        reason_code=CancellationRequestReasonCode.IMMEDIATE_SAFETY_REQUEST,
    )
    assert valid.action is CancellationAction.STOP_SPEAKING
    with pytest.raises(CancellationContractError):
        request(action=CancellationAction.STOP_SPEAKING)
    with pytest.raises(CancellationContractError):
        request(
            action=CancellationAction.STOP_SPEAKING,
            scope=CancellationScope.SPEECH,
            target=CancellationTarget(
                CancellationTargetSelector.OPERATION_ID, "operation_1"
            ),
        )


def test_pause_and_resume_remain_distinct_from_cancel() -> None:
    for action in (CancellationAction.PAUSE, CancellationAction.RESUME):
        value = request(action=action)
        restored = CancellationRequest.from_dict(value.to_dict())
        assert restored.action is action
        assert restored.action is not CancellationAction.CANCEL


@pytest.mark.parametrize("deadline", [True, 0, -1, 1.5, MAX_DEADLINE_MS + 1])
def test_deadline_is_positive_bounded_integer(deadline: object) -> None:
    with pytest.raises(CancellationContractError):
        request(deadline_ms=deadline)
    assert request(deadline_ms=MAX_DEADLINE_MS).deadline_ms == MAX_DEADLINE_MS


def test_capability_defaults_are_conservative_and_independent() -> None:
    defaults = OperationCapabilities()
    assert not any(defaults.to_dict().values())
    speech_only = OperationCapabilities(can_stop_speech=True)
    assert speech_only.can_stop_speech
    assert not speech_only.can_cancel
    pause_only = OperationCapabilities(can_pause=True)
    assert pause_only.can_pause and not pause_only.can_resume
    with pytest.raises(CancellationContractError):
        OperationCapabilities(can_cancel=1)  # type: ignore[arg-type]


def test_cancelled_and_paused_results_require_truthful_observed_effect() -> None:
    for changes in (
        {"effect_observed": False},
        {"target_acknowledged": False, "acknowledged_at": None},
        {"signal_delivered": False},
        {"target_state": CancellationTargetState.ACTIVE},
    ):
        with pytest.raises(CancellationContractError):
            result(**changes)
    paused = result(
        action=CancellationAction.PAUSE,
        state=CancellationState.PAUSED,
        target_state=CancellationTargetState.PAUSED,
    )
    assert paused.effect_observed and paused.target_acknowledged


def test_accepted_result_does_not_mean_stopped() -> None:
    accepted = result(
        state=CancellationState.ACCEPTED,
        target_state=CancellationTargetState.ACTIVE,
        signal_delivered=True,
        target_acknowledged=False,
        effect_observed=False,
        acknowledged_at=None,
        finished_at=None,
        reason_code=CancellationResultReasonCode.SIGNAL_ACCEPTED,
    )
    assert accepted.signal_delivered
    assert not accepted.target_acknowledged
    assert not accepted.effect_observed
    with pytest.raises(CancellationContractError):
        result(
            state=CancellationState.ACCEPTED,
            target_state=CancellationTargetState.ACTIVE,
            finished_at=None,
        )


def test_completed_before_cancel_and_failure_states_cannot_claim_effect() -> None:
    completed = result(
        state=CancellationState.COMPLETED_BEFORE_CANCEL,
        target_state=CancellationTargetState.COMPLETED,
        signal_delivered=False,
        target_acknowledged=False,
        effect_observed=False,
        accepted_at=None,
        acknowledged_at=None,
        reason_code=CancellationResultReasonCode.ALREADY_COMPLETED,
    )
    assert not completed.signal_delivered
    for state, target_state in (
        (CancellationState.UNSUPPORTED, CancellationTargetState.UNSUPPORTED),
        (CancellationState.REJECTED, CancellationTargetState.REJECTED),
        (CancellationState.TIMED_OUT, CancellationTargetState.TIMED_OUT),
        (CancellationState.FAILED, CancellationTargetState.FAILED),
    ):
        changes: dict[str, object] = {
            "state": state,
            "target_state": target_state,
            "effect_observed": True,
        }
        if state is CancellationState.UNSUPPORTED:
            changes["unsupported_capability"] = CancellationCapability.CANCEL
        with pytest.raises(CancellationContractError):
            result(**changes)


def test_unsupported_result_is_explicit_without_optional_module_import() -> None:
    unsupported = result(
        state=CancellationState.UNSUPPORTED,
        target_state=CancellationTargetState.UNSUPPORTED,
        signal_delivered=False,
        target_acknowledged=False,
        effect_observed=False,
        accepted_at=None,
        acknowledged_at=None,
        reason_code=CancellationResultReasonCode.CAPABILITY_UNSUPPORTED,
        unsupported_capability=CancellationCapability.PAUSE,
    )
    assert unsupported.unsupported_capability is CancellationCapability.PAUSE
    with pytest.raises(CancellationContractError):
        result(
            state=CancellationState.UNSUPPORTED,
            target_state=CancellationTargetState.UNSUPPORTED,
            signal_delivered=False,
            target_acknowledged=False,
            effect_observed=False,
            accepted_at=None,
            acknowledged_at=None,
            reason_code=CancellationResultReasonCode.CAPABILITY_UNSUPPORTED,
        )


def test_signal_and_acknowledgement_facts_cannot_contradict() -> None:
    with pytest.raises(CancellationContractError):
        result(signal_delivered=False)
    completed = result(
        state=CancellationState.COMPLETED_BEFORE_CANCEL,
        target_state=CancellationTargetState.COMPLETED,
        signal_delivered=False,
        target_acknowledged=True,
        effect_observed=False,
        accepted_at=None,
        reason_code=CancellationResultReasonCode.ALREADY_COMPLETED,
    )
    assert completed.target_acknowledged


def test_terminal_timestamps_are_required_and_monotonic() -> None:
    with pytest.raises(CancellationContractError):
        result(finished_at=None)
    with pytest.raises(CancellationContractError):
        result(accepted_at=FINISHED, finished_at=ACCEPTED)
    with pytest.raises(CancellationContractError):
        result(target_acknowledged=True, acknowledged_at=None)
    with pytest.raises(CancellationContractError):
        result(target_acknowledged=False, acknowledged_at=ACKNOWLEDGED)


def test_result_ids_and_diagnostics_are_deduplicated_and_sorted() -> None:
    value = result(
        resolved_operation_ids=("operation_z", "operation_a", "operation_z"),
        diagnostic_codes=(
            CancellationDiagnosticCode.SIGNAL_DELIVERED,
            CancellationDiagnosticCode.EFFECT_OBSERVED,
            CancellationDiagnosticCode.SIGNAL_DELIVERED,
        ),
    )
    assert value.resolved_operation_ids == ("operation_a", "operation_z")
    assert value.to_dict()["diagnostic_codes"] == [
        "effect_observed", "signal_delivered"
    ]


def test_collection_string_and_retry_bounds_are_enforced() -> None:
    with pytest.raises(CancellationContractError):
        result(
            resolved_operation_ids=tuple(
                f"operation_{index}" for index in range(MAX_RESOLVED_OPERATION_IDS + 1)
            )
        )
    with pytest.raises(CancellationContractError):
        result(
            diagnostic_codes=tuple(
                CancellationDiagnosticCode.SIGNAL_DELIVERED
                for _ in range(MAX_DIAGNOSTIC_CODES + 1)
            )
        )
    with pytest.raises(CancellationContractError):
        result(public_reference="x" * (MAX_PUBLIC_REFERENCE_LENGTH + 1))
    for value in (True, 0, -1, MAX_RETRY_AFTER_MS + 1):
        with pytest.raises(CancellationContractError):
            result(retry_after_ms=value)


@pytest.mark.parametrize(
    "raw_value",
    [
        "password=do_not_echo",
        r"C:\\private\\secret.txt",
        "https://example.invalid/token",
        "RuntimeError: secret payload",
        "transcript with private words",
        "powershell -Command Stop-Process",
    ],
)
def test_raw_secret_path_url_exception_transcript_and_command_are_rejected(
    raw_value: str,
) -> None:
    with pytest.raises(CancellationContractError) as caught:
        CancellationCorrelationHint(operation_id=raw_value)
    rendered = str(caught.value)
    assert raw_value not in rendered
    assert "do_not_echo" not in rendered
    with pytest.raises(CancellationContractError):
        result(diagnostic_codes=(raw_value,))


def test_unknown_mapping_fields_are_rejected_without_echoing_them() -> None:
    data = request().to_dict()
    malicious_key = "password=do_not_echo"
    data[malicious_key] = "secret"
    with pytest.raises(CancellationContractError) as caught:
        CancellationRequest.from_dict(data)
    assert malicious_key not in str(caught.value)
    assert "secret" not in str(caught.value)
    with pytest.raises(CancellationContractError) as too_large:
        CancellationTarget.from_dict(
            {f"unknown_{index}": index for index in range(20)}
        )
    assert too_large.value.code == "mapping_too_large"


def test_exception_strings_are_typed_bounded_and_privacy_safe() -> None:
    malicious = "https://example.invalid/?token=super_secret"
    with pytest.raises(CancellationContractError) as caught:
        CancellationTarget(CancellationTargetSelector.OPERATION_ID, malicious)
    error = caught.value
    assert error.code == "identifier_format_invalid"
    assert error.error_code == error.code
    assert error.field == "value"
    assert malicious not in str(error)
    assert "super_secret" not in str(error)
    assert "Traceback" not in str(error)




def test_contract_uses_only_standard_library_runtime_imports() -> None:
    module = importlib.import_module("schemas.cancellation_contract")
    source = Path(module.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported_roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_roots.add(node.module.split(".")[0])
    assert imported_roots <= {
        "__future__", "dataclasses", "datetime", "enum", "json", "re", "typing"
    }
    assert not any(
        name in source
        for name in (
            "pydantic", "requests", "subprocess", "threading", "importlib",
            "schemas.task_runtime_contract", "core.", "agents.", "voice.", "ui.",
        )
    )
