"""Unified Native Ship State Hub package."""
from native.core.memory import decode_cobra_xor_bool, decode_cobra_xor_float
from .bridges.collision import (
    CollisionBridgeCache,
    CollisionSpatialSnapshot,
    classify_escape_direction,
    read_collision_spatial,
)
from .bridges.docking import (
    DockingBridgeCache,
    DockingPadSnapshot,
    read_docking_pad_state,
)
from .bridges.radar import read_radar_snapshot
from .bridges.radar_fusion import blip_sort_distance
from .bridges.radar_models import (
    RadarBlip,
    RadarBridgeCache,
    RadarSnapshot,
    RadarSphere,
    compute_star_escape_vector,
    radar_local_to_compass_vector,
)
from .cockpit_reader import CockpitTelemetryMixin
from .constants import (
    COMPASS_MODE_NAMES,
    DRONE_MODE_NAMES,
    FSD_STATE_NAMES,
    KNOWN_SHIP_COMPONENT_POOLS_BY_BUILD,
    LOCATION_TARGET_TYPE_NAMES,
    format_nav_distance,
)
from .hub import ShipStateHub
from .telemetry_reader import ShipTelemetryReaderMixin
from .views import (
    LimpetControllerView,
    ShipAssistView,
    ShipCargoView,
    ShipComputerView,
    ShipDefenceView,
    ShipEngineView,
    ShipFsdView,
    ShipFuelView,
    ShipHeatView,
    ShipIdentityView,
    ShipMiningView,
    ShipNavTargetView,
    ShipPhysicsView,
    ShipStateSnapshot,
    format_ship_telemetry_summary,
)

__all__ = [
    'COMPASS_MODE_NAMES',
    'CockpitTelemetryMixin',
    'CollisionBridgeCache',
    'CollisionSpatialSnapshot',
    'DRONE_MODE_NAMES',
    'DockingBridgeCache',
    'DockingPadSnapshot',
    'FSD_STATE_NAMES',
    'KNOWN_SHIP_COMPONENT_POOLS_BY_BUILD',
    'LOCATION_TARGET_TYPE_NAMES',
    'LimpetControllerView',
    'RadarBlip',
    'RadarBridgeCache',
    'RadarSnapshot',
    'RadarSphere',
    'ShipAssistView',
    'ShipCargoView',
    'ShipComputerView',
    'ShipDefenceView',
    'ShipEngineView',
    'ShipFsdView',
    'ShipFuelView',
    'ShipHeatView',
    'ShipIdentityView',
    'ShipMiningView',
    'ShipNavTargetView',
    'ShipPhysicsView',
    'ShipStateHub',
    'ShipStateSnapshot',
    'ShipTelemetryReaderMixin',
    'blip_sort_distance',
    'classify_escape_direction',
    'compute_star_escape_vector',
    'decode_cobra_xor_bool',
    'decode_cobra_xor_float',
    'format_nav_distance',
    'format_ship_telemetry_summary',
    'radar_local_to_compass_vector',
    'read_collision_spatial',
    'read_docking_pad_state',
    'read_radar_snapshot',
]
