"""The canister being scooped must never raise an obstacle warning or a detour."""
from __future__ import annotations

import math
import queue
from threading import Event, RLock, Thread, get_ident
import time
from types import SimpleNamespace
import unittest

from elite_access.accessibility import AccessibilityEngine
from elite_access.enhanced_beacon import EnhancedBeaconRouter
from elite_access.obstacle_avoidance import FlightTrajectoryRecorder, ObstacleAvoidanceAdvisor
from elite_access.runtime import ProductWorker
from elite_access.runtime.radar_compass import RadarCompassMixin
from elite_access.scoop_target_filter import (
    ScoopTargetFilter,
    filter_collector_limpet_alarms,
    filter_collector_limpet_collision,
    is_collector_limpet_proximity,
    is_scoop_target,
)
from elite_access.ship_computer_monitor import ShipComputerMonitor
from native.hubs.ship_state.bridges.collision import CollisionSpatialSnapshot
from native.hubs.scaleform.models import CompassSnapshot, ShipComputerSnapshot


def _canister(
    distance: str | None = '48m', vector=(0.0, 0.995, -0.1), source='cargo_scoop', active=True, behind=False,
) -> CompassSnapshot:
    return CompassSnapshot(
        active=active, in_front=not behind, scoop_out_of_cone=behind, prev_dir=1, vector=vector, validated=True, source=source,
        target_name='Encrypted Data Storage', target_distance=distance,
    )


def _collision(impact=0, proximity=0, distance=None, ruf=None) -> CollisionSpatialSnapshot:
    return CollisionSpatialSnapshot(
        ship_position=(0.0, 0.0, 0.0), ship_right=(1.0, 0.0, 0.0), ship_up=(0.0, 1.0, 0.0), ship_forward=(0.0, 0.0, 1.0),
        impact_state=impact, proximity_state=proximity, impact_distance_m=distance, impact_local_ruf=ruf,
        escape_local_ruf=(0.0, 1.0, 0.0) if impact else None, escape_direction_code='up' if impact else None,
    )


PROX = _collision(proximity=1)
AHEAD_155 = _collision(impact=1, distance=155.4, ruf=(1.0, -8.0, 155.0))


def without_scoop_target(col, cmp_snap):
    return ScoopTargetFilter().apply(col, cmp_snap, 1.0)


class ScoopTargetMatchTests(unittest.TestCase):
    def test_readings_that_fit_the_canister(self):
        for name, col, cmp_snap in (
            ('proximity close in', PROX, _canister('48m')),
            ('earliest proximity reported in issue 28', PROX, _canister('93m')),
            ('impact 10 m short and 17 degrees off', _collision(1, 1, 27.0, (8.0, 0.0, 26.0)), _canister('37m', (0.0, 1.0, 0.0))),
            ('impact at the same range and direction', AHEAD_155, _canister('161m')),
            ('direction ignored when very close', _collision(2, 2, 6.0, (6.0, 0.0, 0.5)), _canister('12m')),
        ):
            with self.subTest(name=name):
                self.assertTrue(is_scoop_target(col, cmp_snap))
                cleared = without_scoop_target(col, cmp_snap)
                self.assertEqual((cleared.impact_state, cleared.proximity_state, cleared.impact_distance_m), (0, 0, None))
                self.assertEqual(cleared.ship_position, col.ship_position)

    def test_other_objects_still_count(self):
        for name, col, cmp_snap in (
            ('something in between', _collision(2, 1, 20.0, (0.0, 0.0, 20.0)), _canister('161m')),
            ('same range, other direction', _collision(1, 0, 155.0, (150.0, 0.0, 40.0)), _canister('161m')),
            ('proximity while the canister is far', PROX, _canister('193m')),
            ('rock ahead, missed canister behind', _collision(2, 0, 45.0, (0.0, 0.0, 45.0)),
             _canister('25m', (0.0, -1.0, 0.0), behind=True)),
            ('rock close ahead, missed canister behind', _collision(2, 0, 25.0, (0.0, 0.0, 25.0)),
             _canister('25m', (0.0, -1.0, 0.0), behind=True)),
            ('rock well beyond a close canister', _collision(2, 0, 45.0, (30.0, 0.0, 33.0)), _canister('25m')),
            ('impact without a direction, close in', _collision(2, 0, 20.0, None), _canister('25m')),
            ('impact without a distance', _collision(1, 0), _canister('48m')),
            ('impact without a direction', _collision(1, 0, 155.0, None), _canister('161m')),
            ('ordinary destination', PROX, _canister('48m', source='compass')),
            ('nothing to scoop', PROX, _canister('48m', active=False)),
            ('distance unknown', PROX, _canister(None)),
            ('no guidance', PROX, None),
        ):
            with self.subTest(name=name):
                self.assertIs(without_scoop_target(col, cmp_snap), col)
        self.assertIsNone(without_scoop_target(None, _canister()))


