"""Layer 1: Shared build profiles, memory primitives, pools, and engine bridges."""
from __future__ import annotations

from .build_profiles import (
    BUNDLED_PROFILES_DIR,
    BuildProfile,
    BuildProfileError,
    get_cached_build_profile,
    is_valid_build_id,
    load_build_profile,
    load_build_profile_from_file,
)
from .datastore import DataStoreBridge, DataStoreBuildProfile, DataStoreHeader
from .frontier_tokens import clean_frontier_text
from .localisation import LocalisationBuildProfile, NativeLocalisationBridge, TxtOvlIndex
from .pools import CobraComponentPoolSpec, CobraPoolRegistry
from .singleton_recipes import KNOWN_SINGLETON_VTABLES_BY_BUILD, REQUIRED_SINGLETON_VTABLES
from .status import LiveStatusSnapshot, NativeStatusBridge, StatusManagerBuildProfile

__all__ = [
    'BUNDLED_PROFILES_DIR',
    'BuildProfile',
    'BuildProfileError',
    'CobraComponentPoolSpec',
    'CobraPoolRegistry',
    'DataStoreBridge',
    'DataStoreBuildProfile',
    'DataStoreHeader',
    'KNOWN_SINGLETON_VTABLES_BY_BUILD',
    'LiveStatusSnapshot',
    'LocalisationBuildProfile',
    'NativeLocalisationBridge',
    'NativeStatusBridge',
    'REQUIRED_SINGLETON_VTABLES',
    'StatusManagerBuildProfile',
    'TxtOvlIndex',
    'clean_frontier_text',
    'get_cached_build_profile',
    'is_valid_build_id',
    'load_build_profile',
    'load_build_profile_from_file',
]
