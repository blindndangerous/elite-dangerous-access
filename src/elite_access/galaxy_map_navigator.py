"""Keyboard-first 3D Galaxy Map exploration model, anchor directions, and clipboard copy."""
from __future__ import annotations

from collections.abc import Callable
import ctypes
from ctypes import wintypes
import math
import sys
import threading
import time
from typing import Any

from native.hubs.data_flow.models import GalaxyMapCameraView, GalaxyMapSnapshot, GalaxyMapStarView

from .i18n import is_korean, pick

SCOOPABLE_CLASSES: frozenset[str] = frozenset({'O', 'B', 'A', 'F', 'G', 'K', 'M'})
SORT_MODES: tuple[str, ...] = ('camera', 'anchor')
FILTER_MODES: tuple[str, ...] = ('all', 'scoopable', 'special')
DIRECTION_MODES: tuple[str, ...] = ('camera', 'galactic')

_DEFAULT_SETTLE_SECONDS = 0.14
_DEFAULT_STAR_CAP = 1500
_STREAM_WAIT_MAX_S = 0.35
_STREAM_USABLE_STARS = 5
_PAN_TICKER_INTERVAL_S = 1.15
_PAN_TICKER_SECTOR_MIN_S = 0.50
_PAN_TICKER_MIN_DIST_LY = 10.0
_ZOOM_TICKER_INTERVAL_S = 0.40
_ZOOM_TICKER_MIN_DELTA_LY = 1.0
_ZOOM_TICKER_MIN_RATIO = 1.12
_ZOOM_SETTLE_MIN_DELTA_LY = 1.0
_ZOOM_SETTLE_MIN_RATIO = 1.08
_SHORT_MOVE_OMIT_CONTEXT_LY = 100.0
_ACTIVE_STEP_GRACE_S = 4.0
_POST_SNAP_SETTLE_SUPPRESS_S = 0.9
_POST_SNAP_MANUAL_PAN_EXIT_LY = 3.0
_PIVOT_MOVE_EPS_LY = 0.15
_ANGLE_MOVE_EPS_DEG = 0.6
_ZOOM_MOVE_EPS_LY = 0.5
_ZOOMED_OUT_OVERVIEW_MIN_ZOOM_LY = 450.0
_ZOOMED_OUT_OVERVIEW_MAX_RENDER = 40
_ZOOMED_OUT_NEAREST_STAR_LY = 200.0
_LOCAL_STAR_MAX_RADIUS_MIN_LY = 120.0
_LOCAL_STAR_MAX_RADIUS_ZOOM_MULT = 2.5
_LOCAL_STAR_MAX_RADIUS_CAP_LY = 900.0
_CAMERA_CONTEXT_MIN_ANCHOR_DIST_LY = 100.0

_CF_UNICODETEXT = 13
_GMEM_MOVEABLE = 0x0002
_CLIPBOARD_DLLS: tuple[Any, Any] | None = None


def _get_clipboard_dlls():
    """Return lazily bound 64-bit-safe user32/kernel32 clipboard DLL handles."""
    global _CLIPBOARD_DLLS
    if _CLIPBOARD_DLLS is not None:
        return _CLIPBOARD_DLLS
    user32 = ctypes.WinDLL('user32', use_last_error=True)
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)

    kernel32.GlobalAlloc.argtypes = (wintypes.UINT, ctypes.c_size_t)
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = (wintypes.HGLOBAL,)
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = (wintypes.HGLOBAL,)
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalFree.argtypes = (wintypes.HGLOBAL,)
    kernel32.GlobalFree.restype = wintypes.HGLOBAL

    user32.OpenClipboard.argtypes = (wintypes.HWND,)
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.argtypes = ()
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.SetClipboardData.argtypes = (wintypes.UINT, wintypes.HANDLE)
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.CloseClipboard.argtypes = ()
    user32.CloseClipboard.restype = wintypes.BOOL

    _CLIPBOARD_DLLS = (user32, kernel32)
    return _CLIPBOARD_DLLS


def copy_text_to_clipboard(text: str) -> bool:
    """Copy Unicode *text* onto the Windows clipboard cleanly via ctypes."""
    if not isinstance(text, str) or not text or sys.platform != 'win32':
        return False
    user32, kernel32 = _get_clipboard_dlls()
    data = (text + '\x00').encode('utf-16-le')
    h_mem = kernel32.GlobalAlloc(_GMEM_MOVEABLE, len(data))
    if not h_mem:
        return False
    ptr = kernel32.GlobalLock(h_mem)
    if not ptr:
        kernel32.GlobalFree(h_mem)
        return False
    try:
        ctypes.memmove(ptr, data, len(data))
    finally:
        kernel32.GlobalUnlock(h_mem)

    opened = False
    for _ in range(10):
        if user32.OpenClipboard(None):
            opened = True
            break
        time.sleep(0.01)
    if not opened:
        kernel32.GlobalFree(h_mem)
        return False
    try:
        user32.EmptyClipboard()
        if not user32.SetClipboardData(_CF_UNICODETEXT, h_mem):
            kernel32.GlobalFree(h_mem)
            return False
        # Windows owns h_mem after SetClipboardData succeeds.
        return True
    finally:
        user32.CloseClipboard()


def is_scoopable_star_class(star_class: str) -> bool:
    return bool(star_class) and star_class.strip().upper() in SCOOPABLE_CLASSES


def star_matches_filter(star: GalaxyMapStarView, filter_mode: str) -> bool:
    cls_up = star.star_class.strip().upper()
    if filter_mode == 'scoopable':
        return cls_up in SCOOPABLE_CLASSES
    if filter_mode == 'special':
        return bool(cls_up) and cls_up not in SCOOPABLE_CLASSES
    return True


