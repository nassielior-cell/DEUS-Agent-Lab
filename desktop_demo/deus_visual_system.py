# SPDX-License-Identifier: MPL-2.0
"""Shared Deus product visual vocabulary for LocalAgent-owned surfaces.

The module is deliberately presentation-only: it maps already-authoritative
state to immutable tokens and never samples telemetry, decides permissions, or
owns task/safety state.  Tk, layered-window and guidance renderers consume the
same vocabulary without importing one another.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import Mapping


DEUS_VISUAL_SYSTEM_VERSION = "1.0"


class DeusDensity(str, Enum):
    COMFORTABLE = "COMFORTABLE"
    COMPACT = "COMPACT"


class DeusMotionPreference(str, Enum):
    NORMAL = "NORMAL"
    REDUCED = "REDUCED"


class DeusVisualState(str, Enum):
    DEFAULT = "DEFAULT"
    HOVER = "HOVER"
    PRESSED = "PRESSED"
    FOCUS = "FOCUS"
    DISABLED = "DISABLED"
    SELECTED = "SELECTED"
    SUCCESS = "SUCCESS"
    WARNING = "WARNING"
    ERROR = "ERROR"
    ACTIVE_WORK = "ACTIVE_WORK"
    WAITING = "WAITING"
    BLOCKED = "BLOCKED"


@dataclass(frozen=True, slots=True)
class TypographyTokens:
    family_ui: str = "Segoe UI Variable"
    family_fallback: str = "Segoe UI"
    family_mono: str = "Cascadia Mono"
    display: int = 28
    title: int = 20
    section: int = 13
    body: int = 10
    label: int = 9
    caption: int = 8
    line_height: float = 1.45


@dataclass(frozen=True, slots=True)
class SpacingTokens:
    xxs: int = 4
    xs: int = 8
    sm: int = 12
    md: int = 16
    lg: int = 24
    xl: int = 32
    xxl: int = 48
    page_padding: int = 28
    card_padding: int = 18
    control_height: int = 36


@dataclass(frozen=True, slots=True)
class RadiusTokens:
    small: int = 8
    medium: int = 14
    large: int = 20
    pill: int = 999


@dataclass(frozen=True, slots=True)
class DepthTokens:
    border_width: int = 1
    focus_width: int = 2
    glow_width: int = 5
    panel_shadow_offset: int = 8
    overlay_opacity: float = 0.96
    passive_opacity: float = 0.88
    disabled_opacity: float = 0.48
    safe_backdrop: str = "OPAQUE_COMPOSITED_SURFACE"


@dataclass(frozen=True, slots=True)
class MotionTokens:
    instant_ms: int = 0
    quick_ms: int = 120
    standard_ms: int = 220
    deliberate_ms: int = 420
    long_travel_max_ms: int = 1150
    idle_frame_ms: int = 100
    active_frame_ms: int = 16
    easing: str = "QUINTIC_EASE_IN_OUT"
    reduced_motion_crossfade_ms: int = 80


@dataclass(frozen=True, slots=True)
class BidiTokens:
    automatic_direction: bool = True
    rtl_scripts: str = "Hebrew/Arabic"
    mixed_script_policy: str = "PARAGRAPH_DIRECTION_WITH_BIDI_RUNS"
    numeric_direction: str = "LTR_INSIDE_RTL"


@dataclass(frozen=True, slots=True)
class DpiTokens:
    coordinate_space: str = "PHYSICAL_PIXELS_AT_NATIVE_BOUNDARY"
    logical_baseline_dpi: int = 96
    minimum_scale: float = 1.0
    maximum_scale: float = 4.0
    rounding: str = "HALF_AWAY_FROM_ZERO_AT_NATIVE_BOUNDARY"


PALETTE: Mapping[str, str] = MappingProxyType({
    "window": "#07111F",
    "sidebar": "#0A1627",
    "surface": "#0E1C30",
    "surface_raised": "#132641",
    "surface_interactive": "#183253",
    "surface_hover": "#21446E",
    "surface_pressed": "#102A49",
    "border": "#294664",
    "border_soft": "#1C354F",
    "text": "#F3FAFF",
    "text_secondary": "#B4C9D9",
    "text_tertiary": "#7895A9",
    "accent": "#42E8E0",
    "accent_bright": "#8AFFF4",
    "accent_deep": "#087E91",
    "focus": "#7CB7FF",
    "success": "#47D6A3",
    "warning": "#F3BA63",
    "error": "#FF7185",
    "working": "#58A8FF",
    "waiting": "#B69BFF",
    "blocked": "#FF9D62",
    "controlled_action": "#36E4B8",
    "transparent_key": "#FF00FE",
    "guidance_panel": "#0B1B2FEF",
    "guidance_target": "#68F5E7",
    "guidance_halo": "#06111E",
    "graph_grid": "#24415C",
})


STATE_COLORS: Mapping[str, str] = MappingProxyType({
    "IDLE": PALETTE["accent"],
    "WORKING": PALETTE["working"],
    "ACTIVE_WORK": PALETTE["working"],
    "WAITING": PALETTE["waiting"],
    "WAITING_FOR_USER": PALETTE["waiting"],
    "PAUSED": PALETTE["warning"],
    "BLOCKED": PALETTE["blocked"],
    "ERROR": PALETTE["error"],
    "ERROR_RECOVERABLE": PALETTE["error"],
    "ERROR_BLOCKED": PALETTE["error"],
    "CONTROLLED_ACTION": PALETTE["controlled_action"],
    "STOPPED": PALETTE["error"],
    "DEGRADED_RESOURCE_MODE": PALETTE["warning"],
})


TYPOGRAPHY = TypographyTokens()
SPACING = SpacingTokens()
RADII = RadiusTokens()
DEPTH = DepthTokens()
MOTION = MotionTokens()
BIDI = BidiTokens()
DPI = DpiTokens()


def state_color(state: str) -> str:
    """Map a truthful supplied state to color without inventing state."""
    return STATE_COLORS.get(str(state).strip().upper(), PALETTE["accent"])


def scale_px(value: int | float, dpi: int | float) -> int:
    """Scale a visual token; physical placement remains an external owner."""
    numeric_dpi = min(384.0, max(96.0, float(dpi)))
    return max(1, int(float(value) * numeric_dpi / DPI.logical_baseline_dpi + 0.5))


def tk_font(size: int, *, weight: str = "normal", family: str | None = None) -> tuple[str, int, str]:
    return (family or TYPOGRAPHY.family_fallback, int(size), weight)


def public_contract() -> dict[str, object]:
    """Bounded serializable contract for tests, docs and render adapters."""
    return {
        "version": DEUS_VISUAL_SYSTEM_VERSION,
        "typography": TYPOGRAPHY,
        "spacing": SPACING,
        "radii": RADII,
        "depth": DEPTH,
        "motion": MOTION,
        "bidi": BIDI,
        "dpi": DPI,
        "palette": dict(PALETTE),
        "states": dict(STATE_COLORS),
        "icons": "ROUNDED_STROKE_ORIGINAL_DEUS_GLYPHS_NO_EMOJI_DEPENDENCY",
        "cards_panels": "RAISED_SURFACE_SOFT_BORDER_CONSISTENT_PADDING",
        "graphs_telemetry": "TRUTH_ONLY_LABELED_SCOPE_FRESHNESS_MISSING_NOT_ZERO",
    }


__all__ = [
    "BIDI", "DEPTH", "DEUS_VISUAL_SYSTEM_VERSION", "DPI", "MOTION", "PALETTE",
    "RADII", "SPACING", "STATE_COLORS", "TYPOGRAPHY", "BidiTokens", "DepthTokens",
    "DeusDensity", "DeusMotionPreference", "DeusVisualState", "DpiTokens", "MotionTokens",
    "RadiusTokens", "SpacingTokens", "TypographyTokens", "public_contract", "scale_px",
    "state_color", "tk_font",
]
