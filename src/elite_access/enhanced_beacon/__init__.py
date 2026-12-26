"""Enhanced 3D Beacon package: unified collider soundscape, predictive avoidance flow, and turn countdown."""
from __future__ import annotations

from .geometry import (
    THERMAL_ESCAPE_ENTER_HEAT_PCT,
    THERMAL_ESCAPE_EXIT_HEAT_PCT,
    build_arrival_auto_target,
    evaluate_arrival_auto_target_suppression,
    is_self_targeted_star,
    min_angle_on_arc_deg,
    project_outside_cone,
    slew_unit_vec,
    suppress_compass_snapshot,
    update_thermal_escape_latch,
)
from .models import (
    ASSETS_DIR,
    COLLIDER_MAX_GAIN,
    ColliderPoint,
    GuidedBeaconSolution,
    IMPACT_COOLDOWN_S,
    IMPACT_MAX_GAIN,
    MAX_COLLIDER_EMITTERS,
    MIN_BEACON_DUCK_SCALE,
    PATH_CLEAR_CHIME_GAIN,
    SOUNDSCAPE_RADIUS,
    STALE_COLLIDER_TIMEOUT_NS,
    _angles_from_unit_vec,
    _clone_compass_snapshot,
    _cross3,
    _dot3,
    _norm3,
    parse_speed_lookahead_scale,
    ship_angular_speed_deg_s,
    ship_local_linear_velocity,
)
from .router import EnhancedBeaconRouter
from .soundscape import (
    ColliderSoundscapeEngine,
    SynthizerSoundscapeBackend,
    load_soundscape_wav_bytes,
)
from .speech import (
    TurnCountdownMonitor,
    format_turn_directive,
)

__all__ = [
    'ASSETS_DIR',
    'COLLIDER_MAX_GAIN',
    'ColliderPoint',
    'ColliderSoundscapeEngine',
    'EnhancedBeaconRouter',
    'GuidedBeaconSolution',
    'IMPACT_COOLDOWN_S',
    'IMPACT_MAX_GAIN',
    'MAX_COLLIDER_EMITTERS',
    'MIN_BEACON_DUCK_SCALE',
    'PATH_CLEAR_CHIME_GAIN',
    'SOUNDSCAPE_RADIUS',
    'STALE_COLLIDER_TIMEOUT_NS',
    'SynthizerSoundscapeBackend',
    'THERMAL_ESCAPE_ENTER_HEAT_PCT',
    'THERMAL_ESCAPE_EXIT_HEAT_PCT',
    'TurnCountdownMonitor',
    'build_arrival_auto_target',
    'evaluate_arrival_auto_target_suppression',
    'format_turn_directive',
    'is_self_targeted_star',
    'load_soundscape_wav_bytes',
    'min_angle_on_arc_deg',
    'parse_speed_lookahead_scale',
    'project_outside_cone',
    'ship_angular_speed_deg_s',
    'ship_local_linear_velocity',
    'slew_unit_vec',
    'suppress_compass_snapshot',
    'update_thermal_escape_latch',
]