def _format_ly(val: float) -> str:
    av = abs(val)
    if av >= 100.0:
        return f'{round(av):.0f}'
    return f'{av:.1f}'.rstrip('0').rstrip('.')


def _format_zoom_label(zoom_ly: float, *, direction: str = '') -> str:
    z_txt = _format_ly(zoom_ly)
    overview_tag = (
        pick(', 은하 시야', ', galactic view')
        if zoom_ly >= _ZOOMED_OUT_OVERVIEW_MIN_ZOOM_LY
        else ''
    )
    if direction == 'in':
        return pick(f'줌 인 {z_txt}광년{overview_tag}', f'Zoom in {z_txt} ly{overview_tag}')
    if direction == 'out':
        return pick(f'줌 아웃 {z_txt}광년{overview_tag}', f'Zoom out {z_txt} ly{overview_tag}')
    return pick(f'줌 {z_txt}광년{overview_tag}', f'Zoom {z_txt} ly{overview_tag}')


def format_relative_direction(
    origin: tuple[float, float, float],
    target: tuple[float, float, float],
    camera: GalaxyMapCameraView,
    *,
    mode: str = 'camera',
    min_axis_ly: float = 1.0,
) -> tuple[float, str]:
    """Return ``(distance_ly, localized_direction_text)`` from *origin* to *target*."""
    dx = target[0] - origin[0]
    dy = target[1] - origin[1]
    dz = target[2] - origin[2]
    dist = math.sqrt(dx * dx + dy * dy + dz * dz)
    if dist < 0.05:
        return dist, pick('현재 위치', 'current location')

    if mode == 'galactic':
        axes: list[tuple[float, str, str]] = [
            (dz, pick('은하 중심', 'coreward'), pick('은하 외곽', 'rimward')),
            (dx, pick('은하 동', 'galactic east'), pick('은하 서', 'galactic west')),
            (dy, pick('은하면 위', 'galactic north'), pick('은하면 아래', 'galactic south')),
        ]
    else:
        fx, fy, fz = camera.forward_xz
        if (fx * fx + fz * fz) < 1e-6:
            yaw_rad = math.radians(camera.yaw_deg)
            fx, fz = math.sin(yaw_rad), math.cos(yaw_rad)
        rx, ry, rz = camera.right_vec
        if (rx * rx + rz * rz) < 1e-6:
            yaw_rad = math.radians(camera.yaw_deg)
            rx, rz = math.cos(yaw_rad), -math.sin(yaw_rad)
        fb = dx * fx + dy * fy + dz * fz
        lr = dx * rx + dy * ry + dz * rz
        ud = dy
        axes = [
            (fb, pick('앞', 'front'), pick('뒤', 'back')),
            (lr, pick('오른쪽', 'right'), pick('왼쪽', 'left')),
            (ud, pick('위', 'up'), pick('아래', 'down')),
        ]

    parts = [
        f'{pos_lbl if val > 0 else neg_lbl} {_format_ly(val)}'
        for val, pos_lbl, neg_lbl in axes
        if abs(val) >= min_axis_ly
    ]
    if not parts:
        # Ensure non-zero sub-1-ly deltas still report their dominant axis.
        dom_val, pos_lbl, neg_lbl = max(axes, key=lambda item: abs(item[0]))
        parts = [f'{pos_lbl if dom_val >= 0 else neg_lbl} {_format_ly(dom_val)}']
    return dist, ' '.join(parts)


def format_star_brief(
    star: GalaxyMapStarView,
    *,
    index: int,
    total: int,
    anchor_pos: tuple[float, float, float],
    camera: GalaxyMapCameraView,
    direction_mode: str,
    prefix: str = '',
) -> str:
    """Format a concise NVDA-friendly one-line announcement for a stepped star."""
    cls_part = _format_star_class(star.star_class)
    dist, dir_text = format_relative_direction(
        anchor_pos, star.star_pos, camera, mode=direction_mode, min_axis_ly=1.0,
    )
    if dist < 0.05:
        dist_dir = pick('현재 위치', 'current location')
    else:
        dist_dir = pick(f'{_format_ly(dist)}광년, {dir_text}', f'{_format_ly(dist)} ly, {dir_text}')
    head = f'{prefix} ' if prefix else ''
    return f'{head}{index + 1}/{total} {star.star_system}, {cls_part}, {dist_dir}'


def _format_star_class(star_class: str) -> str:
    if not star_class:
        return pick('항성형 미상', 'Unknown class')
    if is_scoopable_star_class(star_class):
        return pick(f'{star_class}형 주유 가능', f'Class {star_class} scoopable')
    return pick(f'{star_class}형', f'Class {star_class}')


def _camera_signature(cam: GalaxyMapCameraView) -> tuple[float, float, float, float, float, float]:
    return (
        cam.pivot_pos[0],
        cam.pivot_pos[1],
        cam.pivot_pos[2],
        cam.yaw_deg,
        cam.pitch_deg,
        cam.zoom,
    )


def _camera_moved(
    prev_sig: tuple[float, float, float, float, float, float],
    cur_sig: tuple[float, float, float, float, float, float],
) -> bool:
    dp = math.dist(prev_sig[:3], cur_sig[:3])
    if dp >= _PIVOT_MOVE_EPS_LY:
        return True
    dyaw = abs(prev_sig[3] - cur_sig[3])
    dpitch = abs(prev_sig[4] - cur_sig[4])
    dzoom = abs(prev_sig[5] - cur_sig[5])
    return dyaw >= _ANGLE_MOVE_EPS_DEG or dpitch >= _ANGLE_MOVE_EPS_DEG or dzoom >= _ZOOM_MOVE_EPS_LY


