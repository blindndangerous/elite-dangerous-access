"""Offline regression tests for Galaxy Map 3D keyboard navigator, hotkeys, and anchor state."""
from __future__ import annotations

import math
import queue
import threading
import ctypes
from ctypes import wintypes
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from elite_access import galaxy_map_navigator as gmn, i18n
from elite_access.accessibility import AccessibilityEngine
from elite_access.dashboard import dashboard_help_text
from elite_access.dashboard_input import (
    DashboardKeyGate,
    GALAXY_MAP_HOTKEY_MAP,
    GALAXY_MAP_PLAIN_HOTKEY_MAP,
)
from elite_access.galaxy_map_navigator import (
    GalaxyMapNavigator,
    format_relative_direction,
    star_matches_filter,
)
from elite_access.launcher_controller import shortcut_help_text
from elite_access.protocol import Observation
from elite_access.runtime.galaxy_map_mixin import GalaxyMapRuntimeMixin
from native.hubs.data_flow.models import (
    GalaxyMapCameraView,
    GalaxyMapSnapshot,
    GalaxyMapStarView,
)


def _cam(
    *,
    pivot: tuple[float, float, float] = (-0.637, -16.0, 15.777),
    yaw_deg: float = 30.0,
    pitch_deg: float = 45.0,
    zoom: float = 110.65,
) -> GalaxyMapCameraView:
    yr = math.radians(yaw_deg)
    return GalaxyMapCameraView(
        pitch_deg=pitch_deg,
        yaw_deg=yaw_deg,
        zoom=zoom,
        pivot_pos=pivot,
        eye_pos=(pivot[0] - 20.0, pivot[1] + 20.0, pivot[2] - 20.0),
        right_vec=(math.cos(yr), 0.0, -math.sin(yr)),
        up_vec=(0.0, 1.0, 0.0),
        forward_vec=(math.sin(yr), -0.5, math.cos(yr)),
        forward_xz=(math.sin(yr), 0.0, math.cos(yr)),
    )


def _sample_snapshot(cam: GalaxyMapCameraView | None = None, *, empty: bool = False) -> GalaxyMapSnapshot:
    c = cam or _cam()
    if empty:
        return GalaxyMapSnapshot(captured_mono=1.0, build_id='test', camera=c, stars=(), active_render_count=0)
    stars = (
        GalaxyMapStarView(
            system_address=1,
            star_system='Carener',
            star_class='K',
            star_pos=(-5.0, -14.8, 12.0),
            name_source='catalog',
        ),
        GalaxyMapStarView(
            system_address=2,
            star_system='Core Sys Sector BA-A c0-29',
            star_class='G',
            star_pos=(3.0, -11.2, 23.0),
            name_source='region',
        ),
        GalaxyMapStarView(
            system_address=3,
            star_system="Jackson's Lighthouse",
            star_class='N',
            star_pos=(-40.0, 10.0, 60.0),
            name_source='catalog',
        ),
    )
    return GalaxyMapSnapshot(
        captured_mono=1.0,
        build_id='test',
        camera=c,
        stars=stars,
        active_render_count=len(stars),
    )


class GalaxyMapNavigatorTests(unittest.TestCase):
    def test_anchor_directions_camera_vs_galactic_bilingual(self) -> None:
        cam = _cam(yaw_deg=30.0)
        origin = (-15.375, -15.84375, -9.75)  # WISE J004945
        # Move strictly along camera forward_xz = (sin(30), 0, cos(30)) by +20 ly + 4 ly up
        yr = math.radians(30.0)
        target = (origin[0] + 20.0 * math.sin(yr), origin[1] + 4.0, origin[2] + 20.0 * math.cos(yr))

        for lang, expect_cam, expect_gal in (
            ('ko', ('앞', '위'), ('은하 중심', '은하 동', '은하면 위')),
            ('en', ('front', 'up'), ('coreward', 'galactic east', 'galactic north')),
        ):
            with i18n.use_language(lang):
                dist, cam_dir = format_relative_direction(origin, target, cam, mode='camera')
                self.assertAlmostEqual(dist, math.hypot(20.0, 4.0), places=2)
                for tok in expect_cam:
                    self.assertIn(tok, cam_dir)
                _, gal_dir = format_relative_direction(origin, target, cam, mode='galactic')
                for tok in expect_gal:
                    self.assertIn(tok, gal_dir)

    def test_settling_prevents_mid_motion_reshuffle_and_handles_void(self) -> None:
        now = [10.0]
        copied: list[str] = []
        nav = GalaxyMapNavigator(
            settle_seconds=0.45,
            clock=lambda: now[0],
            clipboard_writer=lambda text: copied.append(text) or True,
        )
        with i18n.use_language('en'):
            nav.set_anchor(star_pos=(-15.375, -15.84375, -9.75), star_system='WISE J004945')
            nav.set_map_active(True)

            # Initial arrival settles immediately once
            init_msg = nav.consume_snapshot(_sample_snapshot(_cam(pivot=(-0.637, -16.0, 15.777))))
            self.assertIsNotNone(init_msg)
            self.assertIn('Galaxy Map navigator ready', init_msg)
            self.assertIn('1/3 Carener', init_msg)

            # Camera moving: consume_snapshot returns None and does NOT reshuffle list!
            now[0] = 10.2
            self.assertIsNone(nav.consume_snapshot(_sample_snapshot(_cam(pivot=(10.0, -16.0, 30.0)), empty=True)))
            self.assertEqual(nav.status()['item_count'], 3)
            self.assertTrue(nav.status()['camera_moving'])

            # Still below settle_seconds -> holds old settled list
            now[0] = 10.5
            self.assertIsNone(nav.consume_snapshot(_sample_snapshot(_cam(pivot=(10.0, -16.0, 30.0)), empty=True)))

            # Past settle_seconds -> settles onto void message cleanly
            now[0] = 10.7
            void_msg = nav.consume_snapshot(_sample_snapshot(_cam(pivot=(10.0, -16.0, 30.0)), empty=True))
            self.assertIsNotNone(void_msg)
            self.assertIn('No stars visible', void_msg)

            # Manual refresh overrides settle delay immediately
            now[0] = 10.75
            ref_msg = nav.refresh_snapshot(_sample_snapshot(_cam(pivot=(-0.637, -16.0, 15.777))))
            self.assertIn('Carener', ref_msg)

    def test_step_filter_sort_direction_detail_and_clipboard_both_langs(self) -> None:
        copied: list[str] = []
        nav = GalaxyMapNavigator(clipboard_writer=lambda t: copied.append(t) or True)
        snap = _sample_snapshot(_cam(pivot=(-5.0, -14.8, 12.0)))
        for lang in ('ko', 'en'):
            copied.clear()
            with i18n.use_language(lang):
                nav.set_anchor(star_pos=(-15.375, -15.84375, -9.75), star_system='WISE J004945')
                nav.set_map_active(True)
                nav.refresh_snapshot(snap)

                # Circular step wrap-around and items
                self.assertIn("3/3 Jackson's Lighthouse", nav.step(-1))  # wraps 1/3 -> 3/3
                self.assertIn('1/3 Carener', nav.step(1))  # wraps 3/3 -> 1/3
                msg2 = nav.step(1)
                self.assertIn('2/3 Core Sys Sector BA-A c0-29', msg2)
                msg3 = nav.step(1)
                self.assertIn("3/3 Jackson's Lighthouse", msg3)

                # Detail & clipboard copy
                det = nav.detail()
                self.assertIn("Jackson's Lighthouse", det)
                ok, cmsg = nav.copy_current()
                self.assertTrue(ok)
                self.assertEqual(copied[-1], "Jackson's Lighthouse")
                self.assertIn("Jackson's Lighthouse", cmsg)

                # Filter cycle: all -> scoopable (2) -> special (1) -> all (3)
                self.assertTrue(star_matches_filter(snap.stars[0], 'scoopable'))
                self.assertFalse(star_matches_filter(snap.stars[2], 'scoopable'))
                self.assertTrue(star_matches_filter(snap.stars[2], 'special'))
                f1 = nav.cycle_filter()
                self.assertIn('2', f1)
                f2 = nav.cycle_filter()
                self.assertIn("Jackson's Lighthouse", f2)
                f3 = nav.cycle_filter()
                self.assertIn('3', f3)

                # Sort & direction mode toggles
                s_msg = nav.toggle_sort()
                self.assertTrue(s_msg)
                d_msg = nav.toggle_direction_mode()
                self.assertTrue(d_msg)


