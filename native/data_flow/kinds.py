"""Which data-flow kinds have verified native tables for a game build.

Each kind checks the same BuildProfile-first resolvers its reader uses, so a
build ported purely via ``native/profiles/<build_id>.json`` activates cleanly.
"""
from __future__ import annotations

from native.build_profiles import resolve_cargo_bay_offsets
from native.profile_resolvers import resolve_pool_specs, resolve_scalar
from native.ship_state.constants import _spec_map_for_build
from native.status_bridge import resolve_status_manager_offsets, resolve_status_profile_for_build

from .entity_readers import KNOWN_DATA_FLOW_POOLS_BY_BUILD, _DATA_FLOW_POOLS_BASELINE
from .loadout_readers import _MM_IF_VT_BASELINE, _MM_IF_VT_BY_BUILD, KNOWN_LOADOUT_POOLS_BY_BUILD, _LOADOUT_POOLS_BASELINE
from .mission_reader import KNOWN_MISSION_POOLS_BY_BUILD, _MISSION_POOLS_BASELINE
from .route_reader import KNOWN_ROUTE_POOLS_BY_BUILD, _ROUTE_POOLS_BASELINE, route_sentinel_offset

DATA_FLOW_KINDS: frozenset[str] = frozenset({
    'status', 'cargo', 'nav_route', 'modules_info', 'loadout', 'missions', 'location',
})
HUB_BACKED_KINDS: frozenset[str] = DATA_FLOW_KINDS - {'status'}


def native_data_flow_kinds(build_id: str | None) -> frozenset[str]:
    """Return the data-flow kinds whose own native tables contain ``build_id``."""
    if not isinstance(build_id, str) or not build_id:
        return frozenset()
    status_profile = (
        resolve_status_profile_for_build(build_id) is not None
        and resolve_status_manager_offsets(build_id) is not None
    )
    ship_pools = bool(_spec_map_for_build(build_id))
    entity = bool(resolve_pool_specs(
        build_id, 'data_flow', legacy_map=KNOWN_DATA_FLOW_POOLS_BY_BUILD, baseline_map=_DATA_FLOW_POOLS_BASELINE,
    ))
    loadout_specs = resolve_pool_specs(
        build_id, 'loadout', legacy_map=KNOWN_LOADOUT_POOLS_BY_BUILD, baseline_map=_LOADOUT_POOLS_BASELINE,
    ) or ()
    loadout_pools = {spec.name for spec in loadout_specs}
    mm_vt = resolve_scalar(
        build_id, 'mm_if_vt', legacy_map=_MM_IF_VT_BY_BUILD, baseline_map=_MM_IF_VT_BASELINE,
    )
    modules = 'CockpitDataComponent' in loadout_pools and mm_vt is not None
    status = status_profile and ship_pools
    # Cargo and Loadout find the player's ship by matching StatusManager fuel. Without
    # native status a docked ship shares its slab with NPC ships and cannot be told apart.
    route_pools = resolve_pool_specs(
        build_id, 'route', legacy_map=KNOWN_ROUTE_POOLS_BY_BUILD, baseline_map=_ROUTE_POOLS_BASELINE,
    )
    mission_pools = resolve_pool_specs(
        build_id, 'mission', legacy_map=KNOWN_MISSION_POOLS_BY_BUILD, baseline_map=_MISSION_POOLS_BASELINE,
    )
    checks = {
        'status': status,
        'cargo': (
            'CargoBayComponent' in loadout_pools
            and status
            and resolve_cargo_bay_offsets(build_id) is not None
        ),
        'nav_route': bool(route_pools) and route_sentinel_offset(build_id) is not None,
        'modules_info': modules,
        'loadout': modules and entity and status,
        'missions': bool(mission_pools),
        'location': entity and status,
    }
    return frozenset(kind for kind, ok in checks.items() if ok)


def is_native_data_flow_build_supported(build_id: str | None) -> bool:
    """Return True only when every data-flow kind is native on ``build_id``."""
    return native_data_flow_kinds(build_id) == DATA_FLOW_KINDS


__all__ = [
    'DATA_FLOW_KINDS',
    'HUB_BACKED_KINDS',
    'is_native_data_flow_build_supported',
    'native_data_flow_kinds',
]
