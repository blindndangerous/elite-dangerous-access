"""Stop the canister the player is scooping from counting as an obstacle.

The game's collision sensor reports the targeted canister like any other object, so a good
approach used to raise "Obstacle ahead" and turn the beacon away from the canister. A reading
is dropped only when it fits the canister. Anything else still counts as an obstacle.
"""
from __future__ import annotations

import dataclasses
import math
import re
from typing import Any

from .flight_monitor import parse_normal_space_distance_km, parse_normal_space_speed_ms

# Proximity readings carry no position. On recorded passes they began 25 to 113 m from the canister.
PROXIMITY_ONLY_MAX_M = 120.0
DISTANCE_TOLERANCE_M = 25.0
DISTANCE_TOLERANCE_RATIO = 0.25
MAX_ANGLE_DEG = 25.0
# The sensor can keep reporting the canister for about a second after it is collected.
COLLECTED_GRACE_S = 3.0
# With the canister ahead and this close, its direction swings too fast between readings to compare.
ANGLE_IGNORED_BELOW_M = 30.0
# Impact distances read a little short of the canister's, so anything well beyond it is something else.
CLOSE_BEYOND_M = 10.0
# Readings arrive many times a second. An older one says nothing about where the canister is now.
REFERENCE_MAX_AGE_S = 1.5
# The cockpit's alarm can come or go a little before the sensor's reading does.
ALARM_AHEAD_OF_SENSOR_S = 1.0
_ALARM_TEXT = re.compile(r'(?:prox(?:imity)?|impact|warning|alert|danger|[\s:!.\-])+', re.IGNORECASE)
_PROX_ONLY_TEXT = re.compile(r'(?:prox(?:imity)?|warning|alert|danger|[\s:>!.\-])+', re.IGNORECASE)
_ALARM_TEXT_FIELDS = ('alarm_text', 'flight_alarm_text', 'generic_message', 'middle_notification', 'right_notification')
# Collector limpets delivering to the cargo hatch or trailing underneath the hull in formation
# trip proximity-only alarms while hovering or cruising safely between asteroids.
COLLECTOR_LIMPET_HOVER_MAX_SPEED_MPS = 15.0
COLLECTOR_LIMPET_MAX_SPEED_MPS = COLLECTOR_LIMPET_HOVER_MAX_SPEED_MPS
COLLECTOR_LIMPET_CRUISE_MAX_SPEED_MPS = 160.0
COLLECTOR_LIMPET_HOVER_MIN_SURFACE_M = 10.0
COLLECTOR_LIMPET_CRUISE_MIN_SURFACE_M = 60.0
COLLECTOR_LIMPET_MIN_ASTEROID_SURFACE_M = COLLECTOR_LIMPET_CRUISE_MIN_SURFACE_M
COLLECTOR_CONTEXT_MAX_AGE_S = 6.0


def fresh_scoop_reference(stored: tuple[Any, float] | None, now: float) -> Any:
    """The reading in a stored ``(reading, time)`` pair, or None once it is too old to use."""
    return stored[0] if stored is not None and now - stored[1] <= REFERENCE_MAX_AGE_S else None


def is_scoop_reading(compass_snap: Any) -> bool:
    """Whether a compass reading is about a canister on the cargo scoop panel."""
    return getattr(compass_snap, 'source', None) == 'cargo_scoop'


def _is_proximity_only(collision_snap: Any) -> bool:
    """A "something is near" reading. An impact warning is never one, even without a distance."""
    return not getattr(collision_snap, 'impact_state', 0) and getattr(collision_snap, 'impact_distance_m', None) is None


def _canister_direction(compass_snap: Any) -> Any:
    """Real direction (right, forward, up). Readings from the scoop panel use a doubled scale."""
    if getattr(compass_snap, 'scoop_path_error', None) is None:
        return getattr(compass_snap, 'vector', None)
    from native.hubs.scaleform import cargo_scoop_true_deg

    return (
        math.tan(math.radians(cargo_scoop_true_deg(compass_snap.azimuth_deg))), 1.0,
        math.tan(math.radians(cargo_scoop_true_deg(compass_snap.elevation_deg))),
    )


def scoop_target_distance_m(compass_snap: Any) -> float | None:
    """Distance to the canister on the cargo scoop panel, or None when none is being scooped."""
    if not is_scoop_reading(compass_snap) or not getattr(compass_snap, 'active', False):
        return None
    km = parse_normal_space_distance_km(getattr(compass_snap, 'target_distance', None))
    return None if km is None else km * 1000.0


