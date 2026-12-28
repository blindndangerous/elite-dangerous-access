"""Offline KO/EN unit tests for Phase 2B subsystem cycling cues and live tactical wiring."""
from __future__ import annotations

from pathlib import Path
import sys
import time
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'src'))

from elite_access.combat_tactical_monitor import (
    CombatTacticalMonitor,
    SUBTARGET_BOX_WAIT_S,
    classify_priority_subsystem,
)
from elite_access.i18n import use_language
from elite_access.runtime.monitors_tactical import TacticalMonitorsMixin
from elite_access.ui import UIProvider


def _make_subsystem_bindings(*, include_prev: bool = True) -> dict:
    ship = {
        'SecondaryFire': [{'key': 'Key_B', 'modifiers': []}],
        'CycleNextSubsystem': [{'key': 'Key_Y', 'modifiers': []}],
    }
    if include_prev:
        ship['CyclePreviousSubsystem'] = [{'key': 'Key_Y', 'modifiers': ['Key_LeftShift']}]
    return {
        'confirmed': True,
        'actions': ship,
        'actions_by_context': {'ship': ship, 'general': ship},
    }


class PrioritySubsystemClassificationTests(unittest.TestCase):
    def test_classify_priority_subsystems_bilingual_and_negative_cases(self) -> None:
        self.assertEqual(classify_priority_subsystem('Power Plant'), 'power_plant')
        self.assertEqual(classify_priority_subsystem('발전기'), 'power_plant')
        self.assertEqual(classify_priority_subsystem('Frame Shift Drive'), 'fsd')
        self.assertEqual(classify_priority_subsystem('FSD'), 'fsd')
        self.assertEqual(classify_priority_subsystem('프레임 시프트 드라이브'), 'fsd')
        self.assertEqual(classify_priority_subsystem('Drives'), 'drives')
        self.assertEqual(classify_priority_subsystem('Thrusters'), 'drives')
        self.assertEqual(classify_priority_subsystem('추진기'), 'drives')

        self.assertIsNone(classify_priority_subsystem('Power Distributor'))
        self.assertIsNone(classify_priority_subsystem('FSD Interdictor'))
        self.assertIsNone(classify_priority_subsystem('프레임 시프트 드라이브 인터딕터'))
        self.assertIsNone(classify_priority_subsystem('Guardian FSD Booster'))
        self.assertIsNone(classify_priority_subsystem('Cargo Hatch'))
        self.assertIsNone(classify_priority_subsystem('$MODULE_PLACEHOLDER;'))
        self.assertIsNone(classify_priority_subsystem('   '))
        self.assertIsNone(classify_priority_subsystem(None))


