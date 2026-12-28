"""Fail-closed, BuildProfile-first offset resolvers for Elite Dangerous runtime bridges.

Resolution priority for every helper:
1. Explicit test/caller override in ``legacy_map`` (a key whose value differs from
   the module's ``baseline_map`` snapshot, or a key deleted from ``legacy_map``).
2. Verified ``BuildProfile`` JSON loaded via ``native.core.build_profiles.get_cached_build_profile``.
3. Historical pre-JSON fallback entry in ``legacy_map``.
4. Fail closed (``None``) for unknown, malformed, or partial builds.
"""
from __future__ import annotations

import dataclasses
from types import MappingProxyType
from typing import Any, Callable, Mapping, TypeVar

from native.core.build_profiles import BuildProfile, get_cached_build_profile
from native.core.singleton_recipes import KNOWN_SINGLETON_VTABLES_BY_BUILD

T = TypeVar('T')
_SINGLETON_BASELINE: dict[str, dict[str, int]] = {
    k: dict(v) for k, v in KNOWN_SINGLETON_VTABLES_BY_BUILD.items()
}


def snapshot_baseline(mapping: Mapping[str, T]) -> dict[str, T]:
    """Capture a shallow baseline snapshot of a module-level ``*_BY_BUILD`` table."""
    return dict(mapping)


def _is_nonneg_int(val: Any) -> bool:
    return type(val) is int and val >= 0


def _resolve_table_entry(
    build_id: str | None,
    legacy_map: Mapping[str, T] | None,
    baseline_map: Mapping[str, T] | None,
    from_profile: Callable[[BuildProfile], T | None],
) -> T | None:
    if not isinstance(build_id, str) or not build_id:
        return None
    if legacy_map is not None:
        base = baseline_map if baseline_map is not None else ()
        if build_id in legacy_map:
            val = legacy_map[build_id]
            if baseline_map is None or build_id not in baseline_map or val != baseline_map[build_id]:
                return val
        elif build_id in base:
            return None
    profile = get_cached_build_profile(build_id)
    if profile is not None:
        return from_profile(profile)
    if legacy_map is not None:
        return legacy_map.get(build_id)
    return None


def resolve_singleton_vtables(
    build_id: str | None,
    *,
    legacy_map: Mapping[str, Mapping[str, int]] | None = None,
    baseline_map: Mapping[str, Mapping[str, int]] | None = None,
) -> Mapping[str, int] | None:
    """Resolve singleton vtable RVAs for ``build_id``, preferring ``BuildProfile`` JSON."""
    lmap = KNOWN_SINGLETON_VTABLES_BY_BUILD if legacy_map is None else legacy_map
    bmap = _SINGLETON_BASELINE if (legacy_map is None or legacy_map is KNOWN_SINGLETON_VTABLES_BY_BUILD) else baseline_map
    return _resolve_table_entry(
        build_id,
        lmap,
        bmap,
        lambda p: p.singletons if isinstance(p.singletons, Mapping) and p.singletons else None,
    )


def resolve_pool_specs(
    build_id: str | None,
    group: str,
    *,
    legacy_map: Mapping[str, tuple[Any, ...]] | None = None,
    baseline_map: Mapping[str, tuple[Any, ...]] | None = None,
) -> tuple[Any, ...] | None:
    """Resolve Cobra component pool specs for ``(build_id, group)``."""
    from native.core.pools import CobraComponentPoolSpec  # noqa: PLC0415

    def _from_profile(profile: BuildProfile) -> tuple[CobraComponentPoolSpec, ...] | None:
        entries = profile.pools.get(group)
        if not entries:
            return None
        return tuple(
            CobraComponentPoolSpec(
                name=e.name,
                pool_rva=e.pool_rva,
                vtable_rva=e.vtable_rva,
                slab_offset=e.slab_offset,
                instance_offset=e.instance_offset,
            )
            for e in entries
        )

    return _resolve_table_entry(build_id, legacy_map, baseline_map, _from_profile)