def _angle_deg(impact_ruf: Any, compass_vector: Any) -> float | None:
    """Angle between an impact point (right, up, forward) and a compass vector (right, forward, up)."""
    try:
        right, up, forward = (float(v) for v in impact_ruf)
        a = (right, forward, up)
        b = tuple(float(v) for v in compass_vector)
        size = math.sqrt(sum(v * v for v in a)) * math.sqrt(sum(v * v for v in b))
        if len(b) != 3 or not math.isfinite(size) or size <= 1e-6:
            return None
        return math.degrees(math.acos(max(-1.0, min(1.0, sum(x * y for x, y in zip(a, b)) / size))))
    except (TypeError, ValueError):
        return None


def is_scoop_target(collision_snap: Any, compass_snap: Any) -> bool:
    """Whether a collision reading fits the canister being scooped."""
    target_m = scoop_target_distance_m(compass_snap)
    if collision_snap is None or target_m is None:
        return False
    impact_m = getattr(collision_snap, 'impact_distance_m', None)
    if isinstance(impact_m, bool) or not isinstance(impact_m, (int, float)) or not math.isfinite(impact_m):
        return _is_proximity_only(collision_snap) and target_m <= PROXIMITY_ONLY_MAX_M
    if abs(impact_m - target_m) > max(DISTANCE_TOLERANCE_M, target_m * DISTANCE_TOLERANCE_RATIO):
        return False
    impact_ruf = getattr(collision_snap, 'impact_local_ruf', None)
    if (
        target_m <= ANGLE_IGNORED_BELOW_M
        and getattr(compass_snap, 'in_front', False)
        and impact_ruf is not None
        and impact_m <= target_m + CLOSE_BEYOND_M
    ):
        return True
    angle = _angle_deg(impact_ruf, _canister_direction(compass_snap))
    return angle is not None and angle <= MAX_ANGLE_DEG


class ScoopTargetFilter:
    """Clear collision readings that are only the canister being scooped."""

    def __init__(self) -> None:
        self._close_match_at = float('-inf')

    def apply(self, collision_snap: Any, compass_snap: Any, now: float) -> Any:
        """Return the reading unchanged, or cleared when it is the canister or was a moment ago."""
        if not dataclasses.is_dataclass(collision_snap):
            return collision_snap
        target_m = scoop_target_distance_m(compass_snap)
        close = target_m is not None and target_m <= PROXIMITY_ONLY_MAX_M
        if _is_proximity_only(collision_snap) and not getattr(collision_snap, 'proximity_state', 0):
            # Nothing is reported. Only remember that a canister was close.
            if close:
                self._close_match_at = now
            return collision_snap
        if is_scoop_target(collision_snap, compass_snap):
            if close:
                self._close_match_at = now
        elif not (
            target_m is None
            and now - self._close_match_at <= COLLECTED_GRACE_S
            and _is_proximity_only(collision_snap)
        ):
            return collision_snap
        return dataclasses.replace(
            collision_snap, impact_state=0, proximity_state=0, impact_distance_m=None, impact_local_ruf=None,
            escape_local_ruf=None, escape_direction_code=None,
        )


def _is_collision_alarm(text: Any) -> bool:
    """Whether a cockpit text is only about proximity or impact, such as 'PROX IMPACT'."""
    return bool(isinstance(text, str) and re.search('prox|impact', text, re.IGNORECASE) and _ALARM_TEXT.fullmatch(text.strip()))


class ScoopAlarmFilter:
    """Suppress cockpit proximity/impact alarms explained by the canister being scooped."""

    def __init__(self) -> None:
        self._canister = ScoopTargetFilter()
        self._near_at = self._ahead_since = float('-inf')

    def apply(self, alarms: Any, collision_snap: Any, compass_snap: Any, now: float) -> Any:
        """Return ship computer snapshot without alarms explained by the targeted canister."""
        if not dataclasses.is_dataclass(alarms) or not dataclasses.is_dataclass(collision_snap):
            return alarms
        texts = [f for f in _ALARM_TEXT_FIELDS if _is_collision_alarm(getattr(alarms, f, None))]
        logged = getattr(alarms, 'new_log_entries', None) or ()
        other_logged = tuple(e for e in logged if not _is_collision_alarm(e))
        raised = bool(texts or getattr(alarms, 'proximity_alarm_state', 0) or len(other_logged) != len(logged))
        target_m = scoop_target_distance_m(compass_snap)
        explained = self._canister.apply(collision_snap, compass_snap, now) is not collision_snap
        if explained or (target_m is not None and target_m <= PROXIMITY_ONLY_MAX_M):
            self._near_at = now
        silent = _is_proximity_only(collision_snap) and not getattr(collision_snap, 'proximity_state', 0)
        if not (raised and silent):
            self._ahead_since = now
        elif now - self._near_at <= COLLECTED_GRACE_S:
            explained = now - self._ahead_since <= ALARM_AHEAD_OF_SENSOR_S
        if not raised or not explained:
            return alarms
        changes: dict[str, Any] = dict.fromkeys(texts)
        if getattr(alarms, 'proximity_alarm_state', 0):
            changes['proximity_alarm_state'] = 0
        if len(other_logged) != len(logged):
            changes['new_log_entries'] = other_logged
        return dataclasses.replace(alarms, **changes)