class CombatPhase2BSubsystemMonitorTests(unittest.TestCase):
    def test_backward_compatible_update_without_subsystem_args(self) -> None:
        mon = CombatTacticalMonitor()
        res = mon.update(
            now=1.0,
            combat_active=True,
            target_locked=True,
            target_name='Pirate Eagle',
            target_shield_pct=100,
            target_hull_pct=100,
        )
        self.assertIn('lock_acquired', res.sfx_events)
        self.assertFalse(any(k.startswith('combat:subsystem_') for _, _, k in res.alerts))

    def test_hud_only_subsystem_cycling_priority_milestones_and_disabled_ko_en(self) -> None:
        binds = _make_subsystem_bindings()
        for lang, expected in (
            (
                'ko',
                {
                    'cargo': '서브시스템 Cargo Hatch 100%',
                    'pp': '서브시스템 Power Plant 82%, 우선 표적',
                    'pp50': 'Power Plant 50%',
                    'pp_dis': 'Power Plant 무력화, Y/왼쪽 Shift+Y로 전환',
                    'fsd': '서브시스템 Frame Shift Drive 90%, 우선 표적',
                },
            ),
            (
                'en',
                {
                    'cargo': 'Subsystem Cargo Hatch 100%',
                    'pp': 'Subsystem Power Plant 82%, priority target',
                    'pp50': 'Power Plant 50%',
                    'pp_dis': 'Power Plant disabled, cycle with Y/Left Shift+Y',
                    'fsd': 'Subsystem Frame Shift Drive 90%, priority target',
                },
            ),
        ):
            with self.subTest(lang=lang), use_language(lang):
                mon = CombatTacticalMonitor()
                mon.update(
                    now=1.0,
                    combat_active=True,
                    target_locked=True,
                    target_name='Pirate Cobra',
                    journal_target_active=False,
                    target_shield_pct=0,
                    target_hull_pct=80,
                    bindings=binds,
                )

                # Non-priority subsystem selection
                r_cargo = mon.update(
                    now=2.0,
                    combat_active=True,
                    target_locked=True,
                    target_name='Pirate Cobra',
                    journal_target_active=False,
                    target_shield_pct=0,
                    target_hull_pct=80,
                    subtarget_box_visible=True,
                    target_subsystem_name='Cargo Hatch',
                    target_subsystem_health='100%',
                    bindings=binds,
                )
                cargo_alerts = [txt for txt, _, k in r_cargo.alerts if k == 'combat:subsystem_selected']
                self.assertEqual(cargo_alerts, [expected['cargo']])

                # Cycle to Power Plant (priority subsystem)
                r_pp = mon.update(
                    now=2.2,
                    combat_active=True,
                    target_locked=True,
                    target_name='Pirate Cobra',
                    journal_target_active=False,
                    target_shield_pct=0,
                    target_hull_pct=75,
                    subtarget_box_visible=True,
                    target_subsystem_name='Power Plant',
                    target_subsystem_health='82%',
                    bindings=binds,
                )
                pp_alerts = [txt for txt, _, k in r_pp.alerts if k == 'combat:subsystem_selected']
                self.assertEqual(pp_alerts, [expected['pp']])

                # Drop Power Plant through 50% milestone, then disable at 0%
                r_pp50 = mon.update(
                    now=3.0,
                    combat_active=True,
                    target_locked=True,
                    target_name='Pirate Cobra',
                    journal_target_active=False,
                    target_shield_pct=0,
                    target_hull_pct=60,
                    subtarget_box_visible=True,
                    target_subsystem_name='Power Plant',
                    target_subsystem_health=48.0,
                    bindings=binds,
                )
                self.assertIn(expected['pp50'], [txt for txt, _, k in r_pp50.alerts if k == 'combat:subsystem_health_50'])

                r_pp_dis = mon.update(
                    now=4.0,
                    combat_active=True,
                    target_locked=True,
                    target_name='Pirate Cobra',
                    journal_target_active=False,
                    target_shield_pct=0,
                    target_hull_pct=45,
                    subtarget_box_visible=True,
                    target_subsystem_name='Power Plant',
                    target_subsystem_health='0%',
                    bindings=binds,
                )
                dis_alerts = [txt for txt, _, k in r_pp_dis.alerts if k == 'combat:subsystem_disabled']
                self.assertEqual(dis_alerts, [expected['pp_dis']])

                # Cycle to FSD
                r_fsd = mon.update(
                    now=4.2,
                    combat_active=True,
                    target_locked=True,
                    target_name='Pirate Cobra',
                    journal_target_active=False,
                    target_shield_pct=0,
                    target_hull_pct=45,
                    subtarget_box_visible=True,
                    target_subsystem_name='Frame Shift Drive',
                    target_subsystem_health=90,
                    bindings=binds,
                )
                self.assertEqual(
                    [txt for txt, _, k in r_fsd.alerts if k == 'combat:subsystem_selected'],
                    [expected['fsd']],
                )

    def test_unbound_or_unconfirmed_bindings_never_hardcode_keys(self) -> None:
        with use_language('en'):
            mon = CombatTacticalMonitor()
            mon.update(
                now=1.0, combat_active=True, target_locked=True, target_name='Pirate Asp',
                journal_target_active=True, target_shield_pct=100, target_hull_pct=100,
                bindings={'confirmed': False, 'actions': {'CycleNextSubsystem': [{'key': 'Key_Y'}]}},
            )
            r_sh0 = mon.update(
                now=2.0, combat_active=True, target_locked=True, target_name='Pirate Asp',
                journal_target_active=True, target_shield_pct=0, target_hull_pct=90,
                bindings={'confirmed': False, 'actions': {'CycleNextSubsystem': [{'key': 'Key_Y'}]}},
            )
            prompts = [txt for txt, _, k in r_sh0.alerts if k == 'combat:subsystem_cycle_hint']
            self.assertEqual(len(prompts), 1)
            self.assertNotIn('Y', prompts[0])

    def test_live_galaxy_dedup_priority_feedback_and_shields_down_prompt(self) -> None:
        binds = _make_subsystem_bindings()
        for lang, expected_prompt, expected_pp, expected_dis in (
            ('ko', 'Y/왼쪽 Shift+Y', '우선 표적, 발전기 공략', '다음 서브시스템으로 전환 (Y/왼쪽 Shift+Y)'),
            ('en', 'Y/Left Shift+Y', 'Priority target, power plant', 'Cycle next subsystem (Y/Left Shift+Y)'),
        ):
            with self.subTest(lang=lang), use_language(lang):
                mon = CombatTacticalMonitor()
                mon.update(
                    now=1.0, combat_active=True, target_locked=True, target_name='Pirate Python',
                    journal_target_active=True, target_shield_pct=100, target_hull_pct=100,
                    bindings=binds,
                )
                # Shields break with no subsystem targeted -> cycling prompt with dynamic Y/Shift+Y
                r_sh0 = mon.update(
                    now=2.0, combat_active=True, target_locked=True, target_name='Pirate Python',
                    journal_target_active=True, target_shield_pct=0, target_hull_pct=90,
                    subtarget_box_visible=False, target_subsystem_name=None, bindings=binds,
                )
                hints = [txt for txt, _, k in r_sh0.alerts if k == 'combat:subsystem_cycle_hint']
                self.assertEqual(len(hints), 1)
                self.assertIn(expected_prompt, hints[0])

                # Cycling onto non-priority subsystem in Live Galaxy -> silent (ship_feedback handles name/hp)
                r_ch = mon.update(
                    now=2.5, combat_active=True, target_locked=True, target_name='Pirate Python',
                    journal_target_active=True, target_shield_pct=0, target_hull_pct=90,
                    subtarget_box_visible=True, target_subsystem_name='Cargo Hatch', target_subsystem_health=100,
                    bindings=binds,
                )
                self.assertFalse(any(k.startswith('combat:subsystem_') for _, _, k in r_ch.alerts))

                # Cycling onto Power Plant in Live Galaxy -> crisp non-duplicative priority cue only
                r_pp = mon.update(
                    now=3.0, combat_active=True, target_locked=True, target_name='Pirate Python',
                    journal_target_active=True, target_shield_pct=0, target_hull_pct=90,
                    subtarget_box_visible=True, target_subsystem_name='Power Plant', target_subsystem_health=100,
                    bindings=binds,
                )
                self.assertEqual(
                    [txt for txt, _, k in r_pp.alerts if k == 'combat:subsystem_priority'],
                    [expected_pp],
                )

                # Power Plant drops to 40% -> silent (ship_feedback handles 25% step drops)
                r_pp40 = mon.update(
                    now=4.0, combat_active=True, target_locked=True, target_name='Pirate Python',
                    journal_target_active=True, target_shield_pct=0, target_hull_pct=70,
                    subtarget_box_visible=True, target_subsystem_name='Power Plant', target_subsystem_health=40,
                    bindings=binds,
                )
                self.assertFalse(any(k.startswith('combat:subsystem_') for _, _, k in r_pp40.alerts))

                # Power Plant disabled -> cycle-next cue without duplicating ship_feedback disabled line
                r_pp0 = mon.update(
                    now=5.0, combat_active=True, target_locked=True, target_name='Pirate Python',
                    journal_target_active=True, target_shield_pct=0, target_hull_pct=55,
                    subtarget_box_visible=True, target_subsystem_name='Power Plant', target_subsystem_health=0,
                    bindings=binds,
                )
                self.assertEqual(
                    [txt for txt, _, k in r_pp0.alerts if k == 'combat:subsystem_disabled'],
                    [expected_dis],
                )

    def test_subtarget_box_visible_suppresses_prompt_and_debounces_fallback(self) -> None:
        binds = _make_subsystem_bindings()
        with use_language('en'):
            mon = CombatTacticalMonitor()
            mon.update(
                now=1.0, combat_active=True, target_locked=True, target_name='Pirate Krait',
                journal_target_active=False, target_shield_pct=50, target_hull_pct=100,
                bindings=binds,
            )
            # Shields drop while SubTargetBox is already visible (name pending) -> NO false "no subsystem" prompt
            r_box0 = mon.update(
                now=2.0, combat_active=True, target_locked=True, target_name='Pirate Krait',
                journal_target_active=False, target_shield_pct=0, target_hull_pct=95,
                subtarget_box_visible=True, target_subsystem_name=None, bindings=binds,
            )
            self.assertFalse(any(k == 'combat:subsystem_cycle_hint' for _, _, k in r_box0.alerts))
            self.assertFalse(any(k == 'combat:subsystem_box_active' for _, _, k in r_box0.alerts))

            # If subsystem name stays missing past SUBTARGET_BOX_WAIT_S -> concise fallback speaks once
            r_box1 = mon.update(
                now=2.0 + SUBTARGET_BOX_WAIT_S + 0.05,
                combat_active=True, target_locked=True, target_name='Pirate Krait',
                journal_target_active=False, target_shield_pct=0, target_hull_pct=95,
                subtarget_box_visible=True, target_subsystem_name=None, bindings=binds,
            )
            self.assertEqual(
                [txt for txt, _, k in r_box1.alerts if k == 'combat:subsystem_box_active'],
                ['Subsystem targeted'],
            )

            # Subsequent resolved name still announces cleanly
            r_named = mon.update(
                now=3.0, combat_active=True, target_locked=True, target_name='Pirate Krait',
                journal_target_active=False, target_shield_pct=0, target_hull_pct=90,
                subtarget_box_visible=True, target_subsystem_name='Drives', target_subsystem_health='95%',
                bindings=binds,
            )
            self.assertEqual(
                [txt for txt, _, k in r_named.alerts if k == 'combat:subsystem_selected'],
                ['Subsystem Drives 95%, priority target'],
            )

    def test_symmetry_20hz_cadence_flicker_no_reading_target_switch_and_quiet(self) -> None:
        binds = _make_subsystem_bindings()
        with use_language('ko'):
            mon = CombatTacticalMonitor()
            # 1. 20 Hz (50 ms) steady polling emits once and absorbs 100 ms None flicker
            t_now = 10.0
            r0 = mon.update(
                now=t_now, combat_active=True, target_locked=True, target_name='Ship A',
                journal_target_active=False, target_hull_pct=40, subtarget_box_visible=True,
                target_subsystem_name='Power Plant', target_subsystem_health=100, bindings=binds,
            )
            self.assertEqual(len([1 for _, _, k in r0.alerts if k == 'combat:subsystem_selected']), 1)

            for step in range(1, 5):
                t_now += 0.05
                # Two ticks at 10.05/10.10 flicker to None, then back to Power Plant at 10.15/10.20
                is_flicker = step in (1, 2)
                r_tick = mon.update(
                    now=t_now, combat_active=True, target_locked=True, target_name='Ship A',
                    journal_target_active=False, target_hull_pct=40,
                    subtarget_box_visible=(not is_flicker),
                    target_subsystem_name=(None if is_flicker else 'Power Plant'),
                    target_subsystem_health=(None if is_flicker else 99.0),
                    bindings=binds,
                )
                self.assertFalse(any(k.startswith('combat:subsystem_') for _, _, k in r_tick.alerts))

            # 2. Rapid 50 ms cycling to Drives emits immediately
            t_now += 0.05
            r_drv = mon.update(
                now=t_now, combat_active=True, target_locked=True, target_name='Ship A',
                journal_target_active=False, target_hull_pct=40, subtarget_box_visible=True,
                target_subsystem_name='Drives', target_subsystem_health=100, bindings=binds,
            )
            self.assertEqual(
                [txt for txt, _, k in r_drv.alerts if k == 'combat:subsystem_selected'],
                ['서브시스템 Drives 100%, 우선 표적'],
            )

            # 3. no_reading() (Pause menu) preserves active subsystem without false re-announce
            mon.no_reading()
            t_now += 1.0
            r_resume = mon.update(
                now=t_now, combat_active=True, target_locked=True, target_name='Ship A',
                journal_target_active=False, target_hull_pct=40, subtarget_box_visible=True,
                target_subsystem_name='Drives', target_subsystem_health=100, bindings=binds,
            )
            self.assertFalse(any(k.startswith('combat:subsystem_') for _, _, k in r_resume.alerts))

            # 4. Direct target switch (Ship A 40% -> fresh Ship B 100%) resets subsystem state
            t_now += 0.1
            r_sw = mon.update(
                now=t_now, combat_active=True, target_locked=True, target_name='Ship B',
                journal_target_active=False, target_hull_pct=100, subtarget_box_visible=True,
                target_subsystem_name='Drives', target_subsystem_health=100, bindings=binds,
            )
            self.assertEqual(
                [txt for txt, _, k in r_sw.alerts if k == 'combat:subsystem_selected'],
                ['서브시스템 Drives 100%, 우선 표적'],
            )

            # 5. Quiet verbosity suppresses routine cycling & prompt chatter
            mon.reset()
            r_q = mon.update(
                now=20.0, combat_active=True, target_locked=True, target_name='Ship C',
                journal_target_active=False, target_shield_pct=0, target_hull_pct=80,
                subtarget_box_visible=True, target_subsystem_name='Power Plant', target_subsystem_health=100,
                bindings=binds, verbosity='quiet',
            )
            self.assertFalse(any(k.startswith('combat:subsystem_') for _, _, k in r_q.alerts))

    def test_subtarget_box_flicker_and_delayed_zero_health_regressions(self) -> None:
        binds = _make_subsystem_bindings()
        with use_language('en'):
            # 1. SubTargetBox 50ms flicker while shields==0 and name pending must NOT emit cycle hint
            mon = CombatTacticalMonitor()
            mon.update(
                now=1.0, combat_active=True, target_locked=True, target_name='Pirate',
                journal_target_active=False, target_shield_pct=0, target_hull_pct=80,
                subtarget_box_visible=True, target_subsystem_name=None, bindings=binds,
            )
            r_flicker = mon.update(
                now=1.05, combat_active=True, target_locked=True, target_name='Pirate',
                journal_target_active=False, target_shield_pct=0, target_hull_pct=80,
                subtarget_box_visible=False, target_subsystem_name=None, bindings=binds,
            )
            self.assertFalse(any(k == 'combat:subsystem_cycle_hint' for _, _, k in r_flicker.alerts))

            # 2. Subsystem selected with health=None (HUD/Journal mismatch), then '0%' on next tick -> must warn disabled
            mon2 = CombatTacticalMonitor()
            mon2.update(
                now=1.0, combat_active=True, target_locked=True, target_name='Pirate',
                journal_target_active=False, target_shield_pct=0, target_hull_pct=80,
                subtarget_box_visible=True, target_subsystem_name='Drives',
                target_subsystem_health=None, bindings=binds,
            )
            r_zero = mon2.update(
                now=1.05, combat_active=True, target_locked=True, target_name='Pirate',
                journal_target_active=False, target_shield_pct=0, target_hull_pct=80,
                subtarget_box_visible=True, target_subsystem_name='Drives',
                target_subsystem_health='0%', bindings=binds,
            )
            self.assertTrue(any(k == 'combat:subsystem_disabled' for _, _, k in r_zero.alerts))


