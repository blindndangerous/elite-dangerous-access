"""Pure geometry, 20 Hz reprojection, sticky target selection, and hysteresis for Mining Sonar."""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Collection, Mapping, Sequence

from native.hubs.universe.models import ReferenceFrame, RingAsteroidView

from .horizon_beacon import HORIZON_CHIME_GAIN


AIM_CONE_ENTER_DEG = 11.0
AIM_CONE_EXIT_DEG = 15.0
SECONDARY_CONE_DEG = 65.0
MAX_SONAR_RANGE_M = 12000.0
MAX_SECONDARY_RANGE_M = 2500.0
MAX_SECONDARY_ROCKS = 3

DEFAULT_MINING_LASER_RANGE_M = 500.0
MINING_LANCE_RANGE_M = 2000.0
LASER_ENTER_RANGE_RATIO = 0.85
LASER_EXIT_RANGE_RATIO = 0.95
ASTEROID_FACE_RECESS_RATIO = 0.50
MIN_EFFECTIVE_OPTIMAL_MAX_M = 140.0

OPTIMAL_RANGE_MIN_ENTER_M = 80.0
OPTIMAL_RANGE_MAX_ENTER_M = DEFAULT_MINING_LASER_RANGE_M * LASER_ENTER_RANGE_RATIO
OPTIMAL_RANGE_MIN_EXIT_M = 50.0
OPTIMAL_RANGE_MAX_EXIT_M = DEFAULT_MINING_LASER_RANGE_M * LASER_EXIT_RANGE_RATIO
RANGE_CHIME_COOLDOWN_S = 1.8
ACTIVE_MINING_HOLD_MAX_RANGE_M = 600.0

STICKY_SWITCH_MARGIN_M = 120.0
STICKY_SWITCH_RATIO = 0.65

PRIMARY_TONE_MAX_GAIN = 0.56
AIM_CHIME_GAIN = HORIZON_CHIME_GAIN
RANGE_CHIME_GAIN = HORIZON_CHIME_GAIN
SECONDARY_PING_MIN_GAIN = 0.06
SECONDARY_PING_MAX_GAIN = 0.16
SECONDARY_PING_MIN_PERIOD_S = 1.10
SECONDARY_PING_MAX_PERIOD_S = 2.40

STALE_TIMEOUT_NS = 3_500_000_000


@dataclass(frozen=True)
class ProjectedAsteroid:
    """One eligible unprospected asteroid projected into the current ship-local frame."""

    persist_id: tuple[int, int]
    distance_m: float
    surface_m: float
    radius_m: float
    fwd_m: float
    right_m: float
    up_m: float
    azimuth_deg: float
    elevation_deg: float
    off_axis_deg: float
    in_front: bool
    unit_vec: tuple[float, float, float]  # Synthizer (+X right, +Y forward, +Z up)
    is_active_mining: bool = False


@dataclass(frozen=True)
class MiningSonarSelection:
    """Selected primary aim target and up to 3 ambient secondary forward-cone rocks."""

    primary: ProjectedAsteroid | None = None
    secondary: tuple[ProjectedAsteroid, ...] = ()
    eligible_count: int = 0


def compute_asteroid_aim_pan(
    azimuth_deg: float,
    *,
    in_front: bool = True,
    aim_enter_deg: float = AIM_CONE_ENTER_DEG,
) -> float:
    """Map target azimuth (-180..+180 deg) to steer-toward-sound stereo pan (-1 left .. +1 right).

    Positive azimuth (asteroid to RIGHT) pans RIGHT (+pan) so the pilot turns RIGHT toward it.
    Rear-hemisphere targets hold full-strength pan toward the shortest turn direction.
    """
    _ = aim_enter_deg
    if not math.isfinite(azimuth_deg):
        return 0.0
    az = float(azimuth_deg)
    mag = abs(az)
    if in_front and mag < 1.5:
        return 0.0
    direction = 1.0 if az >= 0.0 else -1.0
    if not in_front or mag >= 90.0:
        return direction
    norm = min(1.0, mag / 90.0)
    pan_mag = 0.18 + 0.82 * (norm ** 0.72)
    return round(max(-1.0, min(1.0, direction * pan_mag)), 4)


