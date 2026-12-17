"""Destination-lock confirmation for in-system travel (station vs body vs other system)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import unittest

from elite_access.accessibility import AccessibilityEngine, INFO
from elite_access.assistive_controls import AssistiveController
from elite_access.destination_feedback import DestinationLockFeedback
from elite_access.i18n import use_language
from elite_access.protocol import Observation

DROMI = 1213084977515
OTHER = 9468121064873
IN_SHIP = 1 << 24
SUPERCRUISE = 1 << 4
DOCKED = 1 << 0


class _Harness:
    def __init__(self, test: unittest.TestCase, lang: str) -> None:
        ctx = use_language(lang)
        ctx.__enter__()
        test.addCleanup(ctx.__exit__, None, None, None)
        self.now = datetime(2026, 12, 17, 4, 0, tzinfo=timezone.utc)
        self.seq = 0
        self.engine = AccessibilityEngine(now=lambda: self.now)
        self.feedback = DestinationLockFeedback(self.engine)

    def emit(self, source, kind, payload, *, verbosity='normal'):
        self.seq += 1
        self.now += timedelta(seconds=1)
        payload = {'event': kind, 'timestamp': self.now.isoformat(), **payload}
        obs = Observation('build', 'sess', self.seq, self.now.isoformat(), source, kind, payload)
        self.engine.consume(obs)
        return [m.text for m in self.feedback.on_observation(obs, verbosity=verbosity)]

    def status(self, dest=None, flags=IN_SHIP | SUPERCRUISE, **kw):
        payload = {'Flags': flags}
        if dest is not None:
            payload['Destination'] = dest
        return self.emit('status', 'Status', payload, **kw)

    def arrive(self, addr=DROMI, name='Dromi'):
        return self.emit('journal', 'Location', {'StarSystem': name, 'SystemAddress': addr, 'Docked': False})


def _station(name='Mawson Dock', body=5, system=DROMI):
    return {'System': system, 'Body': body, 'Name': name}


class DestinationLockEnglishTests(unittest.TestCase):
    def setUp(self):
        self.h = _Harness(self, 'en')
        self.h.arrive()

    def test_startup_lock_is_seeded_silently(self):
        self.assertEqual(self.h.status(_station()), [])
        self.assertEqual(self.h.status(_station()), [])

    def test_station_lock_in_current_system_names_station(self):
        self.h.status()
        self.assertEqual(self.h.status(_station()),
                         ['Destination locked: Mawson Dock, station in this system'])
        # Status.json repeats the same lock every write: speak once only.
        self.assertEqual(self.h.status(_station()), [])

    def test_body_lock_in_current_system_is_not_called_a_station(self):
        self.h.status()
        self.assertEqual(self.h.status({'System': DROMI, 'Body': 1, 'Name': 'Dromi 1'}),
                         ['Destination locked: Dromi 1, in this system'])

    def test_localised_name_preferred_and_tokens_ignored(self):
        self.h.status()
        dest = {'System': DROMI, 'Body': 9, 'Name': '$MULTIPLAYER_SCENARIO42_TITLE;',
                'Name_Localised': 'Nav Beacon'}
        self.assertEqual(self.h.status(dest), ['Destination locked: Nav Beacon, in this system'])
        self.assertEqual(self.h.status({'System': DROMI, 'Body': 9, 'Name': '$UNKNOWN;'}), [])

    def test_switching_from_body_to_station_announces_new_lock(self):
        self.h.status()
        self.h.status({'System': DROMI, 'Body': 1, 'Name': 'Dromi 1'})
        self.assertEqual(self.h.status(_station('Coelho Station', 3)),
                         ['Destination locked: Coelho Station, station in this system'])

    def test_other_system_lock_left_to_fsd_target_announcement(self):
        self.h.status()
        self.assertEqual(self.h.status({'System': OTHER, 'Body': 0, 'Name': 'Sharur'}), [])

    def test_clearing_an_in_system_lock_is_announced_at_info_priority(self):
        self.h.status()
        self.h.status(_station())
        self.h.seq += 1
        self.h.now += timedelta(seconds=1)
        obs = Observation('build', 'sess', self.h.seq, self.h.now.isoformat(), 'status', 'Status',
                          {'event': 'Status', 'timestamp': self.h.now.isoformat(), 'Flags': IN_SHIP | SUPERCRUISE})
        self.h.engine.consume(obs)
        msgs = self.h.feedback.on_observation(obs)
        self.assertEqual([m.text for m in msgs], ['Destination cleared'])
        self.assertEqual(msgs[0].priority, INFO)

    def test_clear_after_docking_is_silent(self):
        self.h.status()
        self.h.status(_station())
        self.assertEqual(self.h.status(flags=IN_SHIP | DOCKED), [])

    def test_clear_is_silent_in_quiet_mode(self):
        self.h.status()
        self.h.status(_station())
        self.assertEqual(self.h.status(verbosity='quiet'), [])

    def test_jump_to_new_system_forgets_old_local_lock(self):
        self.h.status()
        self.h.status(_station())
        self.h.arrive(OTHER, 'Sharur')
        # Old in-system lock no longer applies; its disappearance is not a "clear".
        self.assertEqual(self.h.status(), [])

    def test_unknown_current_system_still_confirms_lock_unless_fsd_target(self):
        h = _Harness(self, 'en')
        h.status()
        self.assertEqual(h.status(_station()), ['Destination locked: Mawson Dock'])
        h.emit('journal', 'FSDTarget', {'Name': 'Sharur', 'SystemAddress': OTHER})
        self.assertEqual(h.status({'System': OTHER, 'Body': 0, 'Name': 'Sharur'}), [])

    def test_on_foot_status_is_ignored(self):
        self.h.status()
        on_foot = {'Flags': 0, 'Flags2': 1 << 0, 'Destination': _station()}
        self.assertEqual(self.h.emit('status', 'Status', on_foot), [])

    def test_controller_speaks_destination_lock_in_product_mode(self):
        controller = AssistiveController(self.h.engine, mode='product')
        texts = []
        steps = (
            ('journal', 'Location', {'StarSystem': 'Dromi', 'SystemAddress': DROMI, 'Docked': False}),
            ('status', 'Status', {'Flags': IN_SHIP | SUPERCRUISE}),
            ('status', 'Status', {'Flags': IN_SHIP | SUPERCRUISE, 'Destination': _station()}),
        )
        for source, kind, extra in steps:
            self.h.seq += 1
            self.h.now += timedelta(seconds=1)
            payload = {'event': kind, 'timestamp': self.h.now.isoformat(), **extra}
            obs = Observation('build', 'sess', self.h.seq, self.h.now.isoformat(), source, kind, payload)
            texts.extend(m.text for m in controller.consume(obs))
        self.assertIn('Destination locked: Mawson Dock, station in this system', texts)


class DestinationLockKoreanTests(unittest.TestCase):
    def setUp(self):
        self.h = _Harness(self, 'ko')
        self.h.arrive()

    def test_station_lock_korean(self):
        self.h.status()
        self.assertEqual(self.h.status(_station()), ['목적지 설정: Mawson Dock, 이 성계의 정거장'])

    def test_body_lock_korean(self):
        self.h.status()
        self.assertEqual(self.h.status({'System': DROMI, 'Body': 1, 'Name': 'Dromi 1'}),
                         ['목적지 설정: Dromi 1, 이 성계'])

    def test_clear_korean(self):
        self.h.status()
        self.h.status(_station())
        self.assertEqual(self.h.status(), ['목적지 해제'])


if __name__ == '__main__':
    unittest.main()