class MonitorsTacticalSubsystemWiringTests(unittest.TestCase):
    def test_poll_combat_tactical_monitor_forwards_subtarget_box_and_prevents_stale_health_mismatch(self) -> None:
        class _FakeProvider(UIProvider):
            def __init__(self, combat_snap, hud_snap):
                self._c = combat_snap
                self._h = hud_snap

            def has_active_ui_context(self) -> bool:
                return False

            def latest_combat_snapshot(self, max_age_s: float = 2.5):
                return self._c

            def latest_hud_snapshot(self, max_age_s: float = 2.5):
                return self._h

            def latest_compass_snapshot(self, max_age_s: float = 1.5):
                return None

        class _FakeEngine:
            def __init__(self, state_vals: dict):
                self.vals = state_vals

            def read_state(self, sid: str):
                return SimpleNamespace(status='current', value=self.vals.get(sid), evidence=())

            def companion_snapshot(self, _k: str):
                return None

            def loadout_modules(self):
                return []

            def make_message(self, text: str, prio: int, key: str, scope: str = 'status'):
                return SimpleNamespace(text=text, priority=prio, key=key, scope=scope)

        class _RecordingMonitor(CombatTacticalMonitor):
            def __init__(self):
                super().__init__()
                self.calls: list[dict] = []

            def update(self, **kwargs):
                self.calls.append(kwargs)
                return super().update(**kwargs)

        class _DummyRuntime(TacticalMonitorsMixin):
            def __init__(self, engine, provider):
                self.engine = engine
                self.provider = provider
                self.combat_tactical_monitor = _RecordingMonitor()
                self.dashboard_gate = None
                self.controller = None
                self.combat_audio = None
                self.bindings = _make_subsystem_bindings()
                self._cached_flight_flags = {'hardpoints': True, 'in_danger': True}
                self._latest_radar_snap = SimpleNamespace(
                    visible=True,
                    blips=(SimpleNamespace(targeted=True, affiliation='hostile_red', hardpoints=True, x=0.0, y=0.0, z=0.8, distance_norm=0.4),),
                )
                self._latest_radar_snap_mono = time.monotonic()
                self.delivered = []

            def _refresh_flight_flags_cache(self):
                return self._cached_flight_flags

            def _radar_combat_flags(self):
                return (True, True, True, True)

            def _resolve_live_compass_snapshot(self, snap, **_kw):
                return snap

            def _fresh_heat_pct(self):
                return None

            def deliver(self, msgs):
                self.delivered.extend(msgs)

            def record(self, *_a, **_kw):
                pass

        # 1. HUD moduleHealth + TargetSightsApp subtarget_box_visible live forwarding
        with use_language('ko'):
            eng = _FakeEngine({
                'navigation.gui_focus': 0,
                'target.locked': None,
                'target.subsystem': 'Power Plant',
                'target.subsystem_health': 90.0,
            })
            combat_snap = SimpleNamespace(
                hardpoints=(SimpleNamespace(name='Pulse Laser', status_code=3, tracking=False),),
                target_sights=SimpleNamespace(subtarget_box_visible=True),
                subtarget_box_visible=True,
            )
            hud_snap = SimpleNamespace(
                target_name='Pirate Clipper',
                target_distance='1.4 km',
                legal_plate_text='WANTED',
                target_shield_pct=0,
                target_hull_text='85%',
                target_module_name='Drives',
                target_module_health=None,
                shield_text='100%',
                hull_text='100%',
                heat_text='45%',
            )
            rt = _DummyRuntime(eng, _FakeProvider(combat_snap, hud_snap))
            rt._poll_combat_tactical_monitor()

            last_call = rt.combat_tactical_monitor.calls[-1]
            self.assertTrue(last_call['subtarget_box_visible'])
            self.assertEqual(last_call['target_subsystem_name'], 'Drives')
            # Must NOT pair HUD 'Drives' with stale state_catalog 'Power Plant' health (90.0)
            self.assertIsNone(last_call['target_subsystem_health'])
            self.assertTrue(any('Drives' in m.text and '우선 표적' in m.text for m in rt.delivered))

            # 2. When HUD lacks target_module_name, falls back cleanly to state_catalog target.subsystem
            rt.delivered.clear()
            rt.provider._h = SimpleNamespace(
                target_name='Pirate Clipper',
                target_distance='1.2 km',
                legal_plate_text='WANTED',
                target_shield_pct=0,
                target_hull_text='80%',
                target_module_name=None,
                target_module_health=None,
                shield_text='100%',
                hull_text='100%',
                heat_text='45%',
            )
            eng.vals['target.locked'] = True
            rt._poll_combat_tactical_monitor()
            last_call2 = rt.combat_tactical_monitor.calls[-1]
            self.assertEqual(last_call2['target_subsystem_name'], 'Power Plant')
            self.assertEqual(last_call2['target_subsystem_health'], 90.0)
            self.assertTrue(any('우선 표적' in m.text for m in rt.delivered))

            # 3. Unresolved HUD $ token must fall back cleanly to valid state_catalog subsystem
            rt.delivered.clear()
            rt.combat_tactical_monitor.reset()
            rt.provider._h = SimpleNamespace(
                target_name='Pirate Clipper',
                target_distance='1.2 km',
                legal_plate_text='WANTED',
                target_shield_pct=0,
                target_hull_text='80%',
                target_module_name='$MODULE_NAME;',
                target_module_health=None,
                shield_text='100%',
                hull_text='100%',
                heat_text='45%',
            )
            eng.vals['target.locked'] = True
            rt._poll_combat_tactical_monitor()
            last_call3 = rt.combat_tactical_monitor.calls[-1]
            self.assertEqual(last_call3['target_subsystem_name'], 'Power Plant')
            self.assertEqual(last_call3['target_subsystem_health'], 90.0)

            # 4. Supercruise / docked reset clears subsystem state symmetrically
            eng.vals['flight.supercruise'] = True
            rt._poll_combat_tactical_monitor()
            self.assertIsNone(rt.combat_tactical_monitor._active_subsystem_key)


if __name__ == '__main__':
    unittest.main()