class GalaxyMapHotkeysAndStateTests(unittest.TestCase):
    def test_dashboard_key_gate_routes_left_alt_map_hotkeys_only_outside_text_input(self) -> None:
        gate = DashboardKeyGate()
        # Simulate Galaxy Map active outside text search input
        gate.configure(text_input_blocked=True, in_game_blocked=False, galaxy_map_active=True)

        # '/' dashboard and cockpit flight hotkeys (Alt+H, Alt+B) stay blocked on the map
        self.assertFalse(gate.handle_key(0xBF, True))
        self.assertFalse(gate.handle_key(ord('B'), True, live_modifiers=(True, False, False), alt_sides=(True, False)))
        self.assertFalse(gate.handle_key(ord('H'), True, live_modifiers=(True, False, False), alt_sides=(True, False)))

        # Step hotkeys J/K trigger without Alt cleanly, and do not trigger with Left/Right Alt
        for ch, expected_topic in GALAXY_MAP_PLAIN_HOTKEY_MAP.items():
            vk = ord(ch.upper())
            self.assertFalse(gate.handle_key(vk, True, live_modifiers=(True, False, False), alt_sides=(True, False)))
            self.assertTrue(gate.handle_key(vk, True, live_modifiers=(False, False, False), alt_sides=(False, False)))
            self.assertEqual(gate.commands.get_nowait(), f'hud:{expected_topic}')
            gate.handle_key(vk, False, live_modifiers=(False, False, False), alt_sides=(False, False))

        # Action hotkeys trigger only with Left Alt (never Right Alt)
        for ch, expected_topic in GALAXY_MAP_HOTKEY_MAP.items():
            vk = ord(ch.upper())
            # Right Alt (Hangul/English toggle) never triggers map hotkey
            self.assertFalse(gate.handle_key(vk, True, live_modifiers=(True, False, False), alt_sides=(False, True)))
            self.assertTrue(gate.handle_key(vk, True, live_modifiers=(True, False, False), alt_sides=(True, False)))
            self.assertEqual(gate.commands.get_nowait(), f'hud:{expected_topic}')
            gate.handle_key(vk, False, live_modifiers=(True, False, False), alt_sides=(True, False))

        # When searchField text input opens -> galaxy_map_active=False -> passes all keys to game!
        gate.configure(text_input_blocked=True, in_game_blocked=False, galaxy_map_active=False)
        self.assertFalse(gate.handle_key(ord('K'), True, live_modifiers=(False, False, False), alt_sides=(False, False)))
        self.assertFalse(gate.handle_key(ord('I'), True, live_modifiers=(True, False, False), alt_sides=(True, False)))

    def test_held_j_and_k_repeat_without_alt_while_actions_stay_single_shot(self) -> None:
        clock = [10.0]
        gate = DashboardKeyGate(_clock=lambda: clock[0], map_repeat_interval_s=0.16)
        gate.configure(text_input_blocked=True, in_game_blocked=False, galaxy_map_active=True)

        # Holding K repeats at paced intervals (not 30 Hz flooding) and releases cleanly.
        self.assertTrue(gate.handle_key(ord('K'), True, live_modifiers=(False, False, False), alt_sides=(False, False)))
        clock[0] = 10.05
        self.assertTrue(gate.handle_key(ord('K'), True, live_modifiers=(False, False, False), alt_sides=(False, False)))
        clock[0] = 10.20
        self.assertTrue(gate.handle_key(ord('K'), True, live_modifiers=(False, False, False), alt_sides=(False, False)))
        clock[0] = 10.40
        self.assertTrue(gate.handle_key(ord('K'), True, live_modifiers=(False, False, False), alt_sides=(False, False)))
        self.assertTrue(gate.handle_key(ord('K'), False, live_modifiers=(False, False, False), alt_sides=(False, False)))

        cmds = []
        while not gate.commands.empty():
            cmds.append(gate.commands.get_nowait())
        self.assertEqual(cmds, ['hud:map_next', 'hud:map_next', 'hud:map_next'])

        # Holding J repeats backwards too.
        clock[0] = 11.0
        self.assertTrue(gate.handle_key(ord('J'), True, live_modifiers=(False, False, False), alt_sides=(False, False)))
        clock[0] = 11.25
        self.assertTrue(gate.handle_key(ord('J'), True, live_modifiers=(False, False, False), alt_sides=(False, False)))
        self.assertTrue(gate.handle_key(ord('J'), False, live_modifiers=(False, False, False), alt_sides=(False, False)))
        self.assertEqual(gate.commands.get_nowait(), 'hud:map_prev')
        self.assertEqual(gate.commands.get_nowait(), 'hud:map_prev')
        self.assertTrue(gate.commands.empty())

        # Copy / Filter remain single-shot even when held past repeat interval.
        clock[0] = 12.0
        self.assertTrue(gate.handle_key(ord('C'), True, live_modifiers=(True, False, False), alt_sides=(True, False)))
        clock[0] = 12.5
        self.assertTrue(gate.handle_key(ord('C'), True, live_modifiers=(True, False, False), alt_sides=(True, False)))
        self.assertTrue(gate.handle_key(ord('C'), False, live_modifiers=(True, False, False), alt_sides=(True, False)))
        self.assertEqual(gate.commands.get_nowait(), 'hud:map_copy')
        self.assertTrue(gate.commands.empty())

    def test_state_catalog_tracks_location_star_pos(self) -> None:
        ts = datetime(2026, 12, 16, 9, 0, 0, tzinfo=timezone.utc)
        now_cur = [ts]
        engine = AccessibilityEngine(now=lambda: now_cur[0])
        engine.consume(Observation(
            build_id='build',
            session_id='run',
            seq=1,
            observed_at=now_cur[0].isoformat(),
            source='journal',
            kind='Location',
            payload={
                'timestamp': now_cur[0].isoformat(),
                'event': 'Location',
                'StarSystem': 'WISE J004945',
                'StarPos': [-15.375, -15.84375, -9.75],
                'Docked': False,
            },
        ))
        self.assertEqual(engine.read_state('location.star_pos').value, (-15.375, -15.84375, -9.75))

        # Hyperspace StartJump clears location.star_pos
        now_cur[0] = ts + timedelta(seconds=5)
        engine.consume(Observation(
            build_id='build',
            session_id='run',
            seq=2,
            observed_at=now_cur[0].isoformat(),
            source='journal',
            kind='StartJump',
            payload={'timestamp': now_cur[0].isoformat(), 'event': 'StartJump', 'JumpType': 'Hyperspace', 'StarSystem': 'Carener'},
        ))
        self.assertEqual(engine.read_state('location.star_pos').status, 'unknown')

        # FSDJump sets new anchor StarPos
        now_cur[0] = ts + timedelta(seconds=20)
        engine.consume(Observation(
            build_id='build',
            session_id='run',
            seq=3,
            observed_at=now_cur[0].isoformat(),
            source='journal',
            kind='FSDJump',
            payload={'timestamp': now_cur[0].isoformat(), 'event': 'FSDJump', 'StarSystem': 'Carener', 'StarPos': [-5.0, -14.8, 12.0]},
        ))
        self.assertEqual(engine.read_state('location.star_pos').value, (-5.0, -14.8, 12.0))

    def test_launcher_and_dashboard_help_include_galaxy_map_hotkeys_both_langs(self) -> None:
        for lang in ('ko', 'en'):
            with mock.patch.dict(os.environ, {'ELITE_ACCESS_LANG': lang}, clear=False):
                help_txt = shortcut_help_text(lang=lang)
                self.assertIn('J / K', help_txt)
                self.assertIn('Left Alt + Left/Right' if lang == 'en' else '왼쪽 Alt + 좌/우', help_txt)
                self.assertIn('Ctrl+V', help_txt)
                with i18n.use_language(lang):
                    dash_txt = dashboard_help_text()
                    self.assertIn('J/K', dash_txt)

    def test_poll_galaxy_map_monitor_settles_without_radar_decision_error(self) -> None:
        class _DummyEngine:
            def make_message(self, text: str, priority: int, key: str, scope: str = 'status') -> dict[str, object]:
                return {'text': text, 'priority': priority, 'key': key, 'scope': scope}

        class _DummyWorker(GalaxyMapRuntimeMixin):
            def __init__(self, now_fn) -> None:
                self.stop = threading.Event()
                self._galaxy_map_samples = queue.SimpleQueue()
                self.galaxy_map_navigator = GalaxyMapNavigator(settle_seconds=0.45, clock=now_fn)
                self.dashboard_gate = None
                self.engine = _DummyEngine()
                self.state: dict[str, object] = {}
                self.recorded: list[tuple[str, str, dict[str, object]]] = []
                self.delivered: list[dict[str, object]] = []

            def _is_game_foreground(self) -> bool:
                return True

            def _read_valid_state(self, key: str):
                if key == 'navigation.gui_focus':
                    return 6
                if key == 'location.star_pos':
                    return (-15.375, -15.84375, -9.75)
                if key == 'location.system':
                    return 'WISE J004945'
                return None

            def record(self, source: str, kind: str, payload: dict[str, object]) -> None:
                self.recorded.append((source, kind, payload))

            def deliver(self, msgs) -> None:
                self.delivered.extend(msgs)

        clock = [100.0]
        snap = _sample_snapshot(_cam(pivot=(-5.0, -14.8, 12.0)))
        with i18n.use_language('ko'):
            worker = _DummyWorker(lambda: clock[0])
            worker.galaxy_map_navigator.set_map_active(True)
            worker._on_galaxy_map_sample(snap)
            worker._poll_galaxy_map_monitor()
            self.assertEqual(len(worker.delivered), 1)
            self.assertIn('Carener', str(worker.delivered[0]['text']))
            self.assertTrue(any(kind == 'galaxy_map_settled' for _, kind, _ in worker.recorded))
            self.assertEqual(worker.state['galaxy_map']['current_system'], 'Carener')

    def test_zoomed_out_overview_reports_camera_sector_anchor_distance_and_zoom_in_hint_both_langs(self) -> None:
        stars = (
            GalaxyMapStarView(
                system_address=101,
                star_system='Sharur',
                star_class='K',
                star_pos=(-55.0, -20.0, -30.0),
                name_source='catalog',
            ),
            GalaxyMapStarView(
                system_address=102,
                star_system='Rohini',
                star_class='G',
                star_pos=(-6370.0, -31.8, 3000.0),
                name_source='custom_db',
            ),
        )
        cam = GalaxyMapCameraView(
            pitch_deg=45.0,
            yaw_deg=0.0,
            zoom=1400.0,
            pivot_pos=(-15.375, -16.0, 4000.0),
            eye_pos=(-15.375, 1000.0, 3000.0),
            right_vec=(1.0, 0.0, 0.0),
            up_vec=(0.0, 1.0, 0.0),
            forward_vec=(0.0, 0.0, 1.0),
            forward_xz=(0.0, 0.0, 1.0),
            camera_sector='Blu Euq',
        )
        snap = GalaxyMapSnapshot(
            captured_mono=2.0,
            build_id='test',
            camera=cam,
            stars=stars,
            active_render_count=27,
        )
        for lang, expect_toks in (
            ('ko', ('WISE J004945에서', 'Blu Euq', '원거리 줌 아웃', 'Z 키로 줌 인', 'Sharur')),
            ('en', ('from WISE J004945', 'Sector Blu Euq', 'Zoomed out too far', 'Hold Z to zoom in', 'Sharur')),
        ):
            with i18n.use_language(lang):
                nav = GalaxyMapNavigator()
                nav.set_anchor(star_pos=(-15.375, -15.84375, -9.75), star_system='WISE J004945')
                nav.set_map_active(True)
                msg = nav.consume_snapshot(snap)
                self.assertIsNotNone(msg)
                assert msg is not None
                for tok in expect_toks:
                    self.assertIn(tok, msg)
                self.assertTrue(nav.status()['zoomed_out_overview'])
                self.assertEqual(nav.status()['camera_sector'], 'Blu Euq')
                self.assertIn('Blu Euq', nav.detail())

    def test_journal_anchor_bootstrap_recovers_star_pos_for_midgame_attach(self) -> None:
        class _BootStub(GalaxyMapRuntimeMixin):
            def __init__(self) -> None:
                self._journal_bootstrapped_anchor = None
                self.eddn_contributor = None

            def _read_valid_state(self, key: str):
                if key == 'location.star_pos':
                    return None
                if key == 'location.system':
                    return 'WISE J004945'
                return None

        with tempfile.TemporaryDirectory() as tmp:
            jpath = Path(tmp) / 'Journal.2026-12-16T190000.01.log'
            jpath.write_text(
                '{"event":"LoadGame","StarSystem":"Other"}\n'
                '{"event":"Location","StarSystem":"WISE J004945","StarPos":[-15.375,-15.84375,-9.75]}\n',
                encoding='utf-8',
            )
            stub = _BootStub()
            stub._bootstrap_galaxy_anchor_from_latest_journal(Path(tmp))
            nav = GalaxyMapNavigator()
            stub._sync_galaxy_map_anchor(nav)
            self.assertEqual(nav._anchor_name, 'WISE J004945')
            self.assertEqual(nav._anchor_pos, (-15.375, -15.84375, -9.75))

    def test_clipboard_dlls_bind_64bit_handle_signatures(self) -> None:
        if os.name != 'nt':
            self.skipTest('Windows-only clipboard signature test')
        u32, k32 = gmn._get_clipboard_dlls()
        self.assertIs(k32.GlobalAlloc.restype, wintypes.HGLOBAL)
        self.assertIs(k32.GlobalLock.restype, ctypes.c_void_p)
        self.assertIs(u32.SetClipboardData.restype, wintypes.HANDLE)

        fake_u32 = mock.MagicMock()
        fake_k32 = mock.MagicMock()
        high_hmem = 0x18000001234
        buf = ctypes.create_string_buffer(64)
        fake_k32.GlobalAlloc.return_value = high_hmem
        fake_k32.GlobalLock.return_value = ctypes.addressof(buf)
        fake_u32.OpenClipboard.return_value = 1
        fake_u32.SetClipboardData.return_value = high_hmem

        with mock.patch.object(gmn, '_get_clipboard_dlls', return_value=(fake_u32, fake_k32)):
            ok = gmn.copy_text_to_clipboard('Core Sys Sector BA-A c0-29')
        self.assertTrue(ok)
        fake_k32.GlobalUnlock.assert_called_once_with(high_hmem)
        fake_u32.SetClipboardData.assert_called_once_with(gmn._CF_UNICODETEXT, high_hmem)
        fake_u32.CloseClipboard.assert_called_once()

    def test_detail_lines_returns_concise_localized_lines_and_empty_before_load(self) -> None:
        nav = GalaxyMapNavigator()
        self.assertEqual(nav.detail_lines(), ())
        snap = GalaxyMapSnapshot(
            build_id='test',
            stars=(
                GalaxyMapStarView(
                    system_address=1,
                    star_system='Synuefe XR-H d11-102',
                    star_pos=(10.0, 0.0, 20.0),
                    star_class='K',
                    name_source='region',
                ),
            ),
            camera=GalaxyMapCameraView(pivot_pos=(8.0, 0.0, 20.0), zoom=50.0, camera_sector='Synuefe'),
            active_render_count=1,
        )
        nav.set_map_active(True)
        nav.set_anchor(star_pos=(0.0, 0.0, 0.0), star_system='Sol')
        nav.consume_snapshot(snap)
        for lang, head_tok, sec_tok in (('ko', 'K형 주유 가능', '카메라 구역: Synuefe'), ('en', 'Class K scoopable', 'Camera sector: Synuefe')):
            with self.subTest(lang=lang), i18n.use_language(lang):
                lines = nav.detail_lines()
                self.assertEqual(len(lines), 4)
                self.assertIn('Synuefe XR-H d11-102', lines[0])
                self.assertIn(head_tok, lines[0])
                self.assertIn('Sol', lines[1])
                self.assertIn(sec_tok, lines[3])
                self.assertEqual(nav.detail(), ', '.join(lines))

    def test_detail_lines_omits_current_system_line_when_anchor_pos_missing_ko_and_en(self) -> None:
        nav = GalaxyMapNavigator()
        snap = GalaxyMapSnapshot(
            build_id='test',
            camera=GalaxyMapCameraView(pivot_pos=(0.0, 0.0, 0.0), zoom=50.0, camera_sector='Synuefe'),
            stars=(
                GalaxyMapStarView(
                    system_address=123,
                    star_system='Synuefe XR-H d11-102',
                    star_pos=(10.0, 0.0, 20.0),
                    star_class='K',
                    name_source='region',
                ),
            ),
            active_render_count=1,
        )
        nav.set_map_active(True)
        nav.set_anchor(star_pos=None, star_system='Sol')
        nav.consume_snapshot(snap)
        for lang, bad_tokens, cam_tok in (
            ('ko', ('현재 성계에서', 'Sol에서'), '카메라에서'),
            ('en', ('from current system', 'from Sol'), 'from camera'),
        ):
            with self.subTest(lang=lang), i18n.use_language(lang):
                lines = nav.detail_lines()
                self.assertEqual(len(lines), 3)
                joined = '\n'.join(lines)
                for bad in bad_tokens:
                    self.assertNotIn(bad, joined)
                self.assertIn(cam_tok, lines[1])
                self.assertEqual(joined.count('22.4'), 1)

    def test_first_action_hotkey_loads_snapshot_and_executes_action_ko_and_en(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch
        from elite_access.runtime.galaxy_map_mixin import GalaxyMapRuntimeMixin
        from elite_access.ui import UIProvider

        snap = GalaxyMapSnapshot(
            build_id='test',
            camera=GalaxyMapCameraView(pivot_pos=(0.0, 0.0, 0.0), zoom=50.0, camera_sector='Sol'),
            stars=(
                GalaxyMapStarView(system_address=1, star_system='Alpha', star_pos=(10.0, 0.0, 0.0), star_class='K', name_source='catalog'),
                GalaxyMapStarView(system_address=2, star_system='Beta', star_pos=(5.0, 0.0, 0.0), star_class='M', name_source='catalog'),
            ),
            active_render_count=2,
        )

        class _HotkeyHarness(GalaxyMapRuntimeMixin):
            def __init__(self) -> None:
                self.galaxy_map_navigator = GalaxyMapNavigator(clipboard_writer=lambda _s: True)
                self.galaxy_map_navigator.set_map_active(True)
                self.galaxy_map_navigator.set_anchor(star_pos=(0.0, 0.0, 0.0), star_system='Sol')
                self.provider = SimpleNamespace(
                    request_galaxy_map_snapshot=lambda timeout=1.2: snap,
                    latest_galaxy_map_snapshot=lambda max_age_s=60.0: snap,
                )
                self.state: dict = {}
                self.delivered: list = []
                self.recorded: list = []
                self.engine = SimpleNamespace(make_message=lambda txt, prio, key, scope=None: SimpleNamespace(text=txt, key=key))

            def _hotkey_out_of_game_blocked(self) -> bool:
                return False

            def _refresh_owner_after_blocking_call(self) -> bool:
                return True

            def _read_valid_state(self, _sid: str):
                return None

            def deliver(self, msgs) -> None:
                self.delivered.extend(msgs)

            def record(self, src, kind, payload) -> None:
                self.recorded.append((src, kind, payload))

        for lang in ('ko', 'en'):
            with self.subTest(lang=lang), i18n.use_language(lang), patch(
                'elite_access.runtime.galaxy_map_mixin.UIProvider', SimpleNamespace,
            ):
                for topic, check in (
                    ('map_filter', lambda h: h.galaxy_map_navigator.status()['filter_mode'] != 'all'),
                    ('map_sort', lambda h: h.galaxy_map_navigator.status()['sort_mode'] != 'camera'),
                    ('map_direction', lambda h: h.galaxy_map_navigator.status()['direction_mode'] != 'camera'),
                    ('map_detail', lambda h: any('Alpha' in m.text or 'Beta' in m.text for m in h.delivered) and ('광년' in h.delivered[0].text or 'ly' in h.delivered[0].text)),
                    ('map_copy', lambda h: bool(h.delivered) and ('복사' in h.delivered[0].text or 'Copied' in h.delivered[0].text)),
                ):
                    harness = _HotkeyHarness()
                    self.assertTrue(harness.galaxy_map_navigator.needs_initial_snapshot())
                    harness._handle_galaxy_map_hotkey(topic)
                    self.assertFalse(harness.galaxy_map_navigator.needs_initial_snapshot())
                    self.assertTrue(check(harness), f'{lang}/{topic} failed: {harness.delivered!r} {harness.galaxy_map_navigator.status()!r}')

                # Stepping key loads initial snapshot and speaks the first star without skipping.
                harness_next = _HotkeyHarness()
                harness_next._handle_galaxy_map_hotkey('map_next')
                self.assertIn('1/2', harness_next.delivered[0].text)

    def test_streaming_grace_wait_post_settle_auto_update_and_step_refresh_both_langs(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch

        def _make_stars(count: int, *, base_addr: int = 1000, origin_x: float = 0.0) -> tuple[GalaxyMapStarView, ...]:
            return tuple(
                GalaxyMapStarView(
                    system_address=base_addr + i,
                    star_system=f'TestSys {i}',
                    star_class='K',
                    star_pos=(origin_x + float(i) * 2.0, 0.0, 0.0),
                    name_source='catalog',
                )
                for i in range(count)
            )

        def _snap(cam: GalaxyMapCameraView, stars: tuple[GalaxyMapStarView, ...], render_count: int) -> GalaxyMapSnapshot:
            return GalaxyMapSnapshot(
                captured_mono=1.0,
                build_id='test',
                camera=cam,
                stars=stars,
                active_render_count=render_count,
            )

        for lang, ready_tok, update_tok in (
            ('ko', '29개', '33개'),
            ('en', '29 stars', '33 stars'),
        ):
            with self.subTest(lang=lang), i18n.use_language(lang):
                now = [10.0]
                nav = GalaxyMapNavigator(settle_seconds=0.45, clock=lambda: now[0])
                nav.set_anchor(star_pos=(0.0, 0.0, 0.0), star_system='Sol')
                nav.set_map_active(True)
                c0 = _cam(pivot=(10.0, 0.0, 0.0), zoom=80.0)

                # 1. Initial arrival with render=29, stars=0 waits silently instead of saying empty.
                self.assertIsNone(nav.consume_snapshot(_snap(c0, (), 29)))
                self.assertTrue(nav.needs_refresh_for_step())

                # Stars arrive within grace wait -> settles cleanly onto all 29 stars.
                now[0] = 10.6
                msg_init = nav.consume_snapshot(_snap(c0, _make_stars(29, origin_x=10.0), 29))
                self.assertIsNotNone(msg_init)
                self.assertIn(ready_tok, msg_init)
                self.assertFalse(nav.needs_refresh_for_step())

                # 2. Camera pan stop with render=29, stars=0 waits silently, then settles on full list.
                c1 = _cam(pivot=(500.0, 0.0, 0.0), zoom=80.0)
                now[0] = 11.0
                self.assertIsNone(nav.consume_snapshot(_snap(c1, (), 29)))
                self.assertTrue(nav.needs_refresh_for_step())
                now[0] = 11.6
                self.assertIsNone(nav.consume_snapshot(_snap(c1, (), 29)))
                now[0] = 12.1
                msg_pan = nav.consume_snapshot(_snap(c1, _make_stars(29, base_addr=2000, origin_x=500.0), 29))
                self.assertIsNotNone(msg_pan)
                self.assertIn(ready_tok, msg_pan)

                # 3. Partial settle after timeout (1/33) auto-updates when all 33 arrive; ±1 flicker is silent.
                c2 = _cam(pivot=(900.0, 0.0, 0.0), zoom=80.0)
                now[0] = 13.0
                self.assertIsNone(nav.consume_snapshot(_snap(c2, (), 33)))
                now[0] = 13.5  # first stationary poll starts grace wait (render=33, stars=0)
                self.assertIsNone(nav.consume_snapshot(_snap(c2, (), 33)))
                now[0] = 15.5  # past _STREAM_WAIT_MAX_S (1.8s)
                msg_partial = nav.consume_snapshot(_snap(c2, _make_stars(1, base_addr=3000, origin_x=900.0), 33))
                self.assertIsNotNone(msg_partial)
                now[0] = 16.0
                msg_full = nav.consume_snapshot(_snap(c2, _make_stars(33, base_addr=3000, origin_x=900.0), 33))
                self.assertIsNotNone(msg_full)
                self.assertIn(update_tok, msg_full)
                # Minor ±1 boundary flicker updates silently without speaking.
                now[0] = 16.4
                self.assertIsNone(nav.consume_snapshot(_snap(c2, _make_stars(32, base_addr=3000, origin_x=900.0), 32)))
                self.assertEqual(nav.status()['item_count'], 32)

                # 4. Late arrival after timeout (0 -> 29) auto-updates and speaks.
                c3 = _cam(pivot=(1300.0, 0.0, 0.0), zoom=80.0)
                now[0] = 17.0
                self.assertIsNone(nav.consume_snapshot(_snap(c3, (), 29)))
                now[0] = 17.5  # first stationary poll starts grace wait
                self.assertIsNone(nav.consume_snapshot(_snap(c3, (), 29)))
                now[0] = 19.5  # past grace window -> settles empty with active_render_count=29
                self.assertIsNotNone(nav.consume_snapshot(_snap(c3, (), 29)))
                self.assertTrue(nav.needs_refresh_for_step())
                now[0] = 20.0
                msg_late = nav.consume_snapshot(_snap(c3, _make_stars(29, base_addr=4000, origin_x=1300.0), 29))
                self.assertIsNotNone(msg_late)
                self.assertIn(ready_tok, msg_late)
                self.assertFalse(nav.needs_refresh_for_step())

                # 5. Immediate map_next refreshes without Alt+R when camera_moving=True.
                fresh_snap = _snap(_cam(pivot=(1700.0, 0.0, 0.0), zoom=80.0), _make_stars(5, base_addr=5000, origin_x=1700.0), 5)
                snap_calls = [0]

                def _req_snap(timeout=1.2):
                    snap_calls[0] += 1
                    return fresh_snap

                gate_calls: list[dict] = []

                class _MonitorWorker(GalaxyMapRuntimeMixin):
                    def __init__(self) -> None:
                        self.stop = threading.Event()
                        self._galaxy_map_samples = queue.SimpleQueue()
                        self.galaxy_map_navigator = GalaxyMapNavigator(settle_seconds=0.45, clock=lambda: now[0])
                        self.galaxy_map_navigator.set_map_active(True)
                        self.galaxy_map_navigator.set_anchor(star_pos=(0.0, 0.0, 0.0), star_system='Sol')
                        self.provider = SimpleNamespace(
                            request_galaxy_map_snapshot=_req_snap,
                            latest_galaxy_map_snapshot=lambda max_age_s=60.0: fresh_snap,
                            on_map_canvas=lambda: True,
                        )
                        self.dashboard_gate = SimpleNamespace(
                            is_open=False,
                            set_galaxy_map_snap_state=lambda **kw: gate_calls.append(kw),
                        )
                        self.engine = SimpleNamespace(
                            make_message=lambda txt, prio, key, scope=None: SimpleNamespace(text=txt, key=key),
                        )
                        self.state: dict = {}
                        self.delivered: list = []
                        self.recorded: list = []

                    def _hotkey_out_of_game_blocked(self) -> bool:
                        return False

                    def _refresh_owner_after_blocking_call(self) -> bool:
                        return True

                    def _is_game_foreground(self) -> bool:
                        return True

                    def _read_valid_state(self, key: str):
                        if key == 'navigation.gui_focus':
                            return 6
                        return None

                    def deliver(self, msgs) -> None:
                        self.delivered.extend(msgs)

                    def record(self, src, kind, payload) -> None:
                        self.recorded.append((src, kind, payload))

                with patch('elite_access.runtime.galaxy_map_mixin.UIProvider', SimpleNamespace):
                    w = _MonitorWorker()
                    w._on_galaxy_map_sample(fresh_snap)
                    w._poll_galaxy_map_monitor()
                    self.assertTrue(any(c.get('armed') for c in gate_calls))
                    # Simulate camera moving so stepping triggers immediate snapshot refresh.
                    w.galaxy_map_navigator.consume_snapshot(_snap(_cam(pivot=(1900.0, 0.0, 0.0), zoom=80.0), (), 5))
                    self.assertTrue(w.galaxy_map_navigator.needs_refresh_for_step())
                    w._handle_galaxy_map_hotkey('map_next')
                    self.assertEqual(snap_calls[0], 1)
                    self.assertIn('1/5', w.delivered[-1].text)

    def test_mid_pan_ticker_reports_distance_sector_and_zoom_both_langs(self) -> None:
        from types import SimpleNamespace

        def _cam_sec(pivot, *, zoom=80.0, yaw_deg=0.0, pitch_deg=45.0, sector='Outopps'):
            c = _cam(pivot=pivot, yaw_deg=yaw_deg, pitch_deg=pitch_deg, zoom=zoom)
            return GalaxyMapCameraView(
                pitch_deg=c.pitch_deg,
                yaw_deg=c.yaw_deg,
                zoom=c.zoom,
                pivot_pos=c.pivot_pos,
                eye_pos=c.eye_pos,
                right_vec=c.right_vec,
                up_vec=c.up_vec,
                forward_vec=c.forward_vec,
                forward_xz=c.forward_xz,
                camera_sector=sector,
            )

        def _snap(cam, stars=(), render_count=0):
            return GalaxyMapSnapshot(
                captured_mono=1.0,
                build_id='test',
                camera=cam,
                stars=stars,
                active_render_count=render_count,
            )

        for lang, pan_tok, zoom_tok, zoom_ov_tok, zoom_in_tok in (
            ('ko', '광년, Outopps', '줌 아웃 300광년', '줌 아웃 520광년, 은하 시야', '줌 인 180광년'),
            ('en', 'ly, Outopps', 'Zoom out 300 ly', 'Zoom out 520 ly, galactic view', 'Zoom in 180 ly'),
        ):
            with self.subTest(lang=lang), i18n.use_language(lang):
                now = [10.0]
                nav = GalaxyMapNavigator(clock=lambda: now[0])
                nav.set_anchor(star_pos=(0.0, 0.0, 0.0), star_system='Sol')
                nav.set_map_active(True)
                init_msg = nav.consume_snapshot(_snap(_cam_sec((100.0, 0.0, 0.0), sector='Sol'), _sample_snapshot().stars, 3))
                self.assertIsNotNone(init_msg)

                # First moving sample stays silent.
                now[0] = 10.2
                self.assertIsNone(nav.consume_snapshot(_snap(_cam_sec((400.0, 0.0, 0.0), sector='Outopps'))))

                # Sector change within 0.50s stays silent.
                now[0] = 10.5
                self.assertIsNone(nav.consume_snapshot(_snap(_cam_sec((600.0, 0.0, 0.0), sector='Outopps'))))

                # Sector change past 0.50s with >= 10 ly delta emits short ticker.
                now[0] = 10.8
                tick_sec = nav.consume_snapshot(_snap(_cam_sec((1200.0, 0.0, 0.0), sector='Outopps')))
                self.assertIsNotNone(tick_sec)
                assert tick_sec is not None
                self.assertIn('1200', tick_sec)
                self.assertIn(pan_tok, tick_sec)

                # Same-sector pan < 1.15s since last tick stays silent.
                now[0] = 11.4
                self.assertIsNone(nav.consume_snapshot(_snap(_cam_sec((1350.0, 0.0, 0.0), sector='Outopps'))))

                # Continuous pan past 1.15s emits next distance+sector ticker.
                now[0] = 12.0
                tick_pan = nav.consume_snapshot(_snap(_cam_sec((1500.0, 0.0, 0.0), sector='Outopps')))
                self.assertIsNotNone(tick_pan)
                assert tick_pan is not None
                self.assertIn('1500', tick_pan)
                self.assertIn(pan_tok, tick_pan)

                # Zoom-only hold emits zoom ticker at 0.40s cadence with direction and galactic-view tag.
                now[0] = 13.2
                tick_zoom = nav.consume_snapshot(_snap(_cam_sec((1500.0, 0.0, 0.0), zoom=300.0, sector='Outopps')))
                self.assertIsNotNone(tick_zoom)
                assert tick_zoom is not None
                self.assertIn(zoom_tok, tick_zoom)

                now[0] = 13.65
                tick_zoom_ov = nav.consume_snapshot(_snap(_cam_sec((1500.0, 0.0, 0.0), zoom=520.0, sector='Outopps')))
                self.assertIsNotNone(tick_zoom_ov)
                assert tick_zoom_ov is not None
                self.assertIn(zoom_ov_tok, tick_zoom_ov)

                now[0] = 14.10
                tick_zoom_in = nav.consume_snapshot(_snap(_cam_sec((1500.0, 0.0, 0.0), zoom=180.0, sector='Outopps')))
                self.assertIsNotNone(tick_zoom_in)
                assert tick_zoom_in is not None
                self.assertIn(zoom_in_tok, tick_zoom_in)

                # Rotation-only hold stays silent even past 1.15s.
                now[0] = 16.0
                self.assertIsNone(nav.consume_snapshot(_snap(_cam_sec((1500.0, 0.0, 0.0), zoom=180.0, yaw_deg=90.0, sector='Outopps'))))

        # Verify _poll_galaxy_map_monitor records 'galaxy_map_pan' and wakes/delivers speech before record.
        order: list[str] = []

        class _PanWorker(GalaxyMapRuntimeMixin):
            def __init__(self) -> None:
                self.stop = threading.Event()
                self._galaxy_map_samples = queue.SimpleQueue()
                self.galaxy_map_navigator = GalaxyMapNavigator(clock=lambda: clock[0])
                self.dashboard_gate = None
                self.provider = SimpleNamespace(publication_ready=threading.Event())
                self.engine = SimpleNamespace(
                    make_message=lambda txt, prio, key, scope=None: {'text': txt, 'priority': prio, 'key': key, 'scope': scope},
                )
                self.state: dict = {}
                self.delivered: list = []
                self.recorded: list = []

            def _is_game_foreground(self) -> bool:
                return True

            def _read_valid_state(self, key: str):
                if key == 'navigation.gui_focus':
                    return 6
                if key == 'location.star_pos':
                    return (0.0, 0.0, 0.0)
                if key == 'location.system':
                    return 'Sol'
                return None

            def deliver(self, msgs) -> None:
                order.append('deliver')
                self.delivered.extend(msgs)

            def record(self, src, kind, payload) -> None:
                order.append(f'record:{kind}')
                self.recorded.append((src, kind, payload))

        clock = [20.0]
        with i18n.use_language('ko'):
            pw = _PanWorker()
            pw.galaxy_map_navigator.set_map_active(True)
            s_init = _snap(_cam_sec((0.0, 0.0, 0.0), sector='Sol'), _sample_snapshot().stars, 3)
            pw._on_galaxy_map_sample(s_init)
            self.assertTrue(pw.provider.publication_ready.is_set())
            pw._poll_galaxy_map_monitor()
            order.clear()
            clock[0] = 20.2
            pw._on_galaxy_map_sample(_snap(_cam_sec((400.0, 0.0, 0.0), sector='Outopps')))
            pw._poll_galaxy_map_monitor()
            self.assertEqual(order, [])
            clock[0] = 21.4
            pw._on_galaxy_map_sample(_snap(_cam_sec((1200.0, 0.0, 0.0), sector='Outopps')))
            pw._poll_galaxy_map_monitor()
            self.assertEqual(order, ['deliver', 'record:galaxy_map_pan'])
            self.assertTrue(pw.delivered[-1]['key'].startswith('galmap:pan:'))
            self.assertIn('1200', pw.delivered[-1]['text'])

    def test_fast_settle_loading_cue_usable_stars_and_cursor_preservation_both_langs(self) -> None:
        def _stars(count: int, *, base_addr: int = 1000, origin_x: float = 0.0) -> tuple[GalaxyMapStarView, ...]:
            return tuple(
                GalaxyMapStarView(
                    system_address=base_addr + i,
                    star_system=f'Sys-{i}',
                    star_class='K',
                    star_pos=(origin_x + float(i) * 0.05, 0.0, 0.0),
                    name_source='catalog',
                )
                for i in range(count)
            )

        def _cam_sec(pivot, *, zoom=80.0, sector='Outopps'):
            c = _cam(pivot=pivot, zoom=zoom)
            return GalaxyMapCameraView(
                pitch_deg=c.pitch_deg,
                yaw_deg=c.yaw_deg,
                zoom=c.zoom,
                pivot_pos=c.pivot_pos,
                eye_pos=c.eye_pos,
                right_vec=c.right_vec,
                up_vec=c.up_vec,
                forward_vec=c.forward_vec,
                forward_xz=c.forward_xz,
                camera_sector=sector,
            )

        def _snap(cam, stars, render_count):
            return GalaxyMapSnapshot(
                captured_mono=1.0,
                build_id='test',
                camera=cam,
                stars=stars,
                active_render_count=render_count,
            )

        for lang, loading_tok, empty_bad, step_load_tok, count_tok in (
            ('ko', '주변 성계 불러오는 중', '주변 성계가 없습니다', '잠시 후 다시 누르세요', '305개.'),
            ('en', 'Loading nearby stars', 'No stars visible', 'Try again shortly', '305 stars.'),
        ):
            with self.subTest(lang=lang), i18n.use_language(lang):
                now = [10.0]
                nav = GalaxyMapNavigator(clock=lambda: now[0])
                nav.set_anchor(star_pos=(0.0, 0.0, 0.0), star_system='Sol')
                nav.set_map_active(True)
                nav.consume_snapshot(_snap(_cam_sec((0.0, 0.0, 0.0), sector='Sol'), _stars(5, base_addr=10), 5))

                # Pan to dense region (render=1431, stars=0); default settle_seconds=0.14 settles on Poll 2 (~0.16s).
                c_dense = _cam_sec((2000.0, 0.0, 0.0), sector='Outopps')
                now[0] = 10.16
                self.assertIsNone(nav.consume_snapshot(_snap(c_dense, (), 1431)))
                now[0] = 10.32  # past default 0.14s settle -> starts 0.35s grace wait
                self.assertIsNone(nav.consume_snapshot(_snap(c_dense, (), 1431)))
                now[0] = 10.70  # past 0.35s grace wait -> speaks loading cue, never "empty"
                load_msg = nav.consume_snapshot(_snap(c_dense, (), 1431))
                self.assertIsNotNone(load_msg)
                assert load_msg is not None
                self.assertIn(loading_tok, load_msg)
                self.assertNotIn(empty_bad, load_msg)
                self.assertIn('Outopps', load_msg)
                self.assertIn(step_load_tok, nav.step(1))

                # 305/1431 usable stars arrive -> settles immediately without waiting for all 1431,
                # and omits redundant camera location/sector already announced in loading cue.
                now[0] = 10.90
                usable_msg = nav.consume_snapshot(_snap(c_dense, _stars(305, base_addr=2000, origin_x=2000.0), 1431))
                self.assertIsNotNone(usable_msg)
                assert usable_msg is not None
                self.assertTrue(usable_msg.startswith(count_tok), usable_msg)
                self.assertNotIn('Outopps', usable_msg)

                # User steps forward to index 3; late 1431/1431 merge preserves cursor silently!
                nav.step(1)
                nav.step(1)
                nav.step(1)
                focused = nav.current_star()
                self.assertIsNotNone(focused)
                assert focused is not None
                focused_addr = focused.system_address
                now[0] = 11.50
                merge_msg = nav.consume_snapshot(_snap(c_dense, _stars(1431, base_addr=2000, origin_x=2000.0), 1431))
                self.assertIsNone(merge_msg)
                self.assertEqual(nav.status()['item_count'], 1431)
                self.assertEqual(nav.current_star().system_address, focused_addr)

                # Immediate settle on >= 5 usable stars during pan stop even when render_count is huge.
                c_next = _cam_sec((2030.0, 0.0, 0.0), sector='Outopps')
                now[0] = 12.00
                self.assertIsNone(nav.consume_snapshot(_snap(c_next, _stars(10, base_addr=5000, origin_x=2030.0), 1431)))
                now[0] = 12.16
                fast_msg = nav.consume_snapshot(_snap(c_next, _stars(10, base_addr=5000, origin_x=2030.0), 1431))
                self.assertIsNotNone(fast_msg)
                assert fast_msg is not None
                self.assertIn('1/10', fast_msg)

    def test_concise_post_pan_speech_omits_prefix_for_short_same_sector_move_both_langs(self) -> None:
        def _stars(count: int, *, base_addr: int = 100) -> tuple[GalaxyMapStarView, ...]:
            return tuple(
                GalaxyMapStarView(
                    system_address=base_addr + i,
                    star_system=f'P-{i}',
                    star_class='G',
                    star_pos=(2000.0 + float(i), 0.0, 0.0),
                    name_source='catalog',
                )
                for i in range(count)
            )

        def _cam_sec(pivot, *, sector='Outopps'):
            c = _cam(pivot=pivot, zoom=80.0)
            return GalaxyMapCameraView(
                pitch_deg=c.pitch_deg,
                yaw_deg=c.yaw_deg,
                zoom=c.zoom,
                pivot_pos=c.pivot_pos,
                eye_pos=c.eye_pos,
                right_vec=c.right_vec,
                up_vec=c.up_vec,
                forward_vec=c.forward_vec,
                forward_xz=c.forward_xz,
                camera_sector=sector,
            )

        def _snap(cam, stars):
            return GalaxyMapSnapshot(
                captured_mono=1.0,
                build_id='test',
                camera=cam,
                stars=stars,
                active_render_count=len(stars),
            )

        for lang, short_prefix in (('ko', '5개. 1/5 '), ('en', '5 stars. 1/5 ')):
            with self.subTest(lang=lang), i18n.use_language(lang):
                now = [10.0]
                nav = GalaxyMapNavigator(clock=lambda: now[0])
                nav.set_anchor(star_pos=(0.0, 0.0, 0.0), star_system='Sol')
                nav.set_map_active(True)
                init_msg = nav.consume_snapshot(_snap(_cam_sec((2000.0, 0.0, 0.0), sector='Outopps'), _stars(5)))
                self.assertIsNotNone(init_msg)
                assert init_msg is not None
                self.assertIn('Outopps', init_msg)

                # Short same-sector move (30 ly < 100 ly) omits camera location and sector prefix.
                now[0] = 10.2
                self.assertIsNone(nav.consume_snapshot(_snap(_cam_sec((2030.0, 0.0, 0.0), sector='Outopps'), _stars(5, base_addr=200))))
                now[0] = 10.4
                short_msg = nav.consume_snapshot(_snap(_cam_sec((2030.0, 0.0, 0.0), sector='Outopps'), _stars(5, base_addr=200)))
                self.assertIsNotNone(short_msg)
                assert short_msg is not None
                self.assertTrue(short_msg.startswith(short_prefix), short_msg)
                self.assertNotIn('Outopps', short_msg)

                # Crossing into a new sector includes camera location and sector.
                now[0] = 10.6
                self.assertIsNone(nav.consume_snapshot(_snap(_cam_sec((2050.0, 0.0, 0.0), sector='Wredguia'), _stars(5, base_addr=300))))
                now[0] = 10.8
                sec_msg = nav.consume_snapshot(_snap(_cam_sec((2050.0, 0.0, 0.0), sector='Wredguia'), _stars(5, base_addr=300)))
                self.assertIsNotNone(sec_msg)
                assert sec_msg is not None
                self.assertIn('Wredguia', sec_msg)

                # Long move (>= 100 ly) in same sector includes camera location and sector.
                now[0] = 11.0
                self.assertIsNone(nav.consume_snapshot(_snap(_cam_sec((2200.0, 0.0, 0.0), sector='Wredguia'), _stars(5, base_addr=400))))
                now[0] = 11.2
                long_msg = nav.consume_snapshot(_snap(_cam_sec((2200.0, 0.0, 0.0), sector='Wredguia'), _stars(5, base_addr=400)))
                self.assertIsNotNone(long_msg)
                assert long_msg is not None
                self.assertIn('Wredguia', long_msg)
                self.assertIn('2200', long_msg)

                # Manual refresh with force_context=True includes camera location and sector even without movement.
                forced_msg = nav.refresh_snapshot(
                    _snap(_cam_sec((2200.0, 0.0, 0.0), sector='Wredguia'), _stars(5, base_addr=400)),
                    force_context=True,
                )
                self.assertIn('Wredguia', forced_msg)
                self.assertIn('2200', forced_msg)

    def test_single_star_circular_step_and_fast_default_repeat_intervals(self) -> None:
        from elite_access.dashboard import VK_RIGHT

        solo_snap = GalaxyMapSnapshot(
            captured_mono=1.0,
            build_id='test',
            camera=_cam(pivot=(0.0, 0.0, 0.0)),
            stars=(
                GalaxyMapStarView(
                    system_address=99,
                    star_system='Solo Prime',
                    star_class='G',
                    star_pos=(1.0, 0.0, 0.0),
                    name_source='catalog',
                ),
            ),
            active_render_count=1,
        )
        nav = GalaxyMapNavigator()
        nav.set_map_active(True)
        nav.refresh_snapshot(solo_snap)
        for lang in ('ko', 'en'):
            with self.subTest(lang=lang), i18n.use_language(lang):
                self.assertIn('1/1 Solo Prime', nav.step(-1))
                self.assertIn('1/1 Solo Prime', nav.step(1))

        # Default DashboardKeyGate repeats J/K and Left Alt+Right at 0.06s steps.
        clock = [50.0]
        gate = DashboardKeyGate(_clock=lambda: clock[0])
        self.assertAlmostEqual(gate._map_step_repeat_interval_s, 0.06, places=4)
        self.assertAlmostEqual(gate._review_repeat_interval_s, 0.06, places=4)

        gate.configure(
            in_game_blocked=False,
            text_input_blocked=True,
            galaxy_map_active=True,
            galaxy_map_select_active=True,
            review_h_active=True,
            review_h_repeat=True,
        )
        # Hold K for ~0.19s -> fires initial + 3 repeats at 0.06s, 0.12s, 0.18s.
        self.assertTrue(gate.handle_key(ord('K'), True, live_modifiers=(False, False, False), alt_sides=(False, False)))
        for dt in (0.04, 0.061, 0.10, 0.122, 0.183):
            clock[0] = 50.0 + dt
            self.assertTrue(gate.handle_key(ord('K'), True, live_modifiers=(False, False, False), alt_sides=(False, False)))
        self.assertTrue(gate.handle_key(ord('K'), False, live_modifiers=(False, False, False), alt_sides=(False, False)))
        k_cmds = []
        while not gate.commands.empty():
            k_cmds.append(gate.commands.get_nowait())
        self.assertEqual(k_cmds, ['hud:map_next'] * 4)

        # Hold Left Alt + Right for ~0.13s -> fires initial + 2 repeats at 0.06s, 0.12s.
        clock[0] = 60.0
        self.assertTrue(gate.handle_key(VK_RIGHT, True, live_modifiers=(True, False, False), alt_sides=(True, False)))
        for dt in (0.04, 0.061, 0.122):
            clock[0] = 60.0 + dt
            self.assertTrue(gate.handle_key(VK_RIGHT, True, live_modifiers=(True, False, False), alt_sides=(True, False)))
        self.assertTrue(gate.handle_key(VK_RIGHT, False, live_modifiers=(True, False, False), alt_sides=(True, False)))
        r_cmds = []
        while not gate.commands.empty():
            r_cmds.append(gate.commands.get_nowait())
        self.assertEqual(r_cmds, ['hud:review_right'] * 3)

    def test_zoom_settle_announcements_for_tap_loading_and_manual_refresh_both_langs(self) -> None:
        def _stars(count: int, *, base_addr: int = 100) -> tuple[GalaxyMapStarView, ...]:
            return tuple(
                GalaxyMapStarView(
                    system_address=base_addr + i,
                    star_system=f'Z-{i}',
                    star_class='K',
                    star_pos=(2000.0 + float(i), 0.0, 0.0),
                    name_source='catalog',
                )
                for i in range(count)
            )

        def _cam_z(pivot, *, zoom: float, sector: str = 'Outopps') -> GalaxyMapCameraView:
            c = _cam(pivot=pivot, zoom=zoom)
            return GalaxyMapCameraView(
                pitch_deg=c.pitch_deg,
                yaw_deg=c.yaw_deg,
                zoom=c.zoom,
                pivot_pos=c.pivot_pos,
                eye_pos=c.eye_pos,
                right_vec=c.right_vec,
                up_vec=c.up_vec,
                forward_vec=c.forward_vec,
                forward_xz=c.forward_xz,
                camera_sector=sector,
            )

        def _snap(cam, stars, render_count=None):
            rc = len(stars) if render_count is None else render_count
            return GalaxyMapSnapshot(
                captured_mono=1.0,
                build_id='test',
                camera=cam,
                stars=stars,
                active_render_count=rc,
            )

        for lang, zin_pfx, zout_pfx, zload_pfx, zword, stars_pfx in (
            ('ko', '줌 인 45광년. 5개. 1/5 ', '줌 아웃 320광년. 5개. 1/5 ', '줌 아웃 400광년. 주변 성계 불러오는 중', '줌 400광년', '5개. 1/5 '),
            ('en', 'Zoom in 45 ly. 5 stars. 1/5 ', 'Zoom out 320 ly. 5 stars. 1/5 ', 'Zoom out 400 ly. Loading nearby stars', 'Zoom 400 ly', '5 stars. 1/5 '),
        ):
            with self.subTest(lang=lang), i18n.use_language(lang):
                now = [10.0]
                nav = GalaxyMapNavigator(clock=lambda: now[0])
                nav.set_anchor(star_pos=(0.0, 0.0, 0.0), star_system='Sol')
                nav.set_map_active(True)
                nav.consume_snapshot(_snap(_cam_z((2000.0, 0.0, 0.0), zoom=110.0), _stars(5)))

                # Short zoom-in tap (110 -> 45 ly) announces direction + ly on settle.
                now[0] = 10.15
                self.assertIsNone(nav.consume_snapshot(_snap(_cam_z((2000.0, 0.0, 0.0), zoom=45.0), _stars(5, base_addr=200))))
                now[0] = 10.35
                zin_msg = nav.consume_snapshot(_snap(_cam_z((2000.0, 0.0, 0.0), zoom=45.0), _stars(5, base_addr=200)))
                self.assertIsNotNone(zin_msg)
                assert zin_msg is not None
                self.assertTrue(zin_msg.startswith(zin_pfx), zin_msg)

                # Short zoom-out tap (45 -> 320 ly) announces direction + ly on settle.
                now[0] = 10.50
                self.assertIsNone(nav.consume_snapshot(_snap(_cam_z((2000.0, 0.0, 0.0), zoom=320.0), _stars(5, base_addr=300))))
                now[0] = 10.70
                zout_msg = nav.consume_snapshot(_snap(_cam_z((2000.0, 0.0, 0.0), zoom=320.0), _stars(5, base_addr=300)))
                self.assertIsNotNone(zout_msg)
                assert zout_msg is not None
                self.assertTrue(zout_msg.startswith(zout_pfx), zout_msg)

                # Zoom-out into loading state announces zoom once, not repeated when stars arrive.
                now[0] = 11.00
                self.assertIsNone(nav.consume_snapshot(_snap(_cam_z((2000.0, 0.0, 0.0), zoom=400.0), (), 500)))
                now[0] = 11.20
                self.assertIsNone(nav.consume_snapshot(_snap(_cam_z((2000.0, 0.0, 0.0), zoom=400.0), (), 500)))
                now[0] = 11.60
                load_msg = nav.consume_snapshot(_snap(_cam_z((2000.0, 0.0, 0.0), zoom=400.0), (), 500))
                self.assertIsNotNone(load_msg)
                assert load_msg is not None
                self.assertTrue(load_msg.startswith(zload_pfx), load_msg)

                now[0] = 11.80
                arrived_msg = nav.consume_snapshot(_snap(_cam_z((2000.0, 0.0, 0.0), zoom=400.0), _stars(5, base_addr=400), 500))
                self.assertIsNotNone(arrived_msg)
                assert arrived_msg is not None
                self.assertTrue(arrived_msg.startswith(stars_pfx), arrived_msg)
                self.assertNotIn('400', arrived_msg)

                # Same-sector pan with unchanged zoom omits zoom prefix.
                now[0] = 12.00
                self.assertIsNone(nav.consume_snapshot(_snap(_cam_z((2030.0, 0.0, 0.0), zoom=400.0), _stars(5, base_addr=500))))
                now[0] = 12.20
                pan_msg = nav.consume_snapshot(_snap(_cam_z((2030.0, 0.0, 0.0), zoom=400.0), _stars(5, base_addr=500)))
                self.assertIsNotNone(pan_msg)
                assert pan_msg is not None
                self.assertTrue(pan_msg.startswith(stars_pfx), pan_msg)

                # Manual refresh (force_context=True) includes neutral zoom label.
                ref_msg = nav.refresh_snapshot(
                    _snap(_cam_z((2030.0, 0.0, 0.0), zoom=400.0), _stars(5, base_addr=500)),
                    force_context=True,
                )
                self.assertIn(zword, ref_msg)
                self.assertEqual(nav.status()['camera_zoom_ly'], 400.0)

    def test_pure_zoom_sector_flicker_and_panel_suppression_both_langs(self) -> None:
        from types import SimpleNamespace

        def _cam_z(pivot, *, zoom: float, sector: str) -> GalaxyMapCameraView:
            c = _cam(pivot=pivot, zoom=zoom)
            return GalaxyMapCameraView(
                pitch_deg=c.pitch_deg,
                yaw_deg=c.yaw_deg,
                zoom=c.zoom,
                pivot_pos=c.pivot_pos,
                eye_pos=c.eye_pos,
                right_vec=c.right_vec,
                up_vec=c.up_vec,
                forward_vec=c.forward_vec,
                forward_xz=c.forward_xz,
                camera_sector=sector,
            )

        def _snap(cam, stars=(), rc=0):
            return GalaxyMapSnapshot(
                captured_mono=1.0,
                build_id='test',
                camera=cam,
                stars=stars,
                active_render_count=rc,
            )

        for lang, expect_zoom in (('ko', '줌 아웃 258광년'), ('en', 'Zoom out 258 ly')):
            with self.subTest(lang=lang), i18n.use_language(lang):
                now = [10.0]
                nav = GalaxyMapNavigator(clock=lambda: now[0])
                nav.set_anchor(star_pos=(0.0, 0.0, 0.0), star_system='Sol')
                nav.set_map_active(True)
                nav.consume_snapshot(_snap(_cam_z((0.0, 0.0, 0.0), zoom=8.2, sector='Col 285 Sector'), _sample_snapshot().stars, 3))
                # First moving sample with tiny pivot jitter and flickered sector stays silent.
                now[0] = 10.16
                self.assertIsNone(nav.consume_snapshot(_snap(_cam_z((0.2, 0.0, 0.0), zoom=40.0, sector='Wregoe'))))
                # Second sample past 0.40s with < 10 ly pivot delta emits zoom ticker, NOT "0.2 ly, Wregoe".
                now[0] = 10.62
                tick = nav.consume_snapshot(_snap(_cam_z((0.2, 0.0, 0.0), zoom=258.0, sector='Wregoe')))
                self.assertIsNotNone(tick)
                assert tick is not None
                self.assertEqual(tick, expect_zoom)
                self.assertNotIn('Wregoe', tick)

        # _poll_galaxy_map_monitor suppresses speech when not on map_canvas or while in_text_input.
        class _PanelGuardWorker(GalaxyMapRuntimeMixin):
            def __init__(self, *, on_canvas: bool, in_text: bool) -> None:
                self.stop = threading.Event()
                self._galaxy_map_samples = queue.SimpleQueue()
                self.galaxy_map_navigator = GalaxyMapNavigator()
                self.galaxy_map_navigator.set_map_active(True)
                self.dashboard_gate = None
                self.provider = SimpleNamespace(
                    on_map_canvas=lambda: on_canvas,
                    in_text_input=lambda: in_text,
                    publication_ready=threading.Event(),
                )
                self.engine = SimpleNamespace(
                    make_message=lambda txt, prio, key, scope=None: {'text': txt, 'key': key},
                )
                self.state: dict = {}
                self.delivered: list = []

            def _is_game_foreground(self) -> bool:
                return True

            def _read_valid_state(self, key: str):
                return 6 if key == 'navigation.gui_focus' else None

            def deliver(self, msgs) -> None:
                self.delivered.extend(msgs)

            def record(self, _src, _kind, _payload) -> None:
                pass

        for on_canvas, in_text in ((False, False), (True, True), (False, True)):
            w = _PanelGuardWorker(on_canvas=on_canvas, in_text=in_text)
            w._on_galaxy_map_sample(_snap(_cam_z((0.0, 0.0, 0.0), zoom=50.0, sector='Sol'), _sample_snapshot().stars, 3))
            w._poll_galaxy_map_monitor()
            self.assertEqual(w.delivered, [])

    def test_local_zoom_filters_out_distant_galactic_landmarks_both_langs(self) -> None:
        local_stars = (
            GalaxyMapStarView(system_address=1, star_system='Ross 342', star_class='K', star_pos=(0.0, 0.0, 102.0), name_source='catalog'),
            GalaxyMapStarView(system_address=2, star_system='Ross 340', star_class='G', star_pos=(5.0, 0.0, 110.0), name_source='catalog'),
            GalaxyMapStarView(system_address=3, star_system='LP 467-16', star_class='M', star_pos=(-8.0, 2.0, 120.0), name_source='catalog'),
        )
        rohini = GalaxyMapStarView(system_address=9001, star_system='Rohini', star_class='G', star_pos=(-6370.0, -31.8, 4315.0), name_source='custom_db')
        colonia = GalaxyMapStarView(system_address=9002, star_system='Colonia', star_class='G', star_pos=(-9530.0, -910.0, 19808.0), name_source='custom_db')
        landmarks = tuple(
            GalaxyMapStarView(
                system_address=8000 + i,
                star_system=f'Landmark-{i}',
                star_class='G',
                star_pos=(6000.0 + float(i) * 10.0, 0.0, 5000.0),
                name_source='custom_db',
            )
            for i in range(27)
        )

        for lang, load_tok, empty_tok in (
            ('ko', '주변 성계 불러오는 중', '주변 성계가 없습니다'),
            ('en', 'Loading nearby stars', 'No stars visible nearby'),
        ):
            with self.subTest(lang=lang), i18n.use_language(lang):
                now = [10.0]
                nav = GalaxyMapNavigator(clock=lambda: now[0])
                nav.set_anchor(star_pos=(0.0, 0.0, 0.0), star_system='WISE J004945')
                nav.set_map_active(True)

                # 1. Local zoom (107.2 ly) excludes Rohini & Colonia; wrap-around stays inside the 3 local stars.
                local_cam = _cam(pivot=(0.0, 0.0, 104.0), zoom=107.2)
                msg = nav.consume_snapshot(GalaxyMapSnapshot(
                    captured_mono=1.0,
                    build_id='test',
                    camera=local_cam,
                    stars=local_stars + (rohini, colonia),
                    active_render_count=5,
                ))
                self.assertIsNotNone(msg)
                self.assertEqual(nav.status()['item_count'], 3)
                wrapped = nav.step(-1)
                self.assertIn('3/3 LP 467-16', wrapped)
                self.assertNotIn('Rohini', wrapped)
                self.assertNotIn('Colonia', wrapped)

                # 2. Only distant landmarks loaded while streaming (render=1189) -> loading cue, not empty/landmarks.
                now[0] = 10.2
                self.assertIsNone(nav.consume_snapshot(GalaxyMapSnapshot(
                    captured_mono=1.0,
                    build_id='test',
                    camera=_cam(pivot=(50.0, 0.0, 104.0), zoom=107.2),
                    stars=landmarks,
                    active_render_count=1189,
                )))
                now[0] = 10.4
                self.assertIsNone(nav.consume_snapshot(GalaxyMapSnapshot(
                    captured_mono=1.0,
                    build_id='test',
                    camera=_cam(pivot=(50.0, 0.0, 104.0), zoom=107.2),
                    stars=landmarks,
                    active_render_count=1189,
                )))
                now[0] = 10.8
                load_msg = nav.consume_snapshot(GalaxyMapSnapshot(
                    captured_mono=1.0,
                    build_id='test',
                    camera=_cam(pivot=(50.0, 0.0, 104.0), zoom=107.2),
                    stars=landmarks,
                    active_render_count=1189,
                ))
                self.assertIsNotNone(load_msg)
                assert load_msg is not None
                self.assertIn(load_tok, load_msg)
                self.assertTrue(nav.needs_refresh_for_step())
                now[0] = 11.0
                arrived = nav.consume_snapshot(GalaxyMapSnapshot(
                    captured_mono=1.0,
                    build_id='test',
                    camera=_cam(pivot=(50.0, 0.0, 104.0), zoom=107.2),
                    stars=landmarks + local_stars,
                    active_render_count=1189,
                ))
                self.assertIsNotNone(arrived)
                self.assertEqual(nav.status()['item_count'], 3)

                # 3. Inter-arm void at local zoom with only distant landmarks (not streaming) -> empty-void message.
                void_msg = nav.refresh_snapshot(GalaxyMapSnapshot(
                    captured_mono=1.0,
                    build_id='test',
                    camera=_cam(pivot=(0.0, 0.0, 104.0), zoom=100.0),
                    stars=(rohini, colonia),
                    active_render_count=2,
                ))
                self.assertIn(empty_tok, void_msg)
                self.assertEqual(nav.status()['item_count'], 0)

                # 4. Zoomed-out overview (1400 ly) keeps Rohini & Colonia.
                ov_msg = nav.refresh_snapshot(GalaxyMapSnapshot(
                    captured_mono=1.0,
                    build_id='test',
                    camera=_cam(pivot=(0.0, 0.0, 104.0), zoom=1400.0),
                    stars=(rohini, colonia),
                    active_render_count=2,
                ))
                self.assertIn('Rohini', ov_msg)
                self.assertEqual(nav.status()['item_count'], 2)

                # 5. Zoomed in right next to Rohini -> keeps Rohini because it is local to the camera.
                near_rohini = nav.refresh_snapshot(GalaxyMapSnapshot(
                    captured_mono=1.0,
                    build_id='test',
                    camera=_cam(pivot=(-6360.0, -30.0, 4305.0), zoom=80.0),
                    stars=(rohini, colonia),
                    active_render_count=2,
                ))
                self.assertIn('Rohini', near_rohini)
                self.assertEqual(nav.status()['item_count'], 1)

    def test_note_star_selected_suppresses_post_snap_settle_and_resumes_on_manual_pan_ko_en(self) -> None:
        star1 = GalaxyMapStarView(system_address=101, star_system='Alpha', star_class='G', star_pos=(1.0, 0.0, 0.0))
        star2 = GalaxyMapStarView(system_address=202, star_system='Beta', star_class='K', star_pos=(6.0, 0.0, 0.0))

        def _cam_sel(pivot: tuple[float, float, float], selected: int | None) -> GalaxyMapCameraView:
            c = _cam(pivot=pivot, zoom=20.0)
            return GalaxyMapCameraView(
                pitch_deg=c.pitch_deg,
                yaw_deg=c.yaw_deg,
                zoom=c.zoom,
                pivot_pos=c.pivot_pos,
                eye_pos=c.eye_pos,
                right_vec=c.right_vec,
                up_vec=c.up_vec,
                forward_vec=c.forward_vec,
                forward_xz=c.forward_xz,
                hovered_system_address=selected,
                selected_system_address=selected,
                camera_sector='Test Sector',
            )

        for lang in ('ko', 'en'):
            with self.subTest(lang=lang), i18n.use_language(lang):
                now = [5.0]
                nav = GalaxyMapNavigator(settle_seconds=0.14, clock=lambda: now[0])
                nav.set_map_active(True)
                nav.set_anchor(star_pos=(0.0, 0.0, 0.0), star_system='Sol')
                init_msg = nav.consume_snapshot(GalaxyMapSnapshot(
                    captured_mono=1.0, build_id='test',
                    camera=_cam_sel((0.0, 0.0, 0.0), None),
                    stars=(star1, star2), active_render_count=2,
                ))
                self.assertIsNotNone(init_msg)
                nav.step(1)
                self.assertEqual(nav.current_star().system_address, 202)
                self.assertTrue(nav.has_unsnapped_target())

                nav.note_star_selected(202)
                self.assertFalse(nav.has_unsnapped_target())

                # Stale pre-snap sample (selected=None) is ignored without speaking or restoring unsnapped state.
                now[0] = 5.16
                self.assertIsNone(nav.consume_snapshot(GalaxyMapSnapshot(
                    captured_mono=1.0, build_id='test',
                    camera=_cam_sel((0.0, 0.0, 0.0), None),
                    stars=(star1, star2), active_render_count=2,
                )))
                self.assertFalse(nav.has_unsnapped_target())

                # Post-snap arrival silently syncs baseline and keeps focus on Beta.
                now[0] = 5.32
                self.assertIsNone(nav.consume_snapshot(GalaxyMapSnapshot(
                    captured_mono=1.0, build_id='test',
                    camera=_cam_sel((6.0, 0.0, 0.0), 202),
                    stars=(star1, star2), active_render_count=2,
                )))
                self.assertEqual(nav.current_star().system_address, 202)
                self.assertFalse(nav.has_unsnapped_target())

                # Manual pan > 3 ly exits quiet absorption and resumes normal settle announcement.
                now[0] = 5.48
                self.assertIsNone(nav.consume_snapshot(GalaxyMapSnapshot(
                    captured_mono=1.0, build_id='test',
                    camera=_cam_sel((14.0, 0.0, 0.0), 202),
                    stars=(star1, star2), active_render_count=2,
                )))
                self.assertIsNone(nav._post_snap)
                now[0] = 5.70
                settled = nav.consume_snapshot(GalaxyMapSnapshot(
                    captured_mono=1.0, build_id='test',
                    camera=_cam_sel((14.0, 0.0, 0.0), 202),
                    stars=(star1, star2), active_render_count=2,
                ))
                self.assertIsNotNone(settled)

                # reset() / set_map_active(False) clears _post_snap cleanly.
                nav.note_star_selected(202)
                self.assertIsNotNone(nav._post_snap)
                nav.set_map_active(False)
                self.assertIsNone(nav._post_snap)

    def test_dense_core_star_cap_settles_without_infinite_loading(self) -> None:
        cam = _cam(pivot=(0.0, 0.0, 0.0), zoom=80.0)
        capped_stars = tuple(
            GalaxyMapStarView(
                system_address=10_000 + i,
                star_system=f'Core Star {i}',
                star_class='G',
                star_pos=(float(i % 20), 0.0, float((i // 20) % 20)),
                name_source='catalog',
            )
            for i in range(1500)
        )
        snap_capped = GalaxyMapSnapshot(
            captured_mono=2.0,
            build_id='test',
            camera=cam,
            stars=capped_stars,
            active_render_count=2400,
            max_stars=1500,
        )
        self.assertFalse(gmn._is_streaming_incomplete(snap_capped))
        self.assertFalse(gmn._is_streaming_incomplete(GalaxyMapSnapshot(
            captured_mono=2.0,
            build_id='test',
            camera=cam,
            stars=capped_stars,
            active_render_count=2400,
            max_stars=None,
        )))
        with i18n.use_language('en'):
            nav = GalaxyMapNavigator()
            nav.set_map_active(True)
            msg = nav.consume_snapshot(snap_capped)
            self.assertIsNotNone(msg)
            self.assertNotIn('Loading nearby stars', msg)
            self.assertIn('Core Star', msg)
            self.assertFalse(nav.needs_refresh_for_step())


if __name__ == '__main__':
    unittest.main()