def resolve_scalar(
    build_id: str | None,
    key: str,
    *,
    legacy_map: Mapping[str, int] | None = None,
    baseline_map: Mapping[str, int] | None = None,
) -> int | None:
    """Resolve a non-negative integer scalar offset/RVA for ``(build_id, key)``."""
    def _from_profile(profile: BuildProfile) -> int | None:
        val = profile.scalars.get(key)
        return val if _is_nonneg_int(val) else None

    return _resolve_table_entry(build_id, legacy_map, baseline_map, _from_profile)


def resolve_route_sentinel_offset(
    build_id: str | None,
    *,
    legacy_map: Mapping[str, int] | None = None,
    baseline_map: Mapping[str, int] | None = None,
) -> int | None:
    """Resolve the verified ``PlayerRouteManager`` Slot-0 sentinel offset for ``build_id``."""
    def _from_profile(profile: BuildProfile) -> int | None:
        val = profile.struct_offsets.get('route_sentinel_offset')
        return val if _is_nonneg_int(val) else None

    return _resolve_table_entry(build_id, legacy_map, baseline_map, _from_profile)


def _resolve_int_tuple_bridge(
    build_id: str | None,
    key: str,
    length: int,
    *,
    legacy_map: Mapping[str, tuple[int, ...]] | None = None,
    baseline_map: Mapping[str, tuple[int, ...]] | None = None,
) -> tuple[int, ...] | None:
    def _from_profile(profile: BuildProfile) -> tuple[int, ...] | None:
        raw = profile.bridges.get(key)
        if not isinstance(raw, (tuple, list)) or len(raw) != length:
            return None
        if not all(_is_nonneg_int(x) for x in raw):
            return None
        return tuple(raw)

    return _resolve_table_entry(build_id, legacy_map, baseline_map, _from_profile)


def resolve_collision_warning_pool(
    build_id: str | None,
    *,
    legacy_map: Mapping[str, tuple[int, int, int]] | None = None,
    baseline_map: Mapping[str, tuple[int, int, int]] | None = None,
) -> tuple[int, int, int] | None:
    """Resolve ``(pool_rva, slab_offset, instance_offset)`` for ``CollisionWarning``."""
    res = _resolve_int_tuple_bridge(
        build_id, 'collision_warning_pool', 3, legacy_map=legacy_map, baseline_map=baseline_map,
    )
    return res  # type: ignore[return-value]


def resolve_ship_docking_pool(
    build_id: str | None,
    *,
    legacy_map: Mapping[str, tuple[int, int, int, int, int]] | None = None,
    baseline_map: Mapping[str, tuple[int, int, int, int, int]] | None = None,
) -> tuple[int, int, int, int, int] | None:
    """Resolve 5-tuple ``ShipDockingComponent`` pool descriptor for ``build_id``."""
    res = _resolve_int_tuple_bridge(
        build_id, 'ship_docking_pool', 5, legacy_map=legacy_map, baseline_map=baseline_map,
    )
    return res  # type: ignore[return-value]


def resolve_sensor_recipe(
    build_id: str | None,
    *,
    legacy_map: Mapping[str, Mapping[str, int]] | None = None,
    baseline_map: Mapping[str, Mapping[str, int]] | None = None,
) -> Mapping[str, int] | None:
    """Resolve ``SensorSystem`` recipe dictionary for ``build_id``."""
    def _from_profile(profile: BuildProfile) -> Mapping[str, int] | None:
        raw = profile.bridges.get('sensor_recipes')
        if not isinstance(raw, Mapping) or not raw:
            return None
        if not all(isinstance(k, str) and _is_nonneg_int(v) for k, v in raw.items()):
            return None
        return MappingProxyType(dict(raw))

    return _resolve_table_entry(build_id, legacy_map, baseline_map, _from_profile)


