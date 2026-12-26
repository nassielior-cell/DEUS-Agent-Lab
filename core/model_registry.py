# SPDX-License-Identifier: MPL-2.0
"""Compatibility import for the one canonical pre-model component registry."""

from core.model_component_registry import ModelComponentRegistry


# Historical callers keep their import without creating a second class or
# state model.  New code should use ModelComponentRegistry directly.
ModelRegistry = ModelComponentRegistry


__all__ = ["ModelComponentRegistry", "ModelRegistry"]