def _is_zoomed_out_overview(snap: GalaxyMapSnapshot) -> bool:
    """Return True when Elite's camera zoom exceeds local-star LOD streaming."""
    if snap.camera.zoom < _ZOOMED_OUT_OVERVIEW_MIN_ZOOM_LY:
        return False
    if not snap.stars:
        return True
    if snap.active_render_count <= _ZOOMED_OUT_OVERVIEW_MAX_RENDER:
        return True
    min_cam_dist = min(math.dist(snap.camera.pivot_pos, s.star_pos) for s in snap.stars)
    return min_cam_dist >= _ZOOMED_OUT_NEAREST_STAR_LY


def _is_streaming_incomplete(snap: GalaxyMapSnapshot) -> bool:
    """True while Stellar Forge has reserved render slots that are not yet populated."""
    if snap.active_render_count <= 0 or _is_zoomed_out_overview(snap):
        return False
    cap = getattr(snap, 'max_stars', None)
    star_cap = cap if (type(cap) is int and cap > 0) else _DEFAULT_STAR_CAP
    expected = min(snap.active_render_count, star_cap)
    return len(snap.stars) < expected


def _visible_local_stars(snap: GalaxyMapSnapshot) -> tuple[GalaxyMapStarView, ...]:
    """Filter out distant galactic landmarks (e.g. Rohini 7,694 ly away) in local zoom view."""
    if not snap.stars or _is_zoomed_out_overview(snap):
        return snap.stars
    max_dist = min(
        _LOCAL_STAR_MAX_RADIUS_CAP_LY,
        max(_LOCAL_STAR_MAX_RADIUS_MIN_LY, float(snap.camera.zoom) * _LOCAL_STAR_MAX_RADIUS_ZOOM_MULT),
    )
    piv = snap.camera.pivot_pos
    return tuple(s for s in snap.stars if math.dist(piv, s.star_pos) <= max_dist)


def _needs_streaming_wait(snap: GalaxyMapSnapshot) -> bool:
    """True when render slots are reserved but too few local stars have hydrated to announce yet."""
    return _is_streaming_incomplete(snap) and len(_visible_local_stars(snap)) < _STREAM_USABLE_STARS