def _resolve_dataclass_bridge(
    build_id: str | None,
    key: str,
    cls: type[T],
    *,
    legacy_map: Mapping[str, T] | None = None,
    baseline_map: Mapping[str, T] | None = None,
) -> T | None:
    field_names = tuple(f.name for f in dataclasses.fields(cls))  # type: ignore[arg-type]

    def _from_profile(profile: BuildProfile) -> T | None:
        raw = profile.bridges.get(key)
        if not isinstance(raw, Mapping):
            return None
        kwargs: dict[str, int] = {}
        for name in field_names:
            val = raw.get(name)
            if not _is_nonneg_int(val):
                return None
            kwargs[name] = val
        return cls(**kwargs)

    return _resolve_table_entry(build_id, legacy_map, baseline_map, _from_profile)


def resolve_datastore_profile(
    build_id: str | None,
    *,
    cls: type[T],
    legacy_map: Mapping[str, T] | None = None,
    baseline_map: Mapping[str, T] | None = None,
) -> T | None:
    """Resolve ``DataStoreBuildProfile`` for ``build_id``."""
    return _resolve_dataclass_bridge(
        build_id, 'datastore', cls, legacy_map=legacy_map, baseline_map=baseline_map,
    )


def resolve_status_profile(
    build_id: str | None,
    *,
    cls: type[T],
    legacy_map: Mapping[str, T] | None = None,
    baseline_map: Mapping[str, T] | None = None,
) -> T | None:
    """Resolve ``StatusManagerBuildProfile`` for ``build_id``."""
    return _resolve_dataclass_bridge(
        build_id, 'status', cls, legacy_map=legacy_map, baseline_map=baseline_map,
    )


def resolve_localisation_profile(
    build_id: str | None,
    *,
    cls: type[T],
    legacy_map: Mapping[str, T] | None = None,
    baseline_map: Mapping[str, T] | None = None,
) -> T | None:
    """Resolve ``LocalisationBuildProfile`` for ``build_id``."""
    return _resolve_dataclass_bridge(
        build_id, 'localisation', cls, legacy_map=legacy_map, baseline_map=baseline_map,
    )


# Canonical ModuleManager interface offset & vtable table shared by ship_state and data_flow.
_CDC_MODULE_MGR_OFF = 0xBE8
_MM_IF_VT_BY_BUILD: dict[str, int] = {
    'ed5a8f8cd10f9a80d3bda5badd7ba1d4fcfc15996c8c7e018852cb170e264b63': 0x559CF58,
    'acfbf3b2e497bb93390756dbb8c8e763982a22b14e790574a0f249bb1cbb18fd': 0x56554A8,
    'ab682e9ac14c595729e260b7ee952b396672b0865a4a841f6782c51ed26d229e': 0x5655708,
    'b1e9c86ca6c3d7ea693cc86972562cedd6251702b19d1e1565b37108378ae8ae': 0x56557E8,
}
_MM_IF_VT_BASELINE = snapshot_baseline(_MM_IF_VT_BY_BUILD)


def resolve_mm_if_vt(build_id: str | None) -> int | None:
    return resolve_scalar(build_id, 'mm_if_vt', legacy_map=_MM_IF_VT_BY_BUILD, baseline_map=_MM_IF_VT_BASELINE)


__all__ = [
    '_CDC_MODULE_MGR_OFF',
    '_MM_IF_VT_BASELINE',
    '_MM_IF_VT_BY_BUILD',
    'resolve_collision_warning_pool',
    'resolve_datastore_profile',
    'resolve_localisation_profile',
    'resolve_mm_if_vt',
    'resolve_pool_specs',
    'resolve_route_sentinel_offset',
    'resolve_scalar',
    'resolve_sensor_recipe',
    'resolve_ship_docking_pool',
    'resolve_singleton_vtables',
    'resolve_status_profile',
    'snapshot_baseline',
]
