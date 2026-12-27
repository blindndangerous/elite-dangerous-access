"""Native collector binary resolution and lazy native-module loaders."""
from __future__ import annotations

import hashlib
import inspect
from pathlib import Path


STANDARD_COLLECTOR_RELATIVE = Path('native/build/elite-native-collector.exe')
_SCALEFORM_HANDLER = None
_DOCKING_BRIDGE = None
_COLLISION_BRIDGE = None
_RADAR_BRIDGE = None
_ROOT_HUB_MOD = None
_SHIP_STATE_HUB_MOD = None
_DATA_FLOW_HUB_MOD = None
_UNIVERSE_HUB_MOD = None


def _universe_hub_mod():
    global _UNIVERSE_HUB_MOD
    mod = _UNIVERSE_HUB_MOD
    if mod is None:
        from native import universe as mod
        _UNIVERSE_HUB_MOD = mod
    return mod


def _data_flow_hub_mod():
    global _DATA_FLOW_HUB_MOD
    mod = _DATA_FLOW_HUB_MOD
    if mod is None:
        from native import data_flow as mod
        _DATA_FLOW_HUB_MOD = mod
    return mod


def _ship_state_hub_mod():
    global _SHIP_STATE_HUB_MOD
    mod = _SHIP_STATE_HUB_MOD
    if mod is None:
        from native import ship_state as mod
        _SHIP_STATE_HUB_MOD = mod
    return mod


def _root_hub_mod():
    global _ROOT_HUB_MOD
    mod = _ROOT_HUB_MOD
    if mod is None:
        from native import ui_root as mod
        _ROOT_HUB_MOD = mod
    return mod


def _docking_bridge():
    global _DOCKING_BRIDGE
    mod = _DOCKING_BRIDGE
    if mod is None:
        from native import docking_bridge as mod
        _DOCKING_BRIDGE = mod
    return mod


def _collision_bridge():
    global _COLLISION_BRIDGE
    mod = _COLLISION_BRIDGE
    if mod is None:
        from native import collision_bridge as mod
        _COLLISION_BRIDGE = mod
    return mod


def _radar_bridge():
    global _RADAR_BRIDGE
    mod = _RADAR_BRIDGE
    if mod is None:
        from native import radar_bridge as mod
        _RADAR_BRIDGE = mod
    return mod


def _scaleform_handler():
    global _SCALEFORM_HANDLER
    mod = _SCALEFORM_HANDLER
    if mod is None:
        from native import scaleform as mod
        _SCALEFORM_HANDLER = mod
    return mod


def _accepts_kwarg(cls, name: str) -> bool:
    for base in getattr(cls, '__mro__', (cls,)):
        init = base.__dict__.get('__init__')
        if init is None:
            continue
        try:
            params = inspect.signature(init).parameters
        except (TypeError, ValueError):
            continue
        if name in params:
            return True
        if not any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()):
            return False
    return False


def _default_collector_path(project: Path) -> Path:
    return (Path(project).resolve() / STANDARD_COLLECTOR_RELATIVE).resolve(strict=True)


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _resolve_contained_collector(candidate: Path, native_root: Path) -> Path:
    resolved = candidate.resolve(strict=True)
    if not resolved.is_relative_to(native_root):
        raise RuntimeError('ui_provider_collector_path_outside_native')
    return resolved


def _resolve_collector_binary(project: Path) -> tuple[Path, str]:
    """Locate the read-only native collector binary at ``native/build/elite-native-collector.exe``."""
    project_root = Path(project).resolve()
    native_root = (project_root / 'native').resolve()
    standard = project_root / STANDARD_COLLECTOR_RELATIVE
    if standard.is_file():
        resolved = _resolve_contained_collector(standard, native_root)
        return resolved, _file_sha256(resolved)
    raise FileNotFoundError(
        f'Native collector binary not found at {standard}; build it with ./native/build.ps1 -Test'
    )
