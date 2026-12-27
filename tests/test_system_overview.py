"""Offline bilingual tests for concise verified post-jump system overview (Issue #78 / #234)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import queue
import threading
import time
from types import SimpleNamespace
import unittest

from elite_access.accessibility import AccessibilityEngine, FOCUS, INFO
from elite_access.assistive_controls import AssistiveController
from elite_access.dashboard import ShipDashboard
from elite_access.i18n import current_language, use_language
from elite_access.protocol import Observation
from elite_access.runtime.assists import AssistsMixin
from elite_access.runtime.enhanced_beacon_sync import EnhancedBeaconSyncMixin, POST_JUMP_SPEECH_QUIET_S
from elite_access.runtime.poll_loop import PollLoopMixin
from elite_access.ship_feedback import ShipOperationFeedback
from elite_access.system_overview import extract_system_overview_fields, format_system_overview


class SystemOverviewTests(unittest.TestCase):
    def setUp(self) -> None:
        self.now = datetime(2026, 12, 26, 12, 0, 0, tzinfo=timezone.utc)
        self.seq = 0
        self.engine = AccessibilityEngine(now=lambda: self.now)
        self.feedback = ShipOperationFeedback(self.engine)

    def _emit(self, event: str, payload: dict, *, verbosity: str = 'normal'):
        self.seq += 1
        data = {'event': event, 'timestamp': self.now.isoformat(), **payload}
        obs = Observation('build', 'sess', self.seq, self.now.isoformat(), 'journal', event, data)
        self.engine.consume(obs)
        return self.feedback.on_observation(obs, verbosity=verbosity)

    def test_inhabited_system_overview_after_safety_alert(self) -> None:
        self._emit('LoadGame', {'GameMode': 'Solo', 'FuelCapacity': 8.0})
        self.now += timedelta(seconds=1)
        msgs = self._emit('FSDJump', {
            'StarSystem': 'Lave',
            'StarClass': 'G',
            'FuelLevel': 6.0,
            'SystemSecurity': '$SYSTEM_SECURITY_medium;',
            'SystemAllegiance': 'Alliance',
            'SystemEconomy': '$economy_Agri;',
            'SystemEconomy_Localised': 'Agriculture',
            'Population': 12345678,
        })
        self.assertEqual(len(msgs), 2)
        self.assertEqual(msgs[0].priority, FOCUS)
        self.assertEqual(msgs[0].key, 'ship:fsd_arrival_safety')
        self.assertEqual(msgs[1].priority, INFO)
        self.assertEqual(msgs[1].key, 'ship:fsd_system_overview')
        if current_language() == 'ko':
            self.assertEqual(msgs[1].text, 'G형 연료 보충 가능, 보통 보안, 동맹, Agriculture, 유인 성계')
        else:
            self.assertEqual(msgs[1].text, 'Class G scoopable, Medium Security, Alliance, Agriculture, Inhabited')

    def test_uninhabited_system_omits_empty_and_raw_tokens(self) -> None:
        with use_language('en'):
            txt = format_system_overview({
                'StarClass': 'M',
                'SystemAllegiance': '',
                'SystemEconomy': '$economy_None;',
                'SystemSecurity': '$GAlaxy_None;',
                'Population': 0,
            })
            self.assertEqual(txt, 'Class M scoopable, Uninhabited')
        with use_language('ko'):
            txt_ko = format_system_overview({
                'StarClass': 'T',
                'SystemAllegiance': 'None',
                'SystemEconomy': '$economy_None;',
                'Population': 0,
            })
            self.assertEqual(txt_ko, 'T형 연료 보충 불가, 무인 성계')

    def test_minimal_payload_emits_no_overview(self) -> None:
        self._emit('LoadGame', {'GameMode': 'Solo', 'FuelCapacity': 4.0})
        self.now += timedelta(seconds=1)
        msgs = self._emit('FSDJump', {'StarSystem': 'Dromi', 'FuelLevel': 3.0})
        self.assertEqual([m.key for m in msgs], ['ship:fsd_arrival_safety'])

    def test_quiet_verbosity_suppresses_overview(self) -> None:
        self._emit('LoadGame', {'GameMode': 'Solo', 'FuelCapacity': 8.0})
        self.now += timedelta(seconds=1)
        msgs = self._emit('FSDJump', {
            'StarSystem': 'Lave', 'StarClass': 'G', 'Population': 1000,
        }, verbosity='quiet')
        self.assertEqual(msgs, [])

    def test_start_jump_star_carries_only_to_matching_system(self) -> None:
        self._emit('LoadGame', {'GameMode': 'Solo', 'FuelCapacity': 8.0})
        self.now += timedelta(seconds=1)
        self._emit('StartJump', {'JumpType': 'Hyperspace', 'StarSystem': 'Sol', 'StarClass': 'G'})
        self.now += timedelta(seconds=5)
        msgs = self._emit('FSDJump', {'StarSystem': 'Sol', 'FuelLevel': 6.0})
        self.assertEqual([m.key for m in msgs], ['ship:fsd_arrival_safety', 'ship:fsd_system_overview'])
        self.assertIn('G', msgs[1].text)

        # Mismatched system must NOT inherit previous star class.
        self.now += timedelta(seconds=1)
        self._emit('StartJump', {'JumpType': 'Hyperspace', 'StarSystem': 'Alpha', 'StarClass': 'O'})
        self.now += timedelta(seconds=5)
        msgs_mismatch = self._emit('FSDJump', {'StarSystem': 'Beta', 'FuelLevel': 6.0})
        self.assertEqual([m.key for m in msgs_mismatch], ['ship:fsd_arrival_safety'])

        # LoadGame / Died clears pending star class.
        self.now += timedelta(seconds=1)
        self._emit('StartJump', {'JumpType': 'Hyperspace', 'StarSystem': 'Gamma', 'StarClass': 'A'})
        self.now += timedelta(seconds=1)
        self._emit('LoadGame', {'GameMode': 'Solo', 'FuelCapacity': 8.0})
        self.now += timedelta(seconds=1)
        msgs_after_load = self._emit('FSDJump', {'StarSystem': 'Gamma', 'FuelLevel': 6.0})
        self.assertEqual([m.key for m in msgs_after_load], ['ship:fsd_arrival_safety'])

    def test_state_catalog_and_dashboard_location_detail(self) -> None:
        self._emit('Location', {
            'StarSystem': 'Sol',
            'Docked': False,
            'StarClass': 'G',
            'SystemSecurity_Localised': 'High Security',
            'SystemAllegiance': 'Federation',
            'SystemEconomy_Localised': 'Refinery',
            'Population': 22000000000,
        })
        fields = extract_system_overview_fields({
            'StarClass': 'G',
            'SystemSecurity_Localised': 'High Security',
            'SystemAllegiance': 'Federation',
            'SystemEconomy_Localised': 'Refinery',
            'Population': 22000000000,
        })
        self.assertEqual(fields['location.star_class'], 'G')
        self.assertEqual(fields['location.system_population'], 22000000000)

        dash = ShipDashboard(self.engine)
        with use_language('en'):
            items_en = dash._build_category_items('summary')
            loc_en = next(i for i in items_en if i.id == 'sum.location')
            self.assertIsNotNone(loc_en.detail_text)
            self.assertIn('Federation', loc_en.detail_text)
            self.assertIn('Refinery', loc_en.detail_text)
        with use_language('ko'):
            items_ko = dash._build_category_items('summary')
            loc_ko = next(i for i in items_ko if i.id == 'sum.location')
            self.assertIsNotNone(loc_ko.detail_text)
            self.assertIn('연방', loc_ko.detail_text)
            self.assertIn('유인 성계', loc_ko.detail_text)

        # StartJump clears overview fields so destination transitions never show stale metadata.
        self.now += timedelta(seconds=1)
        self._emit('StartJump', {'JumpType': 'Hyperspace', 'StarSystem': 'Alpha', 'StarClass': 'O'})
        items_jump = dash._build_category_items('summary')
        loc_jump = next(i for i in items_jump if i.id == 'sum.location')
        self.assertIsNone(loc_jump.detail_text)

        # LoadGame also clears system overview metadata.
        self.now += timedelta(seconds=1)
        self._emit('Location', {'StarSystem': 'Sol', 'Docked': False, 'StarClass': 'G', 'Population': 100})
        self.now += timedelta(seconds=1)
        self._emit('LoadGame', {'GameMode': 'Solo', 'FuelCapacity': 8.0})
        items_after = dash._build_category_items('summary')
        loc_after = next(i for i in items_after if i.id == 'sum.location')
        self.assertIsNone(loc_after.detail_text)

    def test_auto_dethrottle_prioritizes_arrival_and_overview_via_controller(self) -> None:
        ctrl = AssistiveController(self.engine, ship_feedback=True)
        ctrl._ship_feedback.post_jump_avoidance_enabled = True
        ctrl._ship_feedback.seamless_post_jump_beacon = True

        self.seq += 1
        load_obs = Observation('build', 'sess', self.seq, self.now.isoformat(), 'journal', 'LoadGame', {
            'event': 'LoadGame', 'timestamp': self.now.isoformat(), 'GameMode': 'Solo', 'FuelCapacity': 8.0,
        })
        ctrl.consume(load_obs)
        self.now += timedelta(seconds=1)
        self.seq += 1
        jump_obs = Observation('build', 'sess', self.seq, self.now.isoformat(), 'journal', 'FSDJump', {
            'event': 'FSDJump',
            'timestamp': self.now.isoformat(),
            'StarSystem': 'Baker',
            'StarClass': 'M',
            'FuelLevel': 6.0,
            'SystemSecurity': '$SYSTEM_SECURITY_medium;',
            'SystemSecurity_Localised': 'Medium Security',
            'SystemAllegiance': 'Independent',
            'SystemEconomy_Localised': 'Industrial',
            'Population': 50000,
        })
        msgs = ctrl.consume(jump_obs)
        self.assertEqual([m.key for m in msgs], [
            'journal:FSDJump',
            'ship:fsd_system_overview',
            'ship:fsd_arrival_safety',
        ])
        self.assertEqual([m.priority for m in msgs], [FOCUS + 2, FOCUS + 1, FOCUS])

        ctrl.verbosity = 'quiet'
        self.now += timedelta(seconds=1)
        self.seq += 1
        jump_quiet = Observation('build', 'sess', self.seq, self.now.isoformat(), 'journal', 'FSDJump', {
            'event': 'FSDJump', 'timestamp': self.now.isoformat(), 'StarSystem': 'QuietSys', 'StarClass': 'G', 'Population': 1,
        })
        self.assertEqual(ctrl.consume(jump_quiet), [])

        # Manual braking mode (auto-dethrottle OFF) keeps safety alert first.
        ctrl.verbosity = 'normal'
        ctrl._ship_feedback.post_jump_avoidance_enabled = False
        self.now += timedelta(seconds=1)
        self.seq += 1
        jump_manual = Observation('build', 'sess', self.seq, self.now.isoformat(), 'journal', 'FSDJump', {
            'event': 'FSDJump', 'timestamp': self.now.isoformat(), 'StarSystem': 'ManualSys', 'StarClass': 'K', 'Population': 1,
        })
        manual_msgs = ctrl.consume(jump_manual)
        self.assertEqual([m.key for m in manual_msgs], [
            'ship:fsd_arrival_safety',
            'journal:FSDJump',
            'ship:fsd_system_overview',
        ])

    def test_security_localised_mapped_in_ko_and_preserved_in_en(self) -> None:
        cases = (
            ('$SYSTEM_SECURITY_high;', 'High Security', '높은 보안', 'High Security'),
            ('$SYSTEM_SECURITY_medium;', 'Medium Security', '보통 보안', 'Medium Security'),
            ('$SYSTEM_SECURITY_low;', 'Low Security', '낮은 보안', 'Low Security'),
            ('$GAlAXY_MAP_INFO_state_anarchy;', 'Anarchy', '무법 지대', 'Anarchy'),
            ('$GAlAXY_MAP_INFO_state_lawless;', 'Lawless', '치안 없음', 'Lawless'),
            ('$GAlAXY_MAP_INFO_state_anarchy;', 'Un-policed', '치안 없음', 'Un-policed'),
            ('$CUSTOM_SEC;', 'Custom Tier', 'Custom Tier', 'Custom Tier'),
        )
        for raw, loc, exp_ko, exp_en in cases:
            with self.subTest(loc=loc):
                payload = {'StarClass': 'M', 'SystemSecurity': raw, 'SystemSecurity_Localised': loc, 'Population': 0}
                with use_language('ko'):
                    self.assertIn(exp_ko, format_system_overview(payload))
                with use_language('en'):
                    self.assertIn(exp_en, format_system_overview(payload))

        self._emit('Location', {
            'StarSystem': 'SecKo', 'Docked': False, 'StarClass': 'G',
            'SystemSecurity_Localised': 'High Security', 'Population': 100,
        })
        dash = ShipDashboard(self.engine)
        with use_language('ko'):
            loc_item = next(i for i in dash._build_category_items('summary') if i.id == 'sum.location')
            self.assertIn('높은 보안', loc_item.detail_text)

        self.now += timedelta(seconds=1)
        self._emit('Location', {
            'StarSystem': 'UnpolKo', 'Docked': False, 'StarClass': 'M',
            'SystemSecurity': '$GAlAXY_MAP_INFO_state_anarchy;',
            'SystemSecurity_Localised': 'Un-policed', 'Population': 0,
        })
        with use_language('ko'):
            loc_item2 = next(i for i in dash._build_category_items('summary') if i.id == 'sum.location')
            self.assertIn('치안 없음', loc_item2.detail_text)

    def test_post_jump_suppresses_charge_off_and_cooldown_on_only(self) -> None:
        flag_main = 1 << 24
        flag_sc = 1 << 4
        flag_chg = 1 << 17
        flag_cd = 1 << 18

        def _status(flags: int):
            self.now += timedelta(seconds=1)
            return self._emit_status(flags)

        self._emit_status(flag_main | flag_sc | flag_chg)
        self.now += timedelta(seconds=1)
        self._emit('FSDJump', {'StarSystem': 'Sol', 'FuelLevel': 6.0})

        # First charge-off and cooldown-on after FSDJump are muted.
        self.assertEqual([m.key for m in _status(flag_main | flag_sc)], [])
        self.assertEqual([m.key for m in _status(flag_main | flag_sc | flag_cd)], [])
        # Cooldown completion ALWAYS speaks!
        done_msgs = _status(flag_main | flag_sc)
        self.assertEqual([m.key for m in done_msgs], ['ship:fsd_cooldown'])

        # Cancelled charge without FSDJump STILL speaks charge ended.
        _status(flag_main | flag_sc | flag_chg)
        cancel_msgs = _status(flag_main | flag_sc)
        self.assertEqual([m.key for m in cancel_msgs], ['ship:fsd_charging'])

        # Interdicted and SupercruiseExit clear suppression flags symmetrically.
        self._emit('FSDJump', {'StarSystem': 'Alpha', 'FuelLevel': 6.0})
        self.assertTrue(self.feedback._suppress_next_fsd_cooldown_on)
        self._emit('Interdicted', {'Submitted': True})
        self.assertFalse(self.feedback._suppress_next_fsd_charge_off)
        self.assertFalse(self.feedback._suppress_next_fsd_cooldown_on)

        self._emit('FSDJump', {'StarSystem': 'Beta', 'FuelLevel': 6.0})
        self.assertTrue(self.feedback._suppress_next_fsd_cooldown_on)
        self._emit('SupercruiseExit', {'Body': 'Beta', 'BodyType': 'Star'})
        self.assertFalse(self.feedback._suppress_next_fsd_charge_off)
        self.assertFalse(self.feedback._suppress_next_fsd_cooldown_on)

    def _emit_status(self, flags: int):
        self.seq += 1
        data = {
            'event': 'Status', 'timestamp': self.now.isoformat(),
            'Flags': flags, 'Pips': [4, 4, 4], 'FireGroup': 0,
        }
        obs = Observation('build', 'sess', self.seq, self.now.isoformat(), 'status', 'Status', data)
        self.engine.consume(obs)
        return self.feedback.on_observation(obs, verbosity='normal')

    def test_enhanced_beacon_quiets_non_urgent_cues_during_post_jump_window(self) -> None:
        class _Host(EnhancedBeaconSyncMixin):
            def __init__(self) -> None:
                self.engine = SimpleNamespace(make_message=lambda text, prio, key, scope='': (text, prio, key))
                self._enhanced_speech_queue = queue.Queue()
                self.spatial_beacon = SimpleNamespace(enabled=True)
                self.dashboard_gate = None
                self.stop = threading.Event()
                self._last_beacon_mode_decision = None
                self._last_fsd_jump_arrival_mono = time.monotonic()
                self.delivered: list[tuple[str, int, str]] = []

            def _read_valid_state(self, sid: str):
                return True if sid == 'flight.supercruise' else ('ship' if sid == 'context.vehicle' else 0)

            def _is_in_game_cockpit(self) -> bool:
                return True

            def _is_game_foreground(self) -> bool:
                return True

            def deliver(self, msgs) -> None:
                self.delivered.extend(msgs)

        host = _Host()
        # Inside 4.0s post-jump lock window: detour_enter/countdown/turn_settle muted.
        host._enhanced_speech_queue.put(('항성 우회', 66, 'beacon:detour_enter'))
        host._enhanced_speech_queue.put(('왼쪽으로 60도', 46, 'beacon:countdown:60'))
        host._drain_enhanced_speech()
        self.assertEqual(host.delivered, [])

        # Urgent priority >= 75 and path_clear still pass through immediately.
        host._enhanced_speech_queue.put(('열 위험', 80, 'beacon:heat'))
        host._drain_enhanced_speech()
        self.assertEqual(len(host.delivered), 1)
        self.assertEqual(host.delivered[0][0], '열 위험')

        host.delivered.clear()
        host._enhanced_speech_queue.put(('경로 개방', 60, 'beacon:path_clear'))
        host._drain_enhanced_speech()
        self.assertEqual(len(host.delivered), 1)
        self.assertEqual(host.delivered[0][0], '경로 개방')

        # After POST_JUMP_SPEECH_QUIET_S elapses, normal countdown cues resume.
        host.delivered.clear()
        host._last_fsd_jump_arrival_mono = time.monotonic() - (POST_JUMP_SPEECH_QUIET_S + 0.5)
        host._enhanced_speech_queue.put(('왼쪽으로 45도', 46, 'beacon:countdown:45'))
        host._drain_enhanced_speech()
        self.assertEqual(len(host.delivered), 1)
        self.assertEqual(host.delivered[0][0], '왼쪽으로 45도')

    def test_verbose_repeat_never_emits_raw_dollar_tokens_ko_en(self) -> None:
        # Issue #266: raw Frontier $ tokens in SystemSecurity / SystemEconomy must not enter StateCatalog
        raw_fields = extract_system_overview_fields({
            'StarClass': 'M',
            'SystemSecurity': '$GAlaxy_None;',
            'SystemEconomy': '$economy_Agri;',
            'Population': 0,
        })
        self.assertNotIn('location.system_security', raw_fields)
        self.assertNotIn('location.system_economy', raw_fields)

        known_sec_fields = extract_system_overview_fields({
            'SystemSecurity': '$SYSTEM_SECURITY_medium;',
            'SystemEconomy': '$economy_None;',
        })
        self.assertEqual(known_sec_fields.get('location.system_security'), 'Medium Security')
        self.assertNotIn('location.system_economy', known_sec_fields)

        for lang in ('ko', 'en'):
            with self.subTest(lang=lang), use_language(lang):
                eng = AccessibilityEngine(now=lambda: self.now)
                ctrl = AssistiveController(eng, verbosity='verbose', ship_feedback=True)
                obs = Observation('build', 'sess', 1, self.now.isoformat(), 'journal', 'FSDJump', {
                    'event': 'FSDJump',
                    'timestamp': self.now.isoformat(),
                    'StarSystem': 'Col 285 Sector XY-Z',
                    'StarClass': 'M',
                    'SystemSecurity': '$GAlaxy_None;',
                    'SystemEconomy': '$economy_Agri;',
                    'Population': 0,
                })
                ctrl.consume(obs)
                repeat_msgs = ctrl.handle_command('repeat')
                self.assertTrue(repeat_msgs)
                combined = ' '.join(m.text for m in repeat_msgs)
                self.assertNotIn('$', combined)
                self.assertNotIn('GAlaxy_None', combined)
                self.assertNotIn('economy_Agri', combined)

    def test_dashboard_location_detail_promotes_startjump_star_class_ko_en(self) -> None:
        # Issue #265: StartJump (with StarClass) -> live FSDJump (without StarClass) -> dashboard shows star class
        self._emit('LoadGame', {'GameMode': 'Solo', 'FuelCapacity': 8.0})
        self.now += timedelta(seconds=1)
        self._emit('StartJump', {'JumpType': 'Hyperspace', 'StarSystem': 'Sol', 'StarClass': 'G'})
        self.now += timedelta(seconds=5)
        self._emit('FSDJump', {
            'StarSystem': 'Sol',
            'FuelLevel': 6.0,
            'SystemSecurity_Localised': 'High Security',
            'SystemAllegiance': 'Federation',
            'Population': 22000000000,
        })
        dash = ShipDashboard(self.engine)
        with use_language('ko'):
            loc_ko = next(i for i in dash._build_category_items('summary') if i.id == 'sum.location')
            self.assertIsNotNone(loc_ko.detail_text)
            self.assertIn('G형 연료 보충 가능', loc_ko.detail_text)
        with use_language('en'):
            loc_en = next(i for i in dash._build_category_items('summary') if i.id == 'sum.location')
            self.assertIsNotNone(loc_en.detail_text)
            self.assertIn('Class G scoopable', loc_en.detail_text)

        # Mismatched system must NOT inherit previous pending StartJump star class
        self.now += timedelta(seconds=1)
        self._emit('StartJump', {'JumpType': 'Hyperspace', 'StarSystem': 'Alpha', 'StarClass': 'O'})
        self.now += timedelta(seconds=5)
        self._emit('FSDJump', {'StarSystem': 'Beta', 'FuelLevel': 5.0, 'Population': 0})
        with use_language('en'):
            loc_beta = next(i for i in dash._build_category_items('summary') if i.id == 'sum.location')
            self.assertIsNotNone(loc_beta.detail_text)
            self.assertNotIn('Class O', loc_beta.detail_text)

    def test_low_criminal_security_localized_in_ko_and_preserved_in_en(self) -> None:
        for payload in (
            {'StarClass': 'T', 'SystemSecurity': '$GALAXY_MAP_SECURITY_low_criminal;', 'Population': 100},
            {
                'StarClass': 'T',
                'SystemSecurity': '$GALAXY_MAP_SECURITY_low_criminal;',
                'SystemSecurity_Localised': 'Low Criminal',
                'Population': 100,
            },
            {'StarClass': 'T', 'SystemSecurity_Localised': 'Low Criminal', 'Population': 100},
        ):
            with self.subTest(payload=payload):
                with use_language('ko'):
                    self.assertIn('낮은 보안 범죄 구역', format_system_overview(payload))
                with use_language('en'):
                    self.assertIn('Low Criminal', format_system_overview(payload))
                fields = extract_system_overview_fields(payload)
                self.assertEqual(fields.get('location.system_security'), 'Low Criminal')

    def _make_defer_host(self):
        class _DeferHost(AssistsMixin, PollLoopMixin):
            def __init__(self) -> None:
                self.stop = threading.Event()
                self._post_jump_complete_queue: queue.SimpleQueue = queue.SimpleQueue()
                self._post_jump_abort_queue: queue.SimpleQueue = queue.SimpleQueue()
                self._post_jump_avoidance_enabled = True
                self.post_jump_avoidance = SimpleNamespace(active=False, reset=lambda: None)
                self._pending_fsd_jump_arrival = ('K', 'mandalay')
                self._deferred_post_jump_overview = None
                self.controller = SimpleNamespace(verbosity='normal')
                self.provider = None
                self._in_game = True
                self._awaiting_cockpit_location = False
                self._ship_destroyed = False
                self._frontend_blocked = False
                self.delivered: list[list] = []
                self.records: list[tuple[str, str, dict]] = []
                self.made_messages: list[tuple[str, int, str, str, float]] = []
                self.engine = SimpleNamespace(
                    session_active=True,
                    _official_stream_ended=False,
                    make_message=self._make_msg,
                )
                # Minimal stubs for _reset_session_runtime_state
                noop = SimpleNamespace(reset=lambda: None)
                self.ship_computer_monitor = noop
                self.flight_monitor = noop
                self.attitude_monitor = noop
                self.planetary_monitor = noop
                self.docking_monitor = noop
                self.combat_survival_monitor = noop
                self.combat_tactical_monitor = None
                self.spatial_beacon = None
                self.combat_audio = None
                self.obstacle_advisor = noop
                self.star_avoidance = noop
                self.compass_align = None
                self._whisper_gate = noop
                self.horizon_beacon = None
                self.docking_beacon = None
                self.proximity_beacon = None
                self.dashboard_gate = None
                self._ship_computer_samples = queue.SimpleQueue()
                self._orbital_samples = queue.SimpleQueue()
                self._docking_samples = queue.SimpleQueue()
                self._combat_survival_samples = queue.SimpleQueue()
                self._collision_samples = queue.SimpleQueue()
                self._radar_samples = queue.SimpleQueue()
                self._escape_aligned_queue = queue.SimpleQueue()
                self._escape_align_active = False
                self._escape_probe_active = False

            def _make_msg(self, text: str, prio: int, key: str, scope: str = 'status'):
                ts = time.monotonic()
                self.made_messages.append((text, prio, key, scope, ts))
                return SimpleNamespace(text=text, priority=prio, key=key, scope=scope, made_at=ts)

            def _is_in_game_cockpit(self) -> bool:
                return self._in_game

            def _provider_frontend_blocked(self) -> bool:
                return self._frontend_blocked

            def _activate_seamless_beacon(self) -> bool:
                return True

            def _fresh_heat_pct(self):
                return 82.0

            def _drain_queue(self, q) -> None:
                while not q.empty():
                    try:
                        q.get_nowait()
                    except Exception:
                        break

            def deliver(self, msgs) -> None:
                self.delivered.append(list(msgs))

            def record(self, src: str, kind: str, payload: dict) -> None:
                self.records.append((src, kind, payload))

        return _DeferHost()

    def test_post_jump_overview_deferred_until_avoidance_completes_ko_en(self) -> None:
        for lang in ('ko', 'en'):
            with self.subTest(lang=lang), use_language(lang):
                overview_txt = (
                    'K형 연료 보충 가능, 보통 보안, 독립, Refinery, 유인 성계'
                    if lang == 'ko'
                    else 'Class K scoopable, Medium Security, Independent, Refinery, Inhabited'
                )
                msg_jump = SimpleNamespace(key='journal:FSDJump', priority=FOCUS + 2, text='jump')
                msg_ov = SimpleNamespace(key='ship:fsd_system_overview', priority=FOCUS + 1, text=overview_txt)
                msg_safety = SimpleNamespace(key='ship:fsd_arrival_safety', priority=FOCUS, text='safety')

                # Enabled: strips only ship:fsd_system_overview and holds across long active maneuver.
                host = self._make_defer_host()
                kept = host._maybe_defer_post_jump_overview([msg_jump, msg_ov, msg_safety])
                self.assertEqual([m.key for m in kept], ['journal:FSDJump', 'ship:fsd_arrival_safety'])
                self.assertIsNotNone(host._deferred_post_jump_overview)

                host.post_jump_avoidance.active = True
                host._deferred_post_jump_overview['armed_mono'] = time.monotonic() - 12.0
                host._poll_post_jump_complete()
                self.assertEqual(host.delivered, [])
                self.assertIsNotNone(host._deferred_post_jump_overview)
                self.assertTrue(host._deferred_post_jump_overview['seen_active'])

                # Completion (seamless_ready): overview (FOCUS+1) precedes turn/ready cue (FOCUS) with fresh lease.
                t_before = time.monotonic()
                host.post_jump_avoidance.active = False
                host._post_jump_complete_queue.put('seamless_ready')
                host._poll_post_jump_complete()
                self.assertEqual(len(host.delivered), 1)
                batch = host.delivered[0]
                self.assertEqual([m.key for m in batch[:1]], ['ship:fsd_system_overview'])
                self.assertEqual(batch[0].priority, FOCUS + 1)
                self.assertEqual(batch[0].text, overview_txt)
                self.assertGreaterEqual(batch[0].made_at, t_before)
                self.assertTrue(batch[1].key.startswith('flight:post_jump_avoidance_complete:'))
                self.assertEqual(batch[1].priority, FOCUS)
                self.assertIsNone(host._deferred_post_jump_overview)

                # Completion (thermal_warning, prio 82): thermal alert precedes overview.
                host2 = self._make_defer_host()
                host2._maybe_defer_post_jump_overview([msg_jump, msg_ov, msg_safety])
                host2.post_jump_avoidance.active = True
                host2._poll_post_jump_complete()
                host2.post_jump_avoidance.active = False
                host2._post_jump_complete_queue.put('thermal_warning')
                host2._poll_post_jump_complete()
                self.assertEqual(len(host2.delivered), 1)
                tbatch = host2.delivered[0]
                self.assertTrue(tbatch[0].key.startswith('flight:post_jump_avoidance_complete:'))
                self.assertEqual(tbatch[0].priority, 82)
                self.assertEqual(tbatch[1].key, 'ship:fsd_system_overview')
                self.assertEqual(tbatch[1].priority, FOCUS + 1)

                # Disabled or missing post_jump_avoidance: delivers overview immediately.
                for pja_obj, enabled in ((SimpleNamespace(active=False), False), (None, True)):
                    host3 = self._make_defer_host()
                    host3.post_jump_avoidance = pja_obj
                    host3._post_jump_avoidance_enabled = enabled
                    kept3 = host3._maybe_defer_post_jump_overview([msg_jump, msg_ov, msg_safety])
                    self.assertEqual([m.key for m in kept3], [
                        'journal:FSDJump', 'ship:fsd_system_overview', 'ship:fsd_arrival_safety',
                    ])
                    self.assertIsNone(host3._deferred_post_jump_overview)

    def test_post_jump_overview_abort_fallback_transient_flags_zero_and_reset_symmetry(self) -> None:
        for lang in ('ko', 'en'):
            with self.subTest(lang=lang), use_language(lang):
                ov_msg = SimpleNamespace(key='ship:fsd_system_overview', priority=FOCUS + 1, text='Class K scoopable')

                # 1. Transient Flags=0 survives while _pending_fsd_jump_arrival is set and session live.
                h_trans = self._make_defer_host()
                h_trans._maybe_defer_post_jump_overview([ov_msg])
                h_trans._in_game = False
                h_trans._poll_post_jump_complete()
                self.assertIsNotNone(h_trans._deferred_post_jump_overview)
                h_trans._in_game = True
                h_trans._post_jump_complete_queue.put('seamless_ready')
                h_trans._poll_post_jump_complete()
                self.assertEqual(len(h_trans.delivered), 1)
                self.assertEqual(h_trans.delivered[0][0].key, 'ship:fsd_system_overview')

                # 2. Genuine exit/reset clears deferred overview.
                for mode in ('ship_destroyed', 'frontend_blocked', 'stream_ended', 'reset_state'):
                    h_exit = self._make_defer_host()
                    h_exit._maybe_defer_post_jump_overview([ov_msg])
                    h_exit._in_game = False
                    if mode == 'ship_destroyed':
                        h_exit._ship_destroyed = True
                        h_exit._poll_post_jump_complete()
                    elif mode == 'frontend_blocked':
                        h_exit._frontend_blocked = True
                        h_exit._poll_post_jump_complete()
                    elif mode == 'stream_ended':
                        h_exit.engine._official_stream_ended = True
                        h_exit._poll_post_jump_complete()
                    else:
                        h_exit._reset_session_runtime_state(awaiting_cockpit_location=True, ship_destroyed=False)
                    self.assertIsNone(h_exit._deferred_post_jump_overview, msg=mode)

                # 3. Aborts: human_override and disabled flush overview; drop reasons discard silently.
                h_ovr = self._make_defer_host()
                h_ovr._maybe_defer_post_jump_overview([ov_msg])
                h_ovr._post_jump_abort_queue.put(('human_override', {}))
                h_ovr._poll_post_jump_complete()
                self.assertEqual(len(h_ovr.delivered), 1)
                self.assertTrue(h_ovr.delivered[0][0].key.startswith('flight:post_jump_avoidance_abort:'))
                self.assertEqual(h_ovr.delivered[0][1].key, 'ship:fsd_system_overview')

                h_dis = self._make_defer_host()
                h_dis._maybe_defer_post_jump_overview([ov_msg])
                h_dis._post_jump_abort_queue.put(('disabled', {}))
                h_dis._poll_post_jump_complete()
                self.assertEqual(len(h_dis.delivered), 1)
                self.assertEqual([m.key for m in h_dis.delivered[0]], ['ship:fsd_system_overview'])

                for drop_reason in ('interdicted', 'docked', 'supercruise_exit', 'not_supercruise'):
                    h_drop = self._make_defer_host()
                    h_drop._maybe_defer_post_jump_overview([ov_msg])
                    h_drop._post_jump_abort_queue.put((drop_reason, {}))
                    h_drop._poll_post_jump_complete()
                    self.assertIsNone(h_drop._deferred_post_jump_overview, msg=drop_reason)
                    if h_drop.delivered:
                        all_keys = [m.key for b in h_drop.delivered for m in b]
                        self.assertNotIn('ship:fsd_system_overview', all_keys, msg=drop_reason)

                # 4. Context-ineligible start (not active, no pending arrival, never seen active) flushes now.
                h_inel = self._make_defer_host()
                h_inel._pending_fsd_jump_arrival = None
                h_inel._maybe_defer_post_jump_overview([ov_msg])
                h_inel._poll_post_jump_complete()
                self.assertEqual(len(h_inel.delivered), 1)
                self.assertEqual([m.key for m in h_inel.delivered[0]], ['ship:fsd_system_overview'])

                # 5. Idle grace after seen_active=True -> active=False holds briefly before flushing.
                h_grace = self._make_defer_host()
                h_grace._maybe_defer_post_jump_overview([ov_msg])
                h_grace.post_jump_avoidance.active = True
                h_grace._poll_post_jump_complete()
                h_grace.post_jump_avoidance.active = False
                h_grace._poll_post_jump_complete()
                self.assertEqual(h_grace.delivered, [])
                self.assertIsNotNone(h_grace._deferred_post_jump_overview['idle_since_mono'])
                h_grace._deferred_post_jump_overview['idle_since_mono'] = (
                    time.monotonic() - (AssistsMixin._POST_JUMP_OVERVIEW_IDLE_GRACE_S + 0.05)
                )
                h_grace._poll_post_jump_complete()
                self.assertEqual(len(h_grace.delivered), 1)
                self.assertEqual([m.key for m in h_grace.delivered[0]], ['ship:fsd_system_overview'])

                # 6. Fallback timer flushes when pending arrival never activates avoidance.
                h_fb = self._make_defer_host()
                h_fb._maybe_defer_post_jump_overview([ov_msg])
                h_fb._poll_post_jump_complete()
                self.assertEqual(h_fb.delivered, [])
                h_fb._deferred_post_jump_overview['armed_mono'] = (
                    time.monotonic() - (AssistsMixin._POST_JUMP_OVERVIEW_FALLBACK_S + 0.1)
                )
                h_fb._poll_post_jump_complete()
                self.assertEqual(len(h_fb.delivered), 1)
                self.assertEqual([m.key for m in h_fb.delivered[0]], ['ship:fsd_system_overview'])

                # 7. Switching verbosity to quiet while deferred suppresses release.
                h_q = self._make_defer_host()
                h_q._maybe_defer_post_jump_overview([ov_msg])
                h_q.controller.verbosity = 'quiet'
                h_q._post_jump_complete_queue.put('seamless_ready')
                h_q._poll_post_jump_complete()
                self.assertEqual(len(h_q.delivered), 1)
                self.assertNotIn('ship:fsd_system_overview', [m.key for m in h_q.delivered[0]])

    def test_post_jump_overview_survives_native_sc_ready_flags_zero_gap_ko_en(self) -> None:
        """Issue #290: retain overview and completion when native_sc_ready leads Flags=0."""
        for lang in ('ko', 'en'):
            with self.subTest(lang=lang), use_language(lang):
                ov_msg = SimpleNamespace(key='ship:fsd_system_overview', priority=FOCUS + 1, text='Class K scoopable')

                # Path A: fast completion arrives while Status.json is still Flags=0 and pending arrival was popped.
                h_a = self._make_defer_host()
                h_a._maybe_defer_post_jump_overview([ov_msg])
                h_a._in_game = False
                h_a._pending_fsd_jump_arrival = None
                h_a.post_jump_avoidance.active = False
                h_a._native_sc_ready_for_pja = True
                h_a._post_jump_complete_queue.put('seamless_ready')
                h_a._poll_post_jump_complete()
                self.assertEqual(len(h_a.delivered), 1)
                keys_a = [m.key for m in h_a.delivered[0]]
                self.assertEqual(keys_a[0], 'ship:fsd_system_overview')
                self.assertTrue(any(k.startswith('flight:post_jump_avoidance_complete:') for k in keys_a))

                # Path B: on_hyperspace_arrival() returned False (ineligible/dedup) while Flags=0.
                h_b = self._make_defer_host()
                h_b._maybe_defer_post_jump_overview([ov_msg])
                h_b._in_game = False
                h_b._pending_fsd_jump_arrival = None
                h_b.post_jump_avoidance.active = False
                h_b._native_sc_ready_for_pja = True
                h_b._poll_post_jump_complete()
                self.assertEqual(len(h_b.delivered), 1)
                self.assertEqual([m.key for m in h_b.delivered[0]], ['ship:fsd_system_overview'])

                # Hard exit guards still discard overview even if _native_sc_ready_for_pja is stale True.
                for mode in ('ship_destroyed', 'frontend_blocked', 'stream_ended', 'reset_state'):
                    h_exit = self._make_defer_host()
                    h_exit._maybe_defer_post_jump_overview([ov_msg])
                    h_exit._in_game = False
                    h_exit._pending_fsd_jump_arrival = None
                    h_exit.post_jump_avoidance.active = False
                    h_exit._native_sc_ready_for_pja = True
                    if mode == 'ship_destroyed':
                        h_exit._ship_destroyed = True
                        h_exit._poll_post_jump_complete()
                    elif mode == 'frontend_blocked':
                        h_exit._frontend_blocked = True
                        h_exit._poll_post_jump_complete()
                    elif mode == 'stream_ended':
                        h_exit.engine._official_stream_ended = True
                        h_exit._poll_post_jump_complete()
                    else:
                        h_exit._reset_session_runtime_state(awaiting_cockpit_location=True, ship_destroyed=False)
                        self.assertFalse(h_exit._native_sc_ready_for_pja)
                    self.assertIsNone(h_exit._deferred_post_jump_overview, msg=mode)

    def test_sync_dashboard_context_then_poll_preserves_post_jump_cue_on_flags_zero_ko_en(self) -> None:
        """Issue #290 Path A: real _sync_dashboard_context() -> _poll_post_jump_complete() tick order."""
        import tempfile
        from unittest.mock import Mock, patch
        from elite_access.runtime.worker import ProductWorker
        from elite_access.ui import UIProvider

        for lang in ('ko', 'en'):
            with self.subTest(lang=lang), use_language(lang), tempfile.TemporaryDirectory() as td:
                w = ProductWorker({
                    'mode': 'product', 'session_id': f'sess-290-tick-{lang}', 'project': td,
                    'auto_launch': False,
                })
                try:
                    w.state['game'] = {'pid': 101}
                    w.engine = SimpleNamespace(
                        session_active=True,
                        _official_stream_ended=False,
                        _flags=0,
                        _status={'Flags': 0},
                        read_state=lambda _id: SimpleNamespace(status='missing', value=None),
                        make_message=lambda text, prio, key, scope='status': SimpleNamespace(
                            text=text, priority=prio, key=key, scope=scope, made_at=time.monotonic(),
                        ),
                    )
                    w.controller = SimpleNamespace(verbosity='normal')
                    w.dashboard_gate = SimpleNamespace(is_open=False, configure=lambda **_kw: None)
                    w.provider = Mock(spec=UIProvider)
                    w.provider.in_text_input.return_value = False
                    w.provider._compass_streaming = False
                    w.provider.latest_compass_snapshot.return_value = None
                    w.provider.latest_native_status_dict.return_value = ({'Flags': (1 << 4) | (1 << 24)}, 2_000)
                    w.post_jump_avoidance = SimpleNamespace(
                        active=False,
                        update_context=lambda **_kw: None,
                        status=lambda: {'active': False},
                    )
                    w._in_game = False
                    w._is_in_game_cockpit = lambda: False
                    w._provider_frontend_blocked = lambda: False
                    w._activate_seamless_beacon = lambda: True
                    w._fresh_heat_pct = lambda: None
                    w._pending_fsd_jump_arrival = None
                    w._hyperspace_jump_in_progress = False
                    w._pja_native_trigger_ts_ns = 1_000
                    ov_msg = SimpleNamespace(key='ship:fsd_system_overview', priority=FOCUS + 1, text='Class K scoopable')
                    w._maybe_defer_post_jump_overview([ov_msg])
                    w._post_jump_complete_queue.put('seamless_ready')
                    delivered: list = []
                    w.deliver = lambda msgs: delivered.append(list(msgs))
                    w.record = lambda *_a, **_kw: None

                    with patch('elite_access.runtime.dashboard_sync.foreground_pid', return_value=101):
                        w._sync_dashboard_context()
                        self.assertTrue(w._native_sc_ready_for_pja)
                        self.assertEqual(w._pja_native_trigger_ts_ns, 1_000)
                        w._poll_post_jump_complete()

                    self.assertEqual(len(delivered), 1)
                    keys = [m.key for m in delivered[0]]
                    self.assertEqual(keys[0], 'ship:fsd_system_overview')
                    self.assertTrue(any(k.startswith('flight:post_jump_avoidance_complete:') for k in keys))
                    self.assertIsNone(w._deferred_post_jump_overview)

                    # Next tick after drain clears trigger timestamp and native_sc_ready latch.
                    with patch('elite_access.runtime.dashboard_sync.foreground_pid', return_value=101):
                        w._sync_dashboard_context()
                    self.assertFalse(w._native_sc_ready_for_pja)
                    self.assertEqual(w._pja_native_trigger_ts_ns, 0)
                finally:
                    w.stop.set()


if __name__ == '__main__':
    unittest.main()
