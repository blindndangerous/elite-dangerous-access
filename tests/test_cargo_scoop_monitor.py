"""Offline unit tests for src/elite_access/cargo_scoop_monitor.py in KO and EN."""
from __future__ import annotations

from types import SimpleNamespace
import unittest

from elite_access.cargo_scoop_monitor import CargoScoopMonitor
from elite_access.i18n import use_language


def _snap(*, speed_text: str = '20', target_name: str | None = None, target_distance: str | None = None):
    return SimpleNamespace(speed_text=speed_text, target_name=target_name, target_distance=target_distance)


def _compass(
    *,
    active: bool = True,
    scoop_warning: str = '',
    scoop_out_of_cone: bool = False,
    target_name: str | None = 'Gold',
    target_distance: str | None = '200m',
    azimuth_deg: float = 0.0,
    elevation_deg: float = 0.0,
):
    return SimpleNamespace(
        active=active,
        scoop_warning=scoop_warning,
        scoop_out_of_cone=scoop_out_of_cone,
        target_name=target_name,
        target_distance=target_distance,
        azimuth_deg=azimuth_deg,
        elevation_deg=elevation_deg,
    )


class CargoScoopMonitorTests(unittest.TestCase):
    def test_overspeed_alert_and_cooldown_bilingual(self) -> None:
        mon = CargoScoopMonitor()
        with use_language('ko'):
            a1 = mon.update(_snap(speed_text='55'), _compass(), 10.0)
            self.assertEqual([k for _, _, k in a1], ['flight:scoop_too_fast'])
            self.assertIn('40 이하', a1[0][0])
            self.assertEqual(mon.update(_snap(speed_text='55'), _compass(), 12.0), [])
            a2 = mon.update(_snap(speed_text='20'), _compass(scoop_warning='TOO FAST'), 14.5)
            self.assertEqual(a2, [('TOO FAST', 75, 'flight:scoop_too_fast')])

        mon.reset()
        with use_language('en'):
            e1 = mon.update(_snap(speed_text='55'), _compass(), 20.0)
            self.assertEqual([k for _, _, k in e1], ['flight:scoop_too_fast'])
            self.assertIn('below 40', e1[0][0])

    def test_hud_warning_repeats_while_cargo_acquired_speaks_once_past_clear(self) -> None:
        mon = CargoScoopMonitor()
        w1 = mon.update(_snap(), _compass(scoop_warning='DESTROYED CANISTER'), 1.0)
        self.assertIn(('DESTROYED CANISTER', 65, 'flight:scoop_warning'), w1)
        self.assertEqual(mon.update(_snap(), _compass(scoop_warning='DESTROYED CANISTER'), 3.0), [])
        w2 = mon.update(_snap(), _compass(scoop_warning='DESTROYED CANISTER'), 5.5)
        self.assertIn(('DESTROYED CANISTER', 65, 'flight:scoop_warning'), w2)

        mon.reset()
        acq1 = mon.update(_snap(), _compass(scoop_warning='Cargo acquired'), 10.0)
        self.assertIn(('Cargo acquired', 65, 'flight:scoop_warning'), acq1)
        # Target disappears right after collection while panel message persists.
        self.assertEqual(
            mon.update(_snap(), _compass(active=False, target_name=None, target_distance=None, scoop_warning='Cargo acquired'), 11.0),
            [],
        )
        self.assertEqual(mon.update(_snap(), _compass(scoop_warning='Cargo acquired'), 20.0), [])

    def test_out_of_cone_directional_cues_ko_and_en(self) -> None:
        mon = CargoScoopMonitor()
        with use_language('ko'):
            a1 = mon.update(_snap(), _compass(scoop_out_of_cone=True, azimuth_deg=45.0, elevation_deg=20.0), 1.0)
            self.assertIn('오른쪽 위', a1[0][0])
            self.assertEqual(mon.update(_snap(), _compass(scoop_out_of_cone=True, azimuth_deg=45.0, elevation_deg=20.0), 2.0), [])
            # Back inside cone clears announced state so next exit speaks again.
            self.assertEqual(mon.update(_snap(), _compass(scoop_out_of_cone=False), 3.0), [])
            a2 = mon.update(_snap(), _compass(scoop_out_of_cone=True, azimuth_deg=180.0, elevation_deg=0.0), 4.0)
            self.assertIn('스쿠프 시야 밖', a2[0][0])
        mon.reset()
        with use_language('en'):
            e1 = mon.update(_snap(), _compass(scoop_out_of_cone=True, azimuth_deg=-45.0, elevation_deg=-25.0), 5.0)
            self.assertIn('left down', e1[0][0])

    def test_distance_milestones_seed_cross_rearm_and_target_switch(self) -> None:
        mon = CargoScoopMonitor()
        with use_language('en'):
            # Opening scoop at 80m seeds 500/250/100 so they do not spam immediately.
            self.assertEqual(mon.update(_snap(), _compass(target_distance='80m'), 1.0), [])
            a50 = mon.update(_snap(), _compass(target_distance='48m'), 2.0)
            self.assertEqual(a50, [('50 meters', 50, 'flight:scoop_dist_50')])
            # After a miss (> 50 * 1.1 + 5.0 = 60m), the 50m milestone re-arms.
            self.assertEqual(mon.update(_snap(), _compass(target_distance='65m'), 3.0), [])
            a50_again = mon.update(_snap(), _compass(target_distance='45m'), 4.0)
            self.assertEqual(a50_again, [('50 meters', 50, 'flight:scoop_dist_50')])
            # Switching targets clears previous milestone history cleanly.
            self.assertEqual(mon.update(_snap(), _compass(target_name='Painite', target_distance='120m'), 5.0), [])
            a100 = mon.update(_snap(), _compass(target_name='Painite', target_distance='95m'), 6.0)
            self.assertEqual(a100, [('100 meters', 50, 'flight:scoop_dist_100')])

        mon.reset()
        with use_language('ko'):
            self.assertEqual(mon.update(_snap(), _compass(target_distance='120m'), 10.0), [])
            k100 = mon.update(_snap(), _compass(target_distance='99m'), 11.0)
            self.assertEqual(k100, [('100미터', 50, 'flight:scoop_dist_100')])

    def test_flight_state_monitor_drives_cargo_scoop_in_srv_normal_space_ko_en(self) -> None:
        from elite_access.flight_monitor import FlightStateMonitor

        for lang, dist_text in (('ko', '50미터'), ('en', '50 meters')):
            with self.subTest(lang=lang), use_language(lang):
                fm = FlightStateMonitor()
                c1 = SimpleNamespace(
                    active=True, source='cargo_scoop', scoop_warning='',
                    scoop_out_of_cone=False, target_name='Iron', target_distance='80m',
                    azimuth_deg=0.0, elevation_deg=0.0,
                )
                self.assertEqual(
                    fm.update(
                        _snap(speed_text='12'),
                        supercruise=False, docked=False, cargo_scoop=True,
                        compass_snap=c1, now_mono=1.0,
                    ),
                    [],
                )
                c2 = SimpleNamespace(
                    active=True, source='cargo_scoop', scoop_warning='',
                    scoop_out_of_cone=False, target_name='Iron', target_distance='48m',
                    azimuth_deg=0.0, elevation_deg=0.0,
                )
                alerts = fm.update(
                    _snap(speed_text='12'),
                    supercruise=False, docked=False, cargo_scoop=True,
                    compass_snap=c2, now_mono=2.0,
                )
                self.assertEqual(alerts, [(dist_text, 50, 'flight:scoop_dist_50')])


if __name__ == '__main__':
    unittest.main()