class PanelDirectionTests(unittest.TestCase):
    def test_panel_angles_are_halved_before_comparing(self):
        # 20 degrees on the panel's doubled scale is about 10 real degrees to the right.
        canister = CompassSnapshot(
            active=True, in_front=True, prev_dir=1, vector=(0.342, 0.94, 0.0), azimuth_deg=20.0, off_axis_deg=20.0,
            validated=True, source='cargo_scoop', scoop_path_error=9.0, target_distance='100m',
        )
        for degrees, fits in ((-12.0, True), (10.0, True), (40.0, False)):
            a = math.radians(degrees)
            col = _collision(1, 0, 100.0, (100.0 * math.sin(a), 0.0, 100.0 * math.cos(a)))
            with self.subTest(degrees=degrees):
                self.assertEqual(is_scoop_target(col, canister), fits)


class JustCollectedTests(unittest.TestCase):
    GONE = _canister(None, active=False)

    def test_leftover_proximity_is_ignored_for_a_moment(self):
        scoop = ScoopTargetFilter()
        self.assertEqual(scoop.apply(PROX, _canister('6m'), 10.0).proximity_state, 0)
        self.assertEqual(scoop.apply(PROX, self.GONE, 11.0).proximity_state, 0)
        self.assertEqual(scoop.apply(PROX, None, 12.0).proximity_state, 0)
        self.assertIs(scoop.apply(PROX, self.GONE, 13.5), PROX)

    def test_a_located_object_counts_even_then(self):
        scoop = ScoopTargetFilter()
        scoop.apply(PROX, _canister('6m'), 10.0)
        rock = _collision(2, 1, 40.0, (0.0, 0.0, 40.0))
        self.assertIs(scoop.apply(rock, self.GONE, 10.5), rock)
        impact = _collision(1, 0)
        self.assertIs(scoop.apply(impact, self.GONE, 10.6), impact)

    def test_a_clear_reading_is_passed_on_and_still_marks_a_close_canister(self):
        scoop, clear = ScoopTargetFilter(), _collision()
        self.assertIs(scoop.apply(clear, _canister('6m'), 10.0), clear)
        self.assertEqual(scoop.apply(PROX, self.GONE, 11.0).proximity_state, 0)

    def test_no_grace_without_a_close_canister(self):
        scoop = ScoopTargetFilter()
        scoop.apply(AHEAD_155, _canister('161m'), 10.0)
        self.assertIs(scoop.apply(PROX, self.GONE, 10.5), PROX)


