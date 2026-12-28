"""Shutdown teardown and vehicle-scoped guard helpers for :mod:`elite_access.runtime.dashboard_sync`."""
from __future__ import annotations

from ..ui import UIProvider


def teardown_stream_ended_assists(
    host,
    *,
    combat_audio_chk,
    dock_beacon_chk,
    prox_beacon_chk,
) -> None:
    """Disable and clear runtime beacons, alignment, and monitors when the official stream ends."""
    host._manual_beacon_enabled = False
    host._horizon_beacon_enabled = False
    host._seamless_beacon_auto_active = False
    host._scoop_auto_beacon_active = False
    host._interdiction_auto_beacon_active = False
    host._escape_align_active = False
    host._escape_align_is_jump = False
    host._escape_probe_active = False
    host._pending_fsd_jump_arrival = None
    host._last_beacon_mode_decision = None
    host._last_crosshair_locked = False
    if callable(getattr(host, '_reset_turn_countdown', None)):
        host._reset_turn_countdown(drain_speech=True)
    if host.spatial_beacon is not None:
        if hasattr(host.spatial_beacon, 'set_combat_state'):
            host.spatial_beacon.set_combat_state(pursuit=False, yield_to_crosshair=False)
        if getattr(host.spatial_beacon, 'enabled', False):
            host.spatial_beacon.set_enabled(False)
    if host.horizon_beacon is not None:
        if hasattr(host.horizon_beacon, 'update_orbital'):
            host.horizon_beacon.update_orbital(None)
        if getattr(host.horizon_beacon, 'enabled', False):
            host.horizon_beacon.set_enabled(False)
    if combat_audio_chk is not None:
        if getattr(combat_audio_chk, 'enabled', False):
            combat_audio_chk.set_enabled(False)
        combat_audio_chk.update_crosshair(None)
        combat_audio_chk.update_hostiles(())
    if dock_beacon_chk is not None:
        if hasattr(dock_beacon_chk, 'update_pad'):
            dock_beacon_chk.update_pad(None)
        if getattr(dock_beacon_chk, 'enabled', False):
            dock_beacon_chk.set_enabled(False)
    if prox_beacon_chk is not None:
        if hasattr(prox_beacon_chk, 'update_proximity'):
            prox_beacon_chk.update_proximity(0, impact=False, suppressed=True)
        if getattr(prox_beacon_chk, 'enabled', False):
            prox_beacon_chk.set_enabled(False)
    collider_snd_chk = getattr(host, 'collider_soundscape', None)
    if collider_snd_chk is not None:
        if hasattr(collider_snd_chk, 'update_colliders'):
            collider_snd_chk.update_colliders(())
        if getattr(collider_snd_chk, 'enabled', False):
            collider_snd_chk.set_enabled(False)
    if host.compass_align is not None:
        if hasattr(host.compass_align, 'set_escape_vector_mode'):
            host.compass_align.set_escape_vector_mode(False)
        if host.compass_align.status().get('enabled'):
            host.compass_align.set_enabled(False)
    if host.post_jump_avoidance is not None and callable(getattr(host.post_jump_avoidance, 'reset', None)):
        host.post_jump_avoidance.reset()
    if isinstance(host.provider, UIProvider) and getattr(host.provider, '_compass_streaming', False):
        host.provider.set_compass_streaming(False, callback=None)
    td_gal = getattr(host, '_teardown_galaxy_map_state', None)
    if callable(td_gal):
        td_gal(close_snap=False)
    reset_ms = getattr(host, '_reset_mining_sonar_state', None)
    if callable(reset_ms):
        reset_ms(disable=True)
    host._shutdown_teardown_done = True