def compute_asteroid_aim_pitch(elevation_deg: float) -> float:
    """Map target elevation (-90..+90 deg) to smooth 330 Hz sine pitch bend (0.66..1.50)."""
    if not math.isfinite(elevation_deg):
        return 1.0
    el = max(-90.0, min(90.0, float(elevation_deg)))
    if abs(el) < 1.0:
        return 1.0
    mag = (abs(el) / 90.0) ** 0.75
    if el > 0.0:
        return round(min(1.50, 1.0 + mag * 0.50), 4)
    return round(max(0.66, 1.0 - mag * 0.34), 4)


def compute_secondary_ping_params(surface_m: float) -> tuple[float, float, float]:
    """Return ``(period_s, gain, pitch_bend)`` for a calm ambient secondary rock ping."""
    d = max(50.0, min(MAX_SECONDARY_RANGE_M, float(surface_m)))
    frac = (d - 50.0) / max(1.0, MAX_SECONDARY_RANGE_M - 50.0)
    period_s = SECONDARY_PING_MIN_PERIOD_S + frac * (SECONDARY_PING_MAX_PERIOD_S - SECONDARY_PING_MIN_PERIOD_S)
    proximity = 1.0 - frac
    gain = SECONDARY_PING_MIN_GAIN + (SECONDARY_PING_MAX_GAIN - SECONDARY_PING_MIN_GAIN) * (proximity ** 0.85)
    pitch = 0.84 + 0.20 * proximity
    return round(period_s, 3), round(gain, 4), round(pitch, 4)


def _mining_laser_base_range_m(item_id: str) -> float | None:
    """Return official base maximum range (m) for a surface mining laser hardpoint item, or None."""
    low = (item_id or '').strip().casefold()
    if not low:
        return None
    if low == 'hpt_mininglaser_fixed_small_advanced' or ('mininglaser' in low and 'advanced' in low):
        return MINING_LANCE_RANGE_M
    if 'mininglaser' in low or 'miningvolley' in low:
        return DEFAULT_MINING_LASER_RANGE_M
    return None


def _engineered_max_range_m(mod: Mapping[str, Any]) -> float | None:
    """Extract engineered ``MaximumRange`` value (m) from a Journal Loadout module dict, if present."""
    eng = mod.get('Engineering')
    if not isinstance(eng, Mapping):
        return None
    modifiers = eng.get('Modifiers')
    if not isinstance(modifiers, Sequence) or isinstance(modifiers, (str, bytes)):
        return None
    for entry in modifiers:
        if not isinstance(entry, Mapping):
            continue
        label = str(entry.get('Label') or '').strip().casefold()
        if label != 'maximumrange':
            continue
        val = entry.get('Value')
        if not isinstance(val, bool) and isinstance(val, (int, float)) and math.isfinite(float(val)):
            fval = float(val)
            if 100.0 <= fval <= 10000.0:
                return fval
    return None


def resolve_mining_laser_range_m(
    *,
    modules_info: Mapping[str, Any] | None = None,
    loadout_modules: Sequence[Mapping[str, Any]] | None = None,
) -> float:
    """Resolve effective mining laser maximum range (m) from Journal Loadout / ModulesInfo.

    Prefers ``Loadout`` (which includes ``Engineering.Modifiers.MaximumRange``, e.g., 2500 m
    pre-engineered Modified Mining Lasers) and falls back to ``ModulesInfo.json``. When multiple
    mining lasers are equipped, uses the shortest active laser range so all lasers hit together.
    """
    sources: list[Sequence[Any]] = []
    if isinstance(loadout_modules, Sequence) and not isinstance(loadout_modules, (str, bytes)) and loadout_modules:
        sources.append(loadout_modules)
    if isinstance(modules_info, Mapping):
        mods = modules_info.get('Modules')
        if isinstance(mods, Sequence) and not isinstance(mods, (str, bytes)) and mods:
            sources.append(mods)

    for mods in sources:
        active_ranges: list[float] = []
        all_ranges: list[float] = []
        for mod in mods:
            if not isinstance(mod, Mapping):
                continue
            item = str(mod.get('Item') or '')
            base_m = _mining_laser_base_range_m(item)
            if base_m is None:
                continue
            eff_m = _engineered_max_range_m(mod) or base_m
            all_ranges.append(eff_m)
            if mod.get('On') is not False:
                active_ranges.append(eff_m)
        chosen = active_ranges or all_ranges
        if chosen:
            return min(chosen)
    return DEFAULT_MINING_LASER_RANGE_M


