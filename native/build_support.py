"""Which memory-reading features have verified offsets for a game build.

Each feature is answered only from the per-build tables its own reader already
uses (BuildProfile-first with historical fallback), so this registry can never
turn on a feature its reader would refuse.
"""
from __future__ import annotations

from collections.abc import Mapping

from native.data_flow import is_native_data_flow_build_supported
from native.profile_resolvers import resolve_singleton_vtables
from native.radar_models import radar_visible_offset
from native.singleton_recipes import KNOWN_SINGLETON_VTABLES_BY_BUILD
from native.scaleform_constants import is_scaleform_build_supported
from native.sensor_recipes import resolve_sensor_recipe_for_build
from native.ship_state.constants import _spec_map_for_build
from native.status_bridge import resolve_status_profile_for_build

# Spoken order. 'live_data' is last because the Journal and Status files cover it.
FEATURES: tuple[str, ...] = (
    'menus', 'radar', 'contacts', 'docking', 'collision', 'ship_readouts', 'live_data',
)


def _has_vtables(build_id: str, *names: str) -> bool:
    vtables = resolve_singleton_vtables(build_id, legacy_map=KNOWN_SINGLETON_VTABLES_BY_BUILD)
    if not isinstance(vtables, Mapping):
        return False
    # Same check as the readers (native/docking_bridge.py): bool is not a vtable.
    return all(type(vtables.get(name)) is int and vtables[name] > 0 for name in names)


def supported_features(build_id: str | None) -> frozenset[str]:
    """Return the features whose own per-build tables contain ``build_id``."""
    if not isinstance(build_id, str) or not build_id:
        return frozenset()
    menus = is_scaleform_build_supported(build_id)
    live_status = (
        resolve_status_profile_for_build(build_id) is not None
        and bool(_spec_map_for_build(build_id))
    )
    cockpit_known = menus or live_status
    radar = (
        cockpit_known
        and _has_vtables(build_id, 'RadarRenderSystem')
        and radar_visible_offset(build_id) is not None
    )
    checks = {
        'menus': menus,
        'radar': radar,
        'contacts': radar and bool(resolve_sensor_recipe_for_build(build_id)),
        'docking': _has_vtables(build_id, 'DockingHudCtrl', 'ShipDockingComponent'),
        'collision': cockpit_known and _has_vtables(build_id, 'CollisionWarning'),
        'ship_readouts': live_status,
        'live_data': is_native_data_flow_build_supported(build_id),
    }
    return frozenset(name for name in FEATURES if checks[name])


__all__ = ['FEATURES', 'supported_features']