class ScoopApproachTests(unittest.TestCase):
    def test_beacon_keeps_pointing_at_the_canister(self):
        for col, cmp_snap in ((PROX, _canister('48m')), (AHEAD_155, _canister('161m'))):
            with self.subTest(distance=cmp_snap.target_distance):
                before = EnhancedBeaconRouter().evaluate(cmp_snap, collision_snap=col, speed_text='20', now_mono=1.0)
                self.assertTrue(before.detour_active)
                after = EnhancedBeaconRouter().evaluate(
                    cmp_snap, collision_snap=without_scoop_target(col, cmp_snap), speed_text='20', now_mono=1.0)
                self.assertFalse(after.detour_active)
                self.assertIs(after.guided_snapshot, cmp_snap)

    def test_live_beacon_update_uses_the_filter(self):
        stored = _canister('48m')
        for name, cmp_snap, age, detour in (
            ('canister', _canister('48m'), 0.0, False),
            ('ordinary destination', _canister('48m', source='compass'), 0.0, True),
            ('stored canister, fresh', None, 0.1, False),
            ('stored canister, scooping given up', None, 5.0, True),
        ):
            with self.subTest(name=name):
                worker = object.__new__(ProductWorker)
                worker.stop, worker.state = Event(), {}
                worker.engine = SimpleNamespace(read_state=lambda _sid: None)
                worker.provider = worker.controller = worker.dashboard_gate = worker.input_observer = None
                worker.post_jump_avoidance = worker.star_avoidance = worker.ship_computer_monitor = None
                worker.collider_soundscape = worker.spatial_beacon = worker.compass_align = None
                worker.enhanced_router = EnhancedBeaconRouter()
                worker.turn_countdown = None
                worker._enhanced_lock = RLock()
                worker._enhanced_speech_queue = queue.SimpleQueue()
                worker._owner_thread_id = get_ident()
                worker._proximity_audio_enabled = False
                worker._latest_radar_snap = worker._latest_hud_speed_text = worker._latest_enhanced_solution = None
                worker._latest_raw_compass_snap = stored
                worker._latest_scoop_reference = (stored, time.monotonic() - age)
                worker._latest_collision_snap, worker._latest_collision_snap_mono = PROX, time.monotonic()
                worker._last_sc_impact_mono = worker._last_fsd_jump_arrival_mono = -1e9
                worker._escape_align_active = worker._star_blocks_forward_path = False
                worker._cached_enhanced_ctx = {
                    'docked': False, 'supercruise': False, 'glide': False, 'overheating': False, 'scooping': False,
                    'gui_focus': 0, 'dash_open': False, 'is_fg': True, 'body_name': None, 'dest_name': None,
                    'near_planet': False, 'approach_bid': None, 'dest_bid': None, 'verbosity': 'normal',
                    'post_jump_active': False,
                }
                sol = worker._evaluate_enhanced_beacon(compass_snap=cmp_snap, enqueue_speech=False, from_callback=True)
                self.assertEqual(sol.detour_active, detour)

    def _spoken(self, col, cmp_snap, *, scoop=True, age=0.0):
        worker = object.__new__(ProductWorker)
        worker.stop = Event()
        worker.engine = AccessibilityEngine()
        worker.controller = worker.dashboard_gate = worker.proximity_beacon = worker.input_observer = None
        worker._proximity_audio_enabled = worker._proximity_error_announced = False
        worker.ship_computer_monitor = ShipComputerMonitor()
        worker.obstacle_advisor = ObstacleAvoidanceAdvisor()
        worker.trajectory_recorder = FlightTrajectoryRecorder()
        worker._collision_samples = queue.SimpleQueue()
        worker._latest_raw_compass_snap = cmp_snap
        worker._latest_scoop_reference = (cmp_snap, time.monotonic() - age)
        worker.state, spoken, records = {}, [], []
        worker.deliver = lambda msgs: spoken.extend(m.key.split(':')[0] for m in msgs)
        worker.record = lambda source, kind, payload: records.append((kind, payload))
        worker._is_game_foreground = lambda: True
        worker._read_valid_state = {'controls.cargo_scoop': scoop}.get
        worker._collision_samples.put(col)
        worker._poll_collision_monitor()
        self.worker = worker
        trajectory = [payload for kind, payload in records if kind == 'flight_trajectory']
        return spoken, trajectory

    def test_obstacle_alert_is_silent_only_for_the_canister(self):
        spoken, trajectory = self._spoken(AHEAD_155, _canister('161m'))
        self.assertEqual(spoken, [])
        self.assertEqual(trajectory[0]['impact_state'], 1, 'the log must keep the raw reading')
        self.assertEqual(self._spoken(AHEAD_155, _canister('161m'), scoop=False)[0], ['collision'])
        self.assertEqual(self._spoken(_collision(2, 1, 20.0, (0.0, 0.0, 20.0)), _canister('161m'))[0], ['collision'])

    def test_a_frozen_canister_reading_does_not_hide_an_obstacle(self):
        # Beacon switched off with the scoop still open: no new readings arrive.
        self.assertEqual(self._spoken(AHEAD_155, _canister('161m'), age=5.0)[0], ['collision'])

    def test_closing_the_scoop_forgets_the_canister(self):
        for scoop, forgotten in ((False, True), (None, False)):  # None: the state cannot be read for a moment
            with self.subTest(scoop=scoop):
                self._spoken(PROX, _canister('48m'), scoop=scoop)
                self.assertEqual(self.worker._latest_scoop_reference is None, forgotten)

    def test_closing_the_scoop_during_a_beacon_update_is_safe(self):
        # The main thread clears the filter while the beacon thread is about to use it.
        worker = object.__new__(ProductWorker)
        worker.engine, worker._collision_samples = AccessibilityEngine(), queue.SimpleQueue()
        worker._enhanced_lock, worker._latest_scoop_reference = RLock(), (_canister('48m'), 5.0)
        worker._scoop_filter_beacon = worker._scoop_filter_alerts = ScoopTargetFilter()
        worker._read_valid_state = {'controls.cargo_scoop': False}.get
        main = Thread(target=worker._poll_collision_monitor, daemon=True)
        with worker._enhanced_lock:
            main.start()
            main.join(0.2)
            self.assertIsNotNone(worker._scoop_filter_beacon, 'cleared without waiting for the beacon thread')
        main.join(5.0)
        self.assertIsNone(worker._scoop_filter_beacon)  # and it works with no collision reading waiting
        self.assertIsNone(worker._latest_scoop_reference)

    def test_nothing_is_locked_or_created_away_from_canisters(self):
        worker = object.__new__(ProductWorker)
        worker.engine, worker._collision_samples = AccessibilityEngine(), queue.SimpleQueue()
        worker._enhanced_lock = None
        worker._scoop_filter_beacon = worker._scoop_filter_alerts = None
        station = (_canister('48m', source='compass'), time.monotonic())
        worker._latest_scoop_reference = station
        worker._read_valid_state = {'controls.cargo_scoop': False}.get
        worker._poll_collision_monitor()
        self.assertIs(worker._latest_scoop_reference, station)

    def test_new_compass_readings_are_timed(self):
        worker = object.__new__(ProductWorker)
        canister = _canister('48m')
        try:
            RadarCompassMixin._push_effective_compass_to_assists(worker, canister)
        except AttributeError:
            pass  # the rest needs a full worker
        self.assertIs(worker._latest_scoop_reference[0], canister)
        self.assertAlmostEqual(worker._latest_scoop_reference[1], time.monotonic(), delta=5.0)