def compute_optimal_mining_bounds_m(
    *,
    laser_range_m: float = DEFAULT_MINING_LASER_RANGE_M,
    radius_m: float = 0.0,
) -> tuple[float, float, float, float]:
    """Return ``(min_enter, max_enter, min_exit, max_exit)`` surface distance bounds (m).

    Compensates for irregular asteroid geometry whose physics ``radius_m`` is a circumscribing
    bounding sphere (actual rock face can sit ~0.5 * radius_m inward) and keeps a 15% safety
    margin inside the equipped mining laser's real maximum range.
    """
    lr = (
        max(200.0, float(laser_range_m))
        if (not isinstance(laser_range_m, bool) and isinstance(laser_range_m, (int, float)) and math.isfinite(float(laser_range_m)))
        else DEFAULT_MINING_LASER_RANGE_M
    )
    rad = (
        max(0.0, float(radius_m))
        if (not isinstance(radius_m, bool) and isinstance(radius_m, (int, float)) and math.isfinite(float(radius_m)))
        else 0.0
    )
    recess = rad * ASTEROID_FACE_RECESS_RATIO
    max_enter = max(MIN_EFFECTIVE_OPTIMAL_MAX_M, lr * LASER_ENTER_RANGE_RATIO - recess)
    max_exit = max(max_enter + 40.0, lr * LASER_EXIT_RANGE_RATIO - recess)
    return (OPTIMAL_RANGE_MIN_ENTER_M, max_enter, OPTIMAL_RANGE_MIN_EXIT_M, max_exit)


def is_in_optimal_mining_range(
    surface_m: float | None,
    *,
    was_in_range: bool,
    radius_m: float = 0.0,
    laser_range_m: float = DEFAULT_MINING_LASER_RANGE_M,
) -> bool:
    """Evaluate optimal laser-mining surface range with hysteresis and bounding-sphere compensation."""
    if surface_m is None or not math.isfinite(surface_m) or surface_m < 0.0:
        return False
    min_enter, max_enter, min_exit, max_exit = compute_optimal_mining_bounds_m(
        laser_range_m=laser_range_m,
        radius_m=radius_m,
    )
    d = float(surface_m)
    if was_in_range:
        return min_exit <= d <= max_exit
    return min_enter <= d <= max_enter


def is_aimed_at_asteroid(off_axis_deg: float | None, *, in_front: bool, was_aimed: bool) -> bool:
    """Evaluate forward aim-cone lock with hysteresis (<=11 deg enter, >15 deg exit)."""
    if not in_front or off_axis_deg is None or not math.isfinite(off_axis_deg):
        return False
    threshold = AIM_CONE_EXIT_DEG if was_aimed else AIM_CONE_ENTER_DEG
    return float(off_axis_deg) <= threshold