class GalaxyMapNavigator:
    """Stateful Galaxy Map star-stepper, filter/sort controller, and clipboard assistant."""

    def __init__(
        self,
        *,
        settle_seconds: float = _DEFAULT_SETTLE_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        clipboard_writer: Callable[[str], bool] = copy_text_to_clipboard,
    ) -> None:
        self._lock = threading.RLock()
        self._settle_seconds = max(0.05, float(settle_seconds))
        self._clock = clock
        self._clipboard_writer = clipboard_writer
        self._active = False
        self._sort_mode = SORT_MODES[0]
        self._filter_mode = FILTER_MODES[0]
        self._direction_mode = DIRECTION_MODES[0]
        self._anchor_pos: tuple[float, float, float] | None = None
        self._anchor_name: str = ''
        self._reset_motion_locked(clear_snapshot=True)

    def _reset_motion_locked(self, *, clear_snapshot: bool) -> None:
        if clear_snapshot:
            self._latest_raw = self._settled = None
            self._items = ()
            self._index = 0
            self._last_move_mono = 0.0
        self._last_cam_sig = self._last_context_pivot = self._last_pan_tick_pivot = None
        self._last_settled_zoom = self._post_snap = None
        self._camera_moving = self._pending_initial = False
        self._last_announced_sector = self._last_pan_tick_sector = ''
        self._stream_wait_start = self._last_pan_tick_mono = self._last_pan_tick_zoom = self._last_step_mono = 0.0
        self._stream_prev_count = -1
        self._settled_addrs = frozenset()

    def reset(self) -> None:
        with self._lock:
            self._active = False
            self._reset_motion_locked(clear_snapshot=True)

    def set_map_active(self, active: bool) -> None:
        with self._lock:
            now_active = bool(active)
            if now_active and not self._active:
                self._active = True
                self._reset_motion_locked(clear_snapshot=False)
                self._pending_initial = True
            elif not now_active and self._active:
                self.reset()

    def set_anchor(
        self,
        *,
        star_pos: tuple[float, float, float] | list[float] | None,
        star_system: str | None = None,
    ) -> None:
        pos: tuple[float, float, float] | None = None
        if isinstance(star_pos, (tuple, list)) and len(star_pos) == 3:
            try:
                vals = (float(star_pos[0]), float(star_pos[1]), float(star_pos[2]))
                if all(math.isfinite(c) for c in vals):
                    pos = vals
            except (TypeError, ValueError):
                pos = None
        with self._lock:
            self._anchor_pos = pos
            self._anchor_name = star_system.strip() if isinstance(star_system, str) else ''

    def status(self) -> dict[str, Any]:
        with self._lock:
            cur = self._items[self._index] if (self._items and 0 <= self._index < len(self._items)) else None
            cam_sec = self._settled.camera.camera_sector if self._settled is not None else ''
            zoom_overview = _is_zoomed_out_overview(self._settled) if self._settled is not None else False
            return {
                'active': self._active,
                'sort_mode': self._sort_mode,
                'filter_mode': self._filter_mode,
                'direction_mode': self._direction_mode,
                'item_count': len(self._items),
                'index': self._index if self._items else None,
                'current_system': cur.star_system if cur is not None else None,
                'active_render_count': self._settled.active_render_count if self._settled is not None else 0,
                'camera_moving': self._camera_moving,
                'camera_sector': cam_sec,
                'camera_zoom_ly': round(self._settled.camera.zoom, 1) if self._settled is not None else None,
                'zoomed_out_overview': zoom_overview,
            }

    def _effective_anchor_locked(self, snap: GalaxyMapSnapshot) -> tuple[float, float, float]:
        return self._anchor_pos if self._anchor_pos is not None else snap.camera.pivot_pos

    def _rebuild_items_locked(self, snap: GalaxyMapSnapshot, *, preserve_addr: int | None = None) -> None:
        filtered = [s for s in _visible_local_stars(snap) if star_matches_filter(s, self._filter_mode)]
        anchor = self._effective_anchor_locked(snap)
        ref = anchor if self._sort_mode == 'anchor' else snap.camera.pivot_pos
        filtered.sort(key=lambda s: (math.dist(ref, s.star_pos), s.star_system))
        self._items = tuple(filtered)
        if not self._items:
            self._index = 0
            return
        if preserve_addr is not None:
            for idx, item in enumerate(self._items):
                if item.system_address == preserve_addr:
                    self._index = idx
                    return
        self._index = 0

    def _maybe_format_pan_ticker_locked(self, snap: GalaxyMapSnapshot, now: float) -> str | None:
        elapsed_tick = now - self._last_pan_tick_mono
        cur_sec = (snap.camera.camera_sector or '').strip()
        sec_changed = bool(cur_sec) and cur_sec != self._last_pan_tick_sector
        pivot_delta = (
            math.dist(self._last_pan_tick_pivot, snap.camera.pivot_pos)
            if self._last_pan_tick_pivot is not None
            else 0.0
        )
        prev_zoom = self._last_pan_tick_zoom
        zoom_delta = abs(snap.camera.zoom - prev_zoom)
        zoom_ratio = (
            (max(snap.camera.zoom, 1.0) / max(prev_zoom, 1.0))
            if prev_zoom > 0.0
            else 1.0
        )
        zoom_changed = zoom_delta >= _ZOOM_TICKER_MIN_DELTA_LY and (
            zoom_ratio >= _ZOOM_TICKER_MIN_RATIO or zoom_ratio <= (1.0 / _ZOOM_TICKER_MIN_RATIO)
        )
        is_pan = pivot_delta >= _PAN_TICKER_MIN_DIST_LY
        should_tick = (
            (is_pan and elapsed_tick >= _PAN_TICKER_INTERVAL_S)
            or (sec_changed and elapsed_tick >= _PAN_TICKER_SECTOR_MIN_S and pivot_delta >= _PAN_TICKER_MIN_DIST_LY)
            or (not is_pan and zoom_changed and elapsed_tick >= _ZOOM_TICKER_INTERVAL_S)
        )
        if not should_tick:
            return None
        self._last_pan_tick_mono = now
        self._last_pan_tick_pivot = snap.camera.pivot_pos
        self._last_pan_tick_zoom = snap.camera.zoom
        if cur_sec:
            self._last_pan_tick_sector = cur_sec
        if is_pan:
            if self._anchor_pos is not None:
                dist_ly = _format_ly(math.dist(self._anchor_pos, snap.camera.pivot_pos))
                if cur_sec:
                    return pick(f'{dist_ly}광년, {cur_sec}', f'{dist_ly} ly, {cur_sec}')
                return pick(f'{dist_ly}광년', f'{dist_ly} ly')
            if cur_sec:
                return pick(f'구역 {cur_sec}', f'Sector {cur_sec}')
            return pick(f'{_format_ly(pivot_delta)}광년 이동', f'Moved {_format_ly(pivot_delta)} ly')
        z_dir = 'in' if snap.camera.zoom < prev_zoom else 'out'
        return _format_zoom_label(snap.camera.zoom, direction=z_dir)

    def consume_snapshot(self, snap: GalaxyMapSnapshot) -> str | None:
        """Accept a background GalaxyMapSnapshot, waiting briefly for star streaming."""
        now = float(self._clock())
        with self._lock:
            if not self._active:
                self._latest_raw = snap
                return None
            if self._post_snap is not None:
                snap_addr, snap_pos, snap_until, seen_sel = self._post_snap
                sel_addr = snap.camera.selected_system_address
                panned_away = snap_pos is not None and math.dist(snap.camera.pivot_pos, snap_pos) > _POST_SNAP_MANUAL_PAN_EXIT_LY
                if now >= snap_until or (seen_sel and sel_addr != snap_addr) or (sel_addr == snap_addr and panned_away):
                    self._post_snap = None
                elif sel_addr == snap_addr:
                    self._post_snap = (snap_addr, snap_pos, snap_until, True)
                    self._latest_raw = self._settled = snap
                    self._settled_addrs = frozenset(s.system_address for s in snap.stars)
                    self._last_cam_sig, self._last_move_mono = _camera_signature(snap.camera), now
                    self._camera_moving = self._pending_initial = False
                    self._stream_wait_start, self._stream_prev_count = 0.0, -1
                    self._last_settled_zoom, self._last_context_pivot = float(snap.camera.zoom), snap.camera.pivot_pos
                    sec = (snap.camera.camera_sector or '').strip()
                    if sec:
                        self._last_announced_sector = sec
                    self._rebuild_items_locked(snap, preserve_addr=snap_addr)
                    return None
                else:
                    return None
            self._latest_raw = snap

            def _commit_settled(*, is_initial: bool) -> str:
                self._settled = snap
                self._settled_addrs = frozenset(s.system_address for s in snap.stars)
                self._camera_moving = False
                self._pending_initial = False
                self._stream_wait_start = 0.0
                self._stream_prev_count = -1
                self._last_step_mono = 0.0
                self._rebuild_items_locked(snap)
                return self._format_settle_summary_locked(is_initial=is_initial)

            sig = _camera_signature(snap.camera)
            if self._last_cam_sig is None:
                self._last_cam_sig = sig
                self._last_move_mono = now
                if self._pending_initial:
                    if _needs_streaming_wait(snap):
                        self._stream_wait_start = now
                        self._stream_prev_count = len(_visible_local_stars(snap))
                        return None
                    return _commit_settled(is_initial=True)
                return None

            if _camera_moved(self._last_cam_sig, sig):
                was_moving = self._camera_moving
                prev_sig = self._last_cam_sig
                self._last_cam_sig = sig
                self._last_move_mono = now
                self._camera_moving = True
                self._stream_wait_start = 0.0
                self._stream_prev_count = -1
                if not was_moving:
                    self._last_pan_tick_mono = now
                    self._last_pan_tick_pivot = (prev_sig[0], prev_sig[1], prev_sig[2])
                    self._last_pan_tick_zoom = prev_sig[5]
                    self._last_pan_tick_sector = self._last_announced_sector
                    return None
                return self._maybe_format_pan_ticker_locked(snap, now)

            if self._pending_initial or (
                self._camera_moving and (now - self._last_move_mono) >= self._settle_seconds
            ):
                if _needs_streaming_wait(snap):
                    local_count = len(_visible_local_stars(snap))
                    if self._stream_wait_start <= 0.0:
                        self._stream_wait_start = now
                        self._stream_prev_count = local_count
                        return None
                    if (now - self._stream_wait_start) < _STREAM_WAIT_MAX_S:
                        if local_count > self._stream_prev_count:
                            self._stream_prev_count = local_count
                            return None
                        if local_count == 0:
                            return None
                return _commit_settled(is_initial=self._pending_initial)

            # Stationary post-settle refresh: absorb late-arriving stars or filter changes.
            if not self._camera_moving and not self._pending_initial and self._settled is not None:
                new_addrs = frozenset(s.system_address for s in snap.stars)
                if new_addrs == self._settled_addrs:
                    return None
                prev_local = len(_visible_local_stars(self._settled))
                new_local = len(_visible_local_stars(snap))
                if _is_streaming_incomplete(snap) and new_local <= prev_local:
                    return None
                was_stepping = self._index > 0 or (
                    self._last_step_mono > 0.0 and (now - self._last_step_mono) < _ACTIVE_STEP_GRACE_S
                )
                cur_addr = (
                    self._items[self._index].system_address
                    if (self._items and 0 <= self._index < len(self._items))
                    else None
                )
                self._settled = snap
                self._settled_addrs = new_addrs
                self._rebuild_items_locked(snap, preserve_addr=cur_addr)
                if prev_local == 0 and new_local > 0:
                    self._index = 0
                    self._last_step_mono = 0.0
                    return self._format_settle_summary_locked(is_initial=False)
                if not was_stepping and prev_local > 0 and new_local >= prev_local * 2 and (new_local - prev_local) >= 5:
                    self._index = 0
                    return self._format_settle_summary_locked(is_initial=False)
                if prev_local > 0 and new_local == 0 and not _is_streaming_incomplete(snap):
                    return self._format_settle_summary_locked(is_initial=False)
            return None

    def refresh_snapshot(self, snap: GalaxyMapSnapshot | None, *, force_context: bool = False) -> str:
        """Immediately rebuild the navigation list from *snap* (manual Alt+R)."""
        with self._lock:
            if snap is None:
                return pick(
                    '은하 지도 데이터를 아직 읽지 못했습니다. 은하 지도 화면인지 확인하세요.',
                    'Could not read Galaxy Map data. Make sure the Galaxy Map is open.',
                )
            self._latest_raw = snap
            self._settled = snap
            self._settled_addrs = frozenset(s.system_address for s in snap.stars)
            self._last_cam_sig = _camera_signature(snap.camera)
            self._last_move_mono = float(self._clock())
            self._camera_moving = False
            self._pending_initial = False
            self._stream_wait_start = 0.0
            self._stream_prev_count = -1
            self._last_step_mono = 0.0
            self._post_snap = None
            self._rebuild_items_locked(snap)
            return self._format_settle_summary_locked(is_initial=False, force_context=force_context)

    def needs_initial_snapshot(self) -> bool:
        with self._lock:
            return self._settled is None

    def needs_refresh_for_step(self) -> bool:
        """True when stepping/selecting should pull a fresh snapshot instead of using stale state."""
        with self._lock:
            return (
                self._settled is None
                or self._camera_moving
                or self._pending_initial
                or (not self._settled.stars and self._settled.active_render_count > 0)
                or (not _visible_local_stars(self._settled) and _is_streaming_incomplete(self._settled))
            )

    def current_star(self) -> GalaxyMapStarView | None:
        """Return the currently focused star in the settled navigation list, if any."""
        with self._lock:
            if self._items and 0 <= self._index < len(self._items):
                return self._items[self._index]
            return None

    def note_star_selected(
        self,
        system_address: int,
        *,
        star_pos: tuple[float, float, float] | None = None,
    ) -> None:
        """Record a completed reticle snap so post-snap arrival stays silent and disarmed."""
        addr = int(system_address)
        with self._lock:
            pos = star_pos
            if pos is None:
                pool = self._items or (self._settled.stars if self._settled is not None else ())
                pos = next((s.star_pos for s in pool if s.system_address == addr), None)
            self._post_snap = (addr, pos, float(self._clock()) + _POST_SNAP_SETTLE_SUPPRESS_S, False)
            self._camera_moving = False
            self._pending_initial = False
            self._stream_wait_start = 0.0
            self._stream_prev_count = -1

    def has_unsnapped_target(self) -> bool:
        """True when a star is focused and is not already the game's selected system."""
        with self._lock:
            if not (self._items and 0 <= self._index < len(self._items)):
                return False
            cur_addr = self._items[self._index].system_address
            if self._post_snap is not None and self._post_snap[0] == cur_addr and float(self._clock()) < self._post_snap[2]:
                return False
            latest = self._latest_raw if self._latest_raw is not None else self._settled
            if latest is None:
                return True
            sel_addr = latest.camera.selected_system_address
            return sel_addr is None or sel_addr != cur_addr

    def _format_camera_context_locked(
        self,
        snap: GalaxyMapSnapshot,
        *,
        is_initial: bool = False,
        force_context: bool = False,
    ) -> str:
        """Summarize camera distance/direction from ship anchor plus current galactic sector."""
        sec = (snap.camera.camera_sector or '').strip()
        overview = _is_zoomed_out_overview(snap)
        sector_changed = bool(sec) and sec != self._last_announced_sector
        move_dist = (
            math.dist(self._last_context_pivot, snap.camera.pivot_pos)
            if self._last_context_pivot is not None
            else float('inf')
        )
        long_move = move_dist >= _SHORT_MOVE_OMIT_CONTEXT_LY
        local_stars = _visible_local_stars(snap)
        truly_empty = (not local_stars) and not _is_streaming_incomplete(snap)
        need_context = bool(is_initial or force_context or overview or sector_changed or long_move or truly_empty)
        if not need_context:
            if sec:
                self._last_announced_sector = sec
            return ''

        parts: list[str] = []
        far_camera = False
        if self._anchor_pos is not None:
            cam_dist, cam_dir = format_relative_direction(
                self._anchor_pos,
                snap.camera.pivot_pos,
                snap.camera,
                mode=self._direction_mode,
                min_axis_ly=1.0,
            )
            if cam_dist >= _CAMERA_CONTEXT_MIN_ANCHOR_DIST_LY:
                far_camera = True
                anchor_lbl = (
                    pick(f'{self._anchor_name}에서', f'from {self._anchor_name}')
                    if self._anchor_name
                    else pick('현재 성계에서', 'from current system')
                )
                parts.append(
                    pick(
                        f'카메라 위치: {anchor_lbl} {_format_ly(cam_dist)}광년 {cam_dir}',
                        f'Camera {_format_ly(cam_dist)} ly {cam_dir} {anchor_lbl}',
                    )
                )
        if sec and (is_initial or force_context or far_camera or overview or not local_stars or sector_changed or long_move):
            parts.append(pick(f'구역 {sec}', f'Sector {sec}'))
        self._last_context_pivot = snap.camera.pivot_pos
        if sec:
            self._last_announced_sector = sec
        if not parts:
            return ''
        return ', '.join(parts) + '. '

    def _format_settle_summary_locked(self, *, is_initial: bool, force_context: bool = False) -> str:
        snap = self._settled
        if snap is None:
            return pick(
                '주변 성계가 없습니다. X로 줌 아웃하거나 W, A, S, D로 카메라를 움직인 뒤 Left Alt+R로 새로고침하세요.',
                'No stars visible nearby. Zoom out with X or move the camera with W, A, S, D, then press Left Alt+R.',
            )
        local_stars = _visible_local_stars(snap)
        cam_ctx = self._format_camera_context_locked(snap, is_initial=is_initial, force_context=force_context)
        emitting_overview = (
            (not local_stars and snap.camera.zoom >= _ZOOMED_OUT_OVERVIEW_MIN_ZOOM_LY)
            or (bool(self._items) and _is_zoomed_out_overview(snap))
        )
        zoom_ctx = ''
        if not emitting_overview:
            if force_context:
                zoom_ctx = _format_zoom_label(snap.camera.zoom) + '. '
            elif not is_initial and self._last_settled_zoom is not None and self._last_settled_zoom > 0.0:
                dz = abs(snap.camera.zoom - self._last_settled_zoom)
                zr = max(snap.camera.zoom, 1.0) / max(self._last_settled_zoom, 1.0)
                if dz >= _ZOOM_SETTLE_MIN_DELTA_LY and (
                    zr >= _ZOOM_SETTLE_MIN_RATIO or zr <= (1.0 / _ZOOM_SETTLE_MIN_RATIO)
                ):
                    z_dir = 'in' if snap.camera.zoom < self._last_settled_zoom else 'out'
                    zoom_ctx = _format_zoom_label(snap.camera.zoom, direction=z_dir) + '. '
        self._last_settled_zoom = float(snap.camera.zoom)
        if not local_stars:
            if snap.camera.zoom >= _ZOOMED_OUT_OVERVIEW_MIN_ZOOM_LY:
                return pick(
                    f'{cam_ctx}원거리 줌 아웃 상태(줌 {_format_ly(snap.camera.zoom)}광년)라 주변 성계가 로드되지 않았습니다. '
                    'Z 키로 줌 인하거나 W, A, S, D로 이동 후 Left Alt+R로 새로고침하세요.',
                    f'{cam_ctx}Zoomed out too far ({_format_ly(snap.camera.zoom)} ly), so nearby stars are not loaded. '
                    'Hold Z to zoom in or pan with W, A, S, D, then press Left Alt+R.',
                )
            if _is_streaming_incomplete(snap) or (not snap.stars and snap.active_render_count > 0):
                return pick(
                    f'{cam_ctx}{zoom_ctx}주변 성계 불러오는 중',
                    f'{cam_ctx}{zoom_ctx}Loading nearby stars',
                )
            return pick(
                f'{cam_ctx}{zoom_ctx}주변 성계가 없습니다. X로 줌 아웃하거나 W, A, S, D로 카메라를 움직인 뒤 Left Alt+R로 새로고침하세요.',
                f'{cam_ctx}{zoom_ctx}No stars visible nearby. Zoom out with X or move the camera with W, A, S, D, then press Left Alt+R.',
            )
        if not self._items:
            return pick(
                f'{cam_ctx}{zoom_ctx}주변 {len(local_stars)}개 성계 중 현재 필터 조건에 맞는 성계가 없습니다.',
                f'{cam_ctx}{zoom_ctx}None of the {len(local_stars)} nearby stars match the current filter.',
            )
        anchor = self._effective_anchor_locked(snap)
        first_line = format_star_brief(
            self._items[0],
            index=0,
            total=len(self._items),
            anchor_pos=anchor,
            camera=snap.camera,
            direction_mode=self._direction_mode,
        )
        if _is_zoomed_out_overview(snap):
            return pick(
                f'{cam_ctx}원거리 줌 아웃 상태(줌 {_format_ly(snap.camera.zoom)}광년)라 주변 성계 대신 은하 표식 '
                f'{len(self._items)}개만 표시됩니다. Z 키로 줌 인하면 카메라 주변 성계들이 나타납니다. {first_line}',
                f'{cam_ctx}Zoomed out too far ({_format_ly(snap.camera.zoom)} ly); only {len(self._items)} galactic '
                f'landmarks are loaded instead of local stars. Hold Z to zoom in for nearby systems. {first_line}',
            )
        if is_initial:
            return pick(
                f'{cam_ctx}{zoom_ctx}은하 지도 탐색 준비, 주변 {len(self._items)}개 성계. {first_line}',
                f'{cam_ctx}{zoom_ctx}Galaxy Map navigator ready, {len(self._items)} stars. {first_line}',
            )
        return pick(
            f'{cam_ctx}{zoom_ctx}{len(self._items)}개. {first_line}',
            f'{cam_ctx}{zoom_ctx}{len(self._items)} stars. {first_line}',
        )

    def _empty_message_locked(self) -> str:
        if self._settled is None:
            return pick(
                '아직 성계 스냅샷이 없습니다. Left Alt+R로 불러오세요.',
                'No star snapshot loaded yet. Press Left Alt+R to refresh.',
            )
        local_stars = _visible_local_stars(self._settled)
        if not local_stars:
            if self._settled.camera.zoom >= _ZOOMED_OUT_OVERVIEW_MIN_ZOOM_LY:
                return pick(
                    '원거리 줌 아웃 상태라 주변 성계가 없습니다. Z 키로 줌 인하거나 이동하세요.',
                    'Zoomed out too far for nearby stars. Hold Z to zoom in or pan elsewhere.',
                )
            if _is_streaming_incomplete(self._settled) or (
                not self._settled.stars and self._settled.active_render_count > 0
            ):
                return pick(
                    '주변 성계 불러오는 중입니다. 잠시 후 다시 누르세요.',
                    'Loading nearby stars. Try again shortly.',
                )
            return pick(
                '현재 화면 주변에 성계가 없습니다. X로 줌 아웃하거나 이동하세요.',
                'No stars around the camera. Zoom out with X or pan elsewhere.',
            )
        return pick(
            f'주변 {len(local_stars)}개 중 필터에 맞는 성계가 없습니다. Left Alt+F로 필터를 바꾸세요.',
            f'No matching stars out of {len(local_stars)} nearby. Press Left Alt+F to change filter.',
        )

    def step(self, delta: int) -> str:
        """Move backward/forward through the settled star list (circular) and format speech."""
        with self._lock:
            snap = self._settled
            if snap is None or not self._items:
                return self._empty_message_locked()
            self._last_step_mono = float(self._clock())
            self._index = (self._index + int(delta)) % len(self._items)
            if self._post_snap is not None and self._items[self._index].system_address != self._post_snap[0]:
                self._post_snap = None
            anchor = self._effective_anchor_locked(snap)
            return format_star_brief(
                self._items[self._index],
                index=self._index,
                total=len(self._items),
                anchor_pos=anchor,
                camera=snap.camera,
                direction_mode=self._direction_mode,
            )

    def _detail_lines_locked(self) -> tuple[str, ...]:
        """Build concise localized detail lines for the currently focused star."""
        snap = self._settled
        if snap is None or not self._items:
            return ()
        cam_live = self._latest_raw.camera if self._latest_raw is not None else snap.camera
        star = self._items[self._index]
        c_dist, c_dir = format_relative_direction(
            cam_live.pivot_pos, star.star_pos, cam_live, mode='camera', min_axis_ly=0.5,
        )
        cls_part = _format_star_class(star.star_class)
        src_note = (
            pick(' (절차 생성)', ' (procedural)')
            if star.name_source in ('region', 'procedural')
            else ''
        )
        head_line = f'{self._index + 1}/{len(self._items)} {star.star_system}{src_note}, {cls_part}'
        cam_line = (
            pick('카메라 중심과 거의 겹쳐 있습니다', 'At camera center')
            if c_dist < 1.0
            else pick(
                f'카메라에서 {_format_ly(c_dist)}광년, {c_dir}',
                f'{_format_ly(c_dist)} ly from camera, {c_dir}',
            )
        )
        lines = [head_line]
        if self._anchor_pos is not None:
            a_dist, a_dir = format_relative_direction(
                self._anchor_pos, star.star_pos, cam_live, mode=self._direction_mode, min_axis_ly=0.5,
            )
            anchor_label = (
                pick(f'{self._anchor_name}에서', f'from {self._anchor_name}')
                if self._anchor_name
                else pick('현재 성계에서', 'from current system')
            )
            anchor_line = (
                pick('현재 위치', 'Current location')
                if a_dist < 0.05
                else (
                    f'{anchor_label} {_format_ly(a_dist)}광년 {a_dir}'
                    if is_korean()
                    else f'{_format_ly(a_dist)} ly {a_dir} {anchor_label}'
                )
            )
            lines.append(anchor_line)
        lines.append(cam_line)
        sec = (cam_live.camera_sector or '').strip()
        if sec:
            lines.append(pick(f'카메라 구역: {sec}', f'Camera sector: {sec}'))
        return tuple(lines)

    def detail_lines(self) -> tuple[str, ...]:
        """Return concise localized lines for line-by-line review of the focused star."""
        with self._lock:
            return self._detail_lines_locked()

    def detail(self) -> str:
        """Describe the currently focused star plus anchor and camera-steering details."""
        with self._lock:
            lines = self._detail_lines_locked()
            if not lines:
                return self._empty_message_locked()
            return ', '.join(lines)

    def copy_current(self) -> tuple[bool, str]:
        """Copy the currently selected star name to clipboard for pasting into searchField."""
        with self._lock:
            snap = self._settled
            if snap is None or not self._items:
                return False, self._empty_message_locked()
            cam_live = self._latest_raw.camera if self._latest_raw is not None else snap.camera
            star = self._items[self._index]
            c_dist, c_dir = format_relative_direction(
                cam_live.pivot_pos, star.star_pos, cam_live, mode='camera', min_axis_ly=1.0,
            )
        ok = bool(self._clipboard_writer(star.star_system))
        if not ok:
            return False, pick(
                f'클립보드 복사 실패: {star.star_system}',
                f'Could not copy {star.star_system} to clipboard.',
            )
        if c_dist >= 5.0:
            return True, pick(
                f'복사됨: {star.star_system}. 검색창에 Ctrl+V 후 경로 설정하세요. (카메라에서 {_format_ly(c_dist)}광년 {c_dir})',
                f'Copied: {star.star_system}. Paste with Ctrl+V in Search to plot route. ({_format_ly(c_dist)} ly {c_dir} from camera)',
            )
        return True, pick(
            f'복사됨: {star.star_system}. 검색창에 Ctrl+V 후 경로 설정하세요.',
            f'Copied: {star.star_system}. Paste with Ctrl+V in Search to plot route.',
        )

    def cycle_filter(self) -> str:
        """Cycle ``all`` -> ``scoopable`` -> ``special`` and rebuild the active list."""
        with self._lock:
            next_idx = (FILTER_MODES.index(self._filter_mode) + 1) % len(FILTER_MODES)
            self._filter_mode = FILTER_MODES[next_idx]
            cur_addr = self._items[self._index].system_address if self._items else None
            if self._settled is not None:
                self._rebuild_items_locked(self._settled, preserve_addr=cur_addr)
            label = {
                'all': pick('전체 성계', 'All stars'),
                'scoopable': pick('주유 가능 성계 (KGBFOAM)', 'Fuel-scoopable (KGBFOAM)'),
                'special': pick('특수 항성 (중성자별·블랙홀·백색왜성 등)', 'Special stars (neutron, black hole, white dwarf)'),
            }[self._filter_mode]
            if self._settled is None:
                return pick(f'필터: {label}', f'Filter: {label}')
            if not self._items:
                return pick(
                    f'필터: {label}, 해당하는 성계가 없습니다',
                    f'Filter: {label}, no matching stars',
                )
            anchor = self._effective_anchor_locked(self._settled)
            first_line = format_star_brief(
                self._items[self._index],
                index=self._index,
                total=len(self._items),
                anchor_pos=anchor,
                camera=self._settled.camera,
                direction_mode=self._direction_mode,
            )
            return pick(
                f'필터: {label}, {len(self._items)}개. {first_line}',
                f'Filter: {label}, {len(self._items)} stars. {first_line}',
            )

    def toggle_sort(self) -> str:
        """Toggle sort between ``camera`` pivot distance and ``anchor`` system distance."""
        with self._lock:
            self._sort_mode = SORT_MODES[1] if self._sort_mode == SORT_MODES[0] else SORT_MODES[0]
            cur_addr = self._items[self._index].system_address if self._items else None
            if self._settled is not None:
                self._rebuild_items_locked(self._settled, preserve_addr=cur_addr)
            label = (
                pick('카메라 중심 거리순', 'Nearest to camera')
                if self._sort_mode == 'camera'
                else pick('현재 성계 거리순', 'Nearest to current system')
            )
            if self._settled is None or not self._items:
                return pick(f'정렬: {label}', f'Sort: {label}')
            anchor = self._effective_anchor_locked(self._settled)
            first_line = format_star_brief(
                self._items[self._index],
                index=self._index,
                total=len(self._items),
                anchor_pos=anchor,
                camera=self._settled.camera,
                direction_mode=self._direction_mode,
            )
            return pick(f'정렬: {label}. {first_line}', f'Sort: {label}. {first_line}')

    def toggle_direction_mode(self) -> str:
        """Toggle direction mode between ``camera`` relative and ``galactic`` cardinal."""
        with self._lock:
            self._direction_mode = DIRECTION_MODES[1] if self._direction_mode == DIRECTION_MODES[0] else DIRECTION_MODES[0]
            label = (
                pick('카메라 방향 기준 (앞뒤좌우)', 'Camera-relative directions')
                if self._direction_mode == 'camera'
                else pick('은하 절대 방위 (중심·외곽·동서)', 'Galactic cardinal directions')
            )
            if self._settled is None or not self._items:
                return pick(f'방향 기준: {label}', f'Direction mode: {label}')
            anchor = self._effective_anchor_locked(self._settled)
            cur_line = format_star_brief(
                self._items[self._index],
                index=self._index,
                total=len(self._items),
                anchor_pos=anchor,
                camera=self._settled.camera,
                direction_mode=self._direction_mode,
            )
            return pick(f'방향 기준: {label}. {cur_line}', f'Direction mode: {label}. {cur_line}')