def _ship_snap(
    *,
    active_collectors: int = 2,
    speed_mps: float | None = 0.0,
    engine_speed_mps: float | None = None,
    captured_mono: float = 0.0,
    collision=None,
):
    return SimpleNamespace(
        captured_mono=captured_mono,
        best_speed_m_s=speed_mps,
        engine=(SimpleNamespace(speed_m_s=engine_speed_mps) if engine_speed_mps is not None else None),
        mining=SimpleNamespace(active_collectors=active_collectors),
        collision=collision,
    )


def _universe_snap(*, in_ring: bool = True, nearest_surface_m: float | None = 184.0, captured_mono: float = 0.0):
    return SimpleNamespace(
        captured_mono=captured_mono,
        local_captured_mono=captured_mono,
        local=SimpleNamespace(in_planetary_ring=in_ring, nearest_surface_m=nearest_surface_m),
    )


class CollectorLimpetProximityFilterTests(unittest.TestCase):
    def test_hovering_collector_delivery_clears_proximity_collision_and_alarms(self):
        col = _collision(impact=0, proximity=2)
        ship = _ship_snap(active_collectors=2, speed_mps=0.0)
        uni = _universe_snap(in_ring=True, nearest_surface_m=184.0)

        filtered_col = filter_collector_limpet_collision(
            col, scoop_open=True, ship_snap=ship, universe_snap=uni, fallback_speed_text='0',
        )
        self.assertEqual(filtered_col.proximity_state, 0)
        self.assertEqual(filtered_col.impact_state, 0)

        sc = ShipComputerSnapshot(
            proximity_alarm_state=2,
            alarm_text='Prox',
            new_log_entries=('>Prox', '>Haematite refined', 'Asteroid Depleted'),
            log_last_index=12,
        )
        filtered_sc = filter_collector_limpet_alarms(
            sc, col, scoop_open=True, ship_snap=ship, universe_snap=uni, fallback_speed_text='0',
        )
        self.assertEqual(filtered_sc.proximity_alarm_state, 0)
        self.assertIsNone(filtered_sc.alarm_text)
        self.assertEqual(filtered_sc.new_log_entries, ('>Haematite refined', 'Asteroid Depleted'))

    def test_open_space_collector_delivery_allowed_when_verified_outside_ring(self):
        col = _collision(impact=0, proximity=1)
        ship = _ship_snap(active_collectors=1, speed_mps=8.0)
        uni = _universe_snap(in_ring=False, nearest_surface_m=None)
        filtered_col = filter_collector_limpet_collision(
            col, scoop_open=True, ship_snap=ship, universe_snap=uni,
        )
        self.assertEqual(filtered_col.proximity_state, 0)

    def test_hovering_prefers_engine_speed_over_orbital_physics_and_allows_outside_bounding_sphere(self):
        # Live belt-cluster scenario: engine.speed_m_s=0.0 while physics/best_speed_m_s reports orbital 206.86 m/s,
        # and a giant 433.9m-radius rock sits 14.7m outside its bounding sphere behind the hovering ship.
        col = _collision(impact=0, proximity=2)
        ship = _ship_snap(active_collectors=2, speed_mps=206.86, engine_speed_mps=0.0)
        uni = _universe_snap(in_ring=True, nearest_surface_m=14.7)
        filtered_col = filter_collector_limpet_collision(
            col, scoop_open=True, ship_snap=ship, universe_snap=uni, fallback_speed_text='0',
        )
        self.assertEqual(filtered_col.proximity_state, 0)

    def test_ring_cruise_formation_suppresses_with_generous_clearance_even_if_scoop_closed(self):
        # Live scenario: cruising at 26.3 m/s between rocks (nearest_surface_m=646m) with 2 collectors trailing under hull.
        col = _collision(impact=0, proximity=2)
        ship = _ship_snap(active_collectors=2, speed_mps=26.3, engine_speed_mps=26.3)
        uni = _universe_snap(in_ring=True, nearest_surface_m=646.2)
        for scoop in (True, False):
            with self.subTest(scoop=scoop):
                filtered_col = filter_collector_limpet_collision(
                    col, scoop_open=scoop, ship_snap=ship, universe_snap=uni, fallback_speed_text='26',
                )
                self.assertEqual(filtered_col.proximity_state, 0)

    def test_real_hazards_and_missing_context_are_never_suppressed(self):
        col = _collision(impact=0, proximity=2)
        sc = ShipComputerSnapshot(proximity_alarm_state=2, alarm_text='Prox')
        cases = (
            ('impact_state active', _collision(impact=1, proximity=1, distance=120.0), sc, True, _ship_snap(), _universe_snap(), '0'),
            ('impact text in alarm', col, ShipComputerSnapshot(proximity_alarm_state=2, alarm_text='PROX IMPACT'), True, _ship_snap(), _universe_snap(), '0'),
            ('impact text in flight_alarm', col, ShipComputerSnapshot(proximity_alarm_state=2, flight_alarm_text='IMPACT'), True, _ship_snap(), _universe_snap(), '0'),
            ('high-speed boost over 160 m/s in ring', col, sc, True, _ship_snap(speed_mps=180.0, engine_speed_mps=180.0), _universe_snap(), '180'),
            ('cruising close to asteroid under 60m', col, sc, True, _ship_snap(speed_mps=25.0, engine_speed_mps=25.0), _universe_snap(in_ring=True, nearest_surface_m=45.0), '25'),
            ('accelerating in HUD speed near asteroid before physics refresh', col, sc, True, _ship_snap(speed_mps=0.0, engine_speed_mps=0.0), _universe_snap(in_ring=True, nearest_surface_m=45.0), '42'),
            ('hovering too close under 10m from asteroid bounding sphere', col, sc, True, _ship_snap(speed_mps=0.0, engine_speed_mps=0.0), _universe_snap(in_ring=True, nearest_surface_m=8.5), '0'),
            ('unknown asteroid distance in ring fails closed', col, sc, True, _ship_snap(), _universe_snap(in_ring=True, nearest_surface_m=None), '0'),
            ('missing universe snapshot fails closed', col, sc, True, _ship_snap(), None, '0'),
            ('missing collision snapshot fails closed', None, sc, True, _ship_snap(), _universe_snap(), '0'),
            ('no active collectors', col, sc, True, _ship_snap(active_collectors=0), _universe_snap(), '0'),
            ('open space with cargo scoop closed', col, sc, False, _ship_snap(), _universe_snap(in_ring=False, nearest_surface_m=None), '0'),
            ('open space moving fast over 15 m/s', col, sc, True, _ship_snap(speed_mps=25.0, engine_speed_mps=25.0), _universe_snap(in_ring=False, nearest_surface_m=None), '25'),
        )
        for name, c_snap, sc_snap, scoop, ship, uni, spd_txt in cases:
            with self.subTest(name=name):
                res_sc = filter_collector_limpet_alarms(
                    sc_snap, c_snap, scoop_open=scoop, ship_snap=ship, universe_snap=uni, fallback_speed_text=spd_txt,
                )
                self.assertIs(res_sc, sc_snap)
                if c_snap is not None and c_snap.impact_state == 0 and 'impact text' not in name:
                    res_col = filter_collector_limpet_collision(
                        c_snap, scoop_open=scoop, ship_snap=ship, universe_snap=uni, fallback_speed_text=spd_txt,
                    )
                    self.assertIs(res_col, c_snap)

    def test_stale_universe_or_ship_context_fails_closed(self):
        col = _collision(impact=0, proximity=1)
        now = 100.0
        self.assertIs(
            filter_collector_limpet_collision(
                col,
                scoop_open=True,
                ship_snap=_ship_snap(captured_mono=now - 10.0),
                universe_snap=_universe_snap(captured_mono=now - 0.5),
                now_mono=now,
            ),
            col,
        )
        self.assertIs(
            filter_collector_limpet_collision(
                col,
                scoop_open=True,
                ship_snap=_ship_snap(captured_mono=now - 0.5),
                universe_snap=_universe_snap(captured_mono=now - 10.0),
                now_mono=now,
            ),
            col,
        )
        self.assertFalse(
            is_collector_limpet_proximity(
                col, scoop_open=True, active_collectors=2, speed_mps=0.0,
                in_planetary_ring=True, nearest_asteroid_surface_m=9.9,
            )
        )
        self.assertFalse(
            is_collector_limpet_proximity(
                col, scoop_open=True, active_collectors=2, speed_mps=25.0,
                in_planetary_ring=True, nearest_asteroid_surface_m=59.9,
            )
        )

    def test_poll_ship_computer_silences_collector_prox_but_speaks_refined_and_real_impact(self):
        worker = object.__new__(ProductWorker)
        worker.stop = Event()
        worker.engine = AccessibilityEngine()
        worker.controller = worker.dashboard_gate = worker.proximity_beacon = worker.provider = None
        worker._proximity_audio_enabled = worker._proximity_error_announced = False
        worker._docking_computer_active = worker._awaiting_cockpit_location = False
        worker.ship_computer_monitor = ShipComputerMonitor()
        worker.ship_computer_monitor._seeded = True
        worker._ship_computer_samples = queue.SimpleQueue()
        worker._latest_collision_snap = _collision(impact=0, proximity=2)
        worker._latest_collision_snap_mono = time.monotonic()
        worker._latest_hud_speed_text = '0'
        worker._latest_ship_state_snapshot = lambda: _ship_snap(active_collectors=2, speed_mps=0.0)
        worker._latest_universe_snapshot = lambda: _universe_snap(in_ring=True, nearest_surface_m=184.0)
        worker._is_game_foreground = lambda: True
        worker._sync_dashboard_context = lambda: None
        worker._read_valid_state = {
            'vehicle.docked': False,
            'context.vehicle': 'ship',
            'flight.supercruise': False,
            'navigation.gui_focus': 0,
            'controls.cargo_scoop': True,
        }.get
        spoken: list[str] = []
        worker.deliver = lambda msgs: spoken.extend(m.text for m in msgs)
        worker.record = lambda *_a, **_k: None

        worker._ship_computer_samples.put(ShipComputerSnapshot(
            proximity_alarm_state=2,
            alarm_text='Prox',
            new_log_entries=('>Haematite refined',),
            log_last_index=5,
        ))
        worker._poll_ship_computer_monitor()
        self.assertEqual(spoken, ['Haematite refined'])

        # Real IMPACT must still speak even while hovering with collectors active.
        worker._ship_computer_samples.put(ShipComputerSnapshot(
            proximity_alarm_state=2,
            alarm_text='IMPACT',
            flight_alarm_text='IMPACT',
            danger_visible=True,
            log_last_index=6,
        ))
        worker._poll_ship_computer_monitor()
        self.assertTrue(any('IMPACT' in s.upper() for s in spoken))

    def test_enhanced_beacon_ignores_collector_proximity_detour_and_keeps_real_rock_detour(self):
        for name, col, ship, uni, expected_detour in (
            ('collector delivery hovering', _collision(impact=0, proximity=2), _ship_snap(active_collectors=2, speed_mps=206.86, engine_speed_mps=0.0), _universe_snap(in_ring=True, nearest_surface_m=14.7), False),
            ('collector formation cruising between rocks', _collision(impact=0, proximity=2), _ship_snap(active_collectors=2, speed_mps=26.3, engine_speed_mps=26.3), _universe_snap(in_ring=True, nearest_surface_m=646.2), False),
            ('hovering too close to asteroid under 10m', _collision(impact=0, proximity=2), _ship_snap(active_collectors=2, speed_mps=0.0, engine_speed_mps=0.0), _universe_snap(in_ring=True, nearest_surface_m=8.0), True),
            ('cruising close to asteroid under 60m', _collision(impact=0, proximity=2), _ship_snap(active_collectors=2, speed_mps=25.0, engine_speed_mps=25.0), _universe_snap(in_ring=True, nearest_surface_m=40.0), True),
            ('real forward impact', _collision(impact=1, proximity=1, distance=120.0, ruf=(0.0, 0.0, 120.0)), _ship_snap(active_collectors=2, speed_mps=0.0, engine_speed_mps=0.0), _universe_snap(in_ring=True, nearest_surface_m=184.0), True),
        ):
            with self.subTest(name=name):
                worker = object.__new__(ProductWorker)
                worker.stop, worker.state = Event(), {}
                worker.engine = SimpleNamespace(read_state=lambda _sid: None)
                worker.provider = worker.controller = worker.dashboard_gate = worker.input_observer = None
                worker.post_jump_avoidance = worker.star_avoidance = worker.ship_computer_monitor = None
                worker.collider_soundscape = worker.spatial_beacon = worker.compass_align = None
                worker.enhanced_router = EnhancedBeaconRouter()
                worker.turn_countdown = None
                worker._enhanced_lock = RLock()
                worker._enhanced_speech_queue = queue.SimpleQueue()
                worker._owner_thread_id = get_ident()
                worker._proximity_audio_enabled = False
                worker._latest_radar_snap = worker._latest_enhanced_solution = None
                worker._latest_hud_speed_text = '0'
                worker._latest_raw_compass_snap = _canister('400m', source='compass')
                worker._latest_scoop_reference = None
                worker._latest_collision_snap, worker._latest_collision_snap_mono = col, time.monotonic()
                worker._last_sc_impact_mono = worker._last_fsd_jump_arrival_mono = -1e9
                worker._escape_align_active = worker._star_blocks_forward_path = False
                worker._latest_ship_state_snapshot = lambda s=ship: s
                worker._latest_universe_snapshot = lambda u=uni: u
                worker._cached_enhanced_ctx = {
                    'in_game': True, 'fsd_jump': False, 'docked': False, 'supercruise': False, 'glide': False,
                    'overheating': False, 'scooping': False, 'cargo_scoop': True, 'interdicted': False,
                    'docking_computer': False, 'supercruise_assist': False, 'gui_focus': 0, 'dash_open': False,
                    'is_fg': True, 'body_name': None, 'dest_name': None, 'near_planet': False,
                    'approach_bid': None, 'dest_bid': None, 'verbosity': 'normal', 'post_jump_active': False,
                }
                sol = worker._evaluate_enhanced_beacon(
                    compass_snap=_canister('400m', source='compass'),
                    enqueue_speech=False,
                    from_callback=True,
                )
                self.assertEqual(sol.detour_active, expected_detour)


if __name__ == '__main__':
    unittest.main()