def project_ring_asteroids(
    asteroids: Sequence[RingAsteroidView],
    *,
    ref_frame: ReferenceFrame | None = None,
    excluded_persist_ids: Collection[tuple[int, int]] = (),
    active_mining_persist_id: tuple[int, int] | None = None,
    max_range_m: float = MAX_SONAR_RANGE_M,
    hold_max_range_m: float = ACTIVE_MINING_HOLD_MAX_RANGE_M,
) -> list[ProjectedAsteroid]:
    """Filter eligible unprospected rocks (plus optional active-mining hold) and reproject."""
    if not asteroids:
        return []
    excluded = set(excluded_persist_ids) if excluded_persist_ids else set()
    use_frame = ref_frame is not None and ref_frame.is_valid()
    eff_hold_max = max(ACTIVE_MINING_HOLD_MAX_RANGE_M, float(hold_max_range_m))
    out: list[ProjectedAsteroid] = []
    for rock in asteroids:
        pid = getattr(rock, 'persist_id', None)
        if pid is None or getattr(rock, 'is_depleted', False):
            continue
        is_held = bool(active_mining_persist_id is not None and pid == active_mining_persist_id)
        if not is_held:
            if getattr(rock, 'is_prospected', False) or pid in excluded:
                continue
        radius_m = max(0.0, float(getattr(rock, 'radius_m', 0.0) or 0.0))
        if use_frame:
            wp = getattr(rock, 'world_pos', None)
            if not (isinstance(wp, tuple) and len(wp) == 3):
                continue
            fwd_m, right_m, up_m = ref_frame.project_point(wp[0], wp[1], wp[2])
            dist_m = math.sqrt(fwd_m * fwd_m + right_m * right_m + up_m * up_m)
            if not math.isfinite(dist_m) or dist_m < 1e-3:
                continue
            surface_m = max(0.0, dist_m - radius_m)
            if surface_m > max_range_m or (is_held and surface_m > eff_hold_max):
                continue
            in_front = fwd_m >= 0.0
            az_deg = math.degrees(math.atan2(right_m, fwd_m))
            el_deg = math.degrees(math.asin(max(-1.0, min(1.0, up_m / dist_m))))
            off_deg = math.degrees(math.acos(max(-1.0, min(1.0, fwd_m / dist_m))))
            uvec = (right_m / dist_m, fwd_m / dist_m, up_m / dist_m)
        else:
            dist_m = float(getattr(rock, 'distance_m', 0.0) or 0.0)
            surface_m = float(getattr(rock, 'surface_m', dist_m) or 0.0)
            if (
                not math.isfinite(dist_m)
                or dist_m < 1e-3
                or not math.isfinite(surface_m)
                or surface_m > max_range_m
                or (is_held and surface_m > eff_hold_max)
            ):
                continue
            fwd_m = float(getattr(rock, 'fwd_m', 0.0) or 0.0)
            right_m = float(getattr(rock, 'right_m', 0.0) or 0.0)
            up_m = float(getattr(rock, 'up_m', 0.0) or 0.0)
            mag = math.sqrt(fwd_m * fwd_m + right_m * right_m + up_m * up_m)
            if mag < 1e-3:
                continue
            in_front = fwd_m >= 0.0
            az_deg = math.degrees(math.atan2(right_m, fwd_m))
            el_deg = math.degrees(math.asin(max(-1.0, min(1.0, up_m / mag))))
            off_deg = math.degrees(math.acos(max(-1.0, min(1.0, fwd_m / mag))))
            uvec = (right_m / mag, fwd_m / mag, up_m / mag)
        out.append(
            ProjectedAsteroid(
                persist_id=pid,
                distance_m=dist_m,
                surface_m=surface_m,
                radius_m=radius_m,
                fwd_m=fwd_m,
                right_m=right_m,
                up_m=up_m,
                azimuth_deg=az_deg,
                elevation_deg=el_deg,
                off_axis_deg=off_deg,
                in_front=in_front,
                unit_vec=uvec,
                is_active_mining=is_held,
            )
        )
    return out


def select_sonar_targets(
    projected: Sequence[ProjectedAsteroid],
    *,
    sticky_persist_id: tuple[int, int] | None = None,
    max_secondary: int = MAX_SECONDARY_ROCKS,
) -> MiningSonarSelection:
    """Select active-mining rock (when held <= 600 m) or sticky closest unprospected rock + up to 3 secondaries."""
    if not projected:
        return MiningSonarSelection()

    held = next((r for r in projected if r.is_active_mining), None)
    unprospected = [r for r in projected if not r.is_active_mining]
    ranked = sorted(
        unprospected,
        key=lambda r: (r.surface_m, r.off_axis_deg, r.persist_id),
    )

    if held is not None:
        primary = held
    else:
        best = ranked[0]
        primary = best
        if sticky_persist_id is not None:
            sticky_rock = next((r for r in unprospected if r.persist_id == sticky_persist_id), None)
            if sticky_rock is not None:
                dramatically_closer = (
                    (best.surface_m + STICKY_SWITCH_MARGIN_M) < sticky_rock.surface_m
                    and best.surface_m < (sticky_rock.surface_m * STICKY_SWITCH_RATIO)
                )
                if not dramatically_closer:
                    primary = sticky_rock

    secondary: list[ProjectedAsteroid] = []
    for rock in ranked:
        if rock.persist_id == primary.persist_id:
            continue
        if rock.in_front and rock.off_axis_deg <= SECONDARY_CONE_DEG and rock.surface_m <= MAX_SECONDARY_RANGE_M:
            secondary.append(rock)
            if len(secondary) >= max_secondary:
                break

    return MiningSonarSelection(
        primary=primary,
        secondary=tuple(secondary),
        eligible_count=len(unprospected),
    )