def _is_proximity_only_alarm(text: Any) -> bool:
    """Whether a cockpit text is purely a proximity warning (never impact or status logs)."""
    if not isinstance(text, str):
        return False
    stripped = text.strip()
    if not stripped or re.search('impact', stripped, re.IGNORECASE):
        return False
    return bool(re.search(r'\bprox(?:imity)?\b', stripped, re.IGNORECASE) and _PROX_ONLY_TEXT.fullmatch(stripped))


def _has_impact_alarm(alarms: Any) -> bool:
    """Whether a ship computer snapshot carries any IMPACT warning in fields or logs."""
    for field in _ALARM_TEXT_FIELDS:
        val = getattr(alarms, field, None)
        if isinstance(val, str) and 'impact' in val.casefold():
            return True
    for entry in getattr(alarms, 'new_log_entries', None) or ():
        if isinstance(entry, str) and 'impact' in entry.casefold():
            return True
    return False


def _finite_speed_mps(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    val = float(value)
    return abs(val) if math.isfinite(val) else None


def _extract_collector_context(
    ship_snap: Any,
    universe_snap: Any,
    *,
    fallback_speed_text: str | None = None,
    now_mono: float | None = None,
) -> tuple[int, float | None, bool | None, float | None]:
    """Return ``(active_collectors, speed_mps, in_planetary_ring, nearest_surface_m)``."""
    active_collectors = 0
    ship_speed: float | None = None
    if ship_snap is not None:
        ship_ts = float(getattr(ship_snap, 'captured_mono', 0.0) or 0.0)
        ship_fresh = now_mono is None or ship_ts <= 0.0 or (now_mono - ship_ts) <= COLLECTOR_CONTEXT_MAX_AGE_S
        if ship_fresh:
            mining = getattr(ship_snap, 'mining', None)
            raw_active = getattr(mining, 'active_collectors', 0) if mining is not None else 0
            if isinstance(raw_active, int) and not isinstance(raw_active, bool):
                active_collectors = max(0, raw_active)
            # Prefer EngineSystem local speed over ShipPhysicsView orbital-frame velocity when available
            # (when parked in a belt cluster, engine.speed_m_s is 0.0 while physics can report belt orbital speed).
            engine = getattr(ship_snap, 'engine', None)
            eng_speed = _finite_speed_mps(getattr(engine, 'speed_m_s', None)) if engine is not None else None
            ship_speed = eng_speed if eng_speed is not None else _finite_speed_mps(getattr(ship_snap, 'best_speed_m_s', None))

    hud_speed: float | None = None
    if isinstance(fallback_speed_text, str) and fallback_speed_text.strip():
        hud_speed = _finite_speed_mps(parse_normal_space_speed_ms(fallback_speed_text.replace(',', '').strip()))
    if ship_speed is not None and hud_speed is not None:
        # Use the higher of native physics and live HUD speed so sudden acceleration never stays suppressed.
        speed_mps: float | None = max(ship_speed, hud_speed)
    else:
        speed_mps = ship_speed if ship_speed is not None else hud_speed

    in_ring: bool | None = None
    nearest_surface_m: float | None = None
    if universe_snap is not None:
        uni_ts = float(
            getattr(universe_snap, 'local_captured_mono', 0.0)
            or getattr(universe_snap, 'captured_mono', 0.0)
            or 0.0
        )
        uni_fresh = now_mono is None or uni_ts <= 0.0 or (now_mono - uni_ts) <= COLLECTOR_CONTEXT_MAX_AGE_S
        loc = getattr(universe_snap, 'local', None) if uni_fresh else None
        if loc is not None:
            in_ring = bool(getattr(loc, 'in_planetary_ring', False))
            raw_surf = getattr(loc, 'nearest_surface_m', None)
            if not isinstance(raw_surf, bool) and isinstance(raw_surf, (int, float)) and math.isfinite(float(raw_surf)):
                nearest_surface_m = float(raw_surf)

    return active_collectors, speed_mps, in_ring, nearest_surface_m


def is_collector_limpet_proximity(
    collision_snap: Any,
    *,
    scoop_open: bool,
    active_collectors: int,
    speed_mps: float | None,
    in_planetary_ring: bool | None,
    nearest_asteroid_surface_m: float | None,
) -> bool:
    """Whether a proximity-only reading is explained by active collector limpets near the hull."""
    if collision_snap is None or not _is_proximity_only(collision_snap):
        return False
    if isinstance(active_collectors, bool) or not isinstance(active_collectors, int) or active_collectors <= 0:
        return False
    spd = _finite_speed_mps(speed_mps)
    if spd is None:
        return False
    if in_planetary_ring is None:
        return False
    if in_planetary_ring:
        if (
            isinstance(nearest_asteroid_surface_m, bool)
            or not isinstance(nearest_asteroid_surface_m, (int, float))
            or not math.isfinite(float(nearest_asteroid_surface_m))
        ):
            return False
        surf_m = float(nearest_asteroid_surface_m)
        if spd <= COLLECTOR_LIMPET_HOVER_MAX_SPEED_MPS:
            return surf_m >= COLLECTOR_LIMPET_HOVER_MIN_SURFACE_M
        if spd <= COLLECTOR_LIMPET_CRUISE_MAX_SPEED_MPS:
            return surf_m >= COLLECTOR_LIMPET_CRUISE_MIN_SURFACE_M
        return False
    return bool(scoop_open and spd <= COLLECTOR_LIMPET_HOVER_MAX_SPEED_MPS)


def filter_collector_limpet_collision(
    collision_snap: Any,
    *,
    scoop_open: bool,
    ship_snap: Any,
    universe_snap: Any,
    fallback_speed_text: str | None = None,
    now_mono: float | None = None,
) -> Any:
    """Clear proximity_state caused by collector limpet deliveries while hovering safely."""
    if not dataclasses.is_dataclass(collision_snap) or not getattr(collision_snap, 'proximity_state', 0):
        return collision_snap
    active_collectors, speed_mps, in_ring, nearest_surface_m = _extract_collector_context(
        ship_snap,
        universe_snap,
        fallback_speed_text=fallback_speed_text,
        now_mono=now_mono,
    )
    if not is_collector_limpet_proximity(
        collision_snap,
        scoop_open=scoop_open,
        active_collectors=active_collectors,
        speed_mps=speed_mps,
        in_planetary_ring=in_ring,
        nearest_asteroid_surface_m=nearest_surface_m,
    ):
        return collision_snap
    return dataclasses.replace(collision_snap, proximity_state=0)


def has_proximity_only_alarm(alarms: Any) -> bool:
    """Fast O(1) check whether a ship computer snapshot carries any pure proximity alert."""
    if not dataclasses.is_dataclass(alarms) or _has_impact_alarm(alarms):
        return False
    if getattr(alarms, 'proximity_alarm_state', 0):
        return True
    if any(_is_proximity_only_alarm(getattr(alarms, f, None)) for f in _ALARM_TEXT_FIELDS):
        return True
    return any(_is_proximity_only_alarm(e) for e in (getattr(alarms, 'new_log_entries', None) or ()))


def filter_collector_limpet_alarms(
    alarms: Any,
    collision_snap: Any,
    *,
    scoop_open: bool,
    ship_snap: Any,
    universe_snap: Any,
    fallback_speed_text: str | None = None,
    now_mono: float | None = None,
) -> Any:
    """Suppress pure cockpit proximity alerts caused by collector limpets while preserving IMPACT and logs."""
    if not dataclasses.is_dataclass(alarms) or _has_impact_alarm(alarms):
        return alarms
    texts = [f for f in _ALARM_TEXT_FIELDS if _is_proximity_only_alarm(getattr(alarms, f, None))]
    logged = getattr(alarms, 'new_log_entries', None) or ()
    other_logged = tuple(e for e in logged if not _is_proximity_only_alarm(e))
    has_prox_state = bool(getattr(alarms, 'proximity_alarm_state', 0))
    if not (texts or has_prox_state or len(other_logged) != len(logged)):
        return alarms
    active_collectors, speed_mps, in_ring, nearest_surface_m = _extract_collector_context(
        ship_snap,
        universe_snap,
        fallback_speed_text=fallback_speed_text,
        now_mono=now_mono,
    )
    if not is_collector_limpet_proximity(
        collision_snap,
        scoop_open=scoop_open,
        active_collectors=active_collectors,
        speed_mps=speed_mps,
        in_planetary_ring=in_ring,
        nearest_asteroid_surface_m=nearest_surface_m,
    ):
        return alarms
    changes: dict[str, Any] = dict.fromkeys(texts)
    if has_prox_state:
        changes['proximity_alarm_state'] = 0
    if len(other_logged) != len(logged):
        changes['new_log_entries'] = other_logged
    return dataclasses.replace(alarms, **changes)
