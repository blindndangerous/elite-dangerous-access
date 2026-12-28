"""Speech for the discovery scan, identified bodies and their signals, through the real ship feedback."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest
from unittest import mock

from elite_access.accessibility import AccessibilityEngine, FOCUS
from elite_access.i18n import use_language
from elite_access.protocol import Observation
from elite_access.ship_feedback import ShipOperationFeedback

PLANET = {
    'ScanType': 'Detailed', 'BodyName': 'AY Indi A 2', 'BodyID': 9, 'StarSystem': 'AY Indi',
    'SystemAddress': 4756844024538, 'PlanetClass': 'High metal content body',
    'TerraformState': 'Terraformable', 'Landable': True, 'WasDiscovered': False,
}


class ExplorationSpeechTests(unittest.TestCase):
    def _start(self, lang):
        self.now = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
        self.seq = 0
        self.engine = AccessibilityEngine(now=lambda: self.now)
        self.feedback = ShipOperationFeedback(self.engine)
        return use_language(lang)

    def _say(self, event, verbosity='normal', **fields):
        self.seq += 1
        self.now += timedelta(seconds=1)
        payload = {'event': event, 'timestamp': self.now.isoformat(), **fields}
        obs = Observation('build', 'sess', self.seq, self.now.isoformat(), 'journal', event, payload)
        self.engine.consume(obs)
        self.assertIsNone(self.engine.last_rejection)
        self.last = self.feedback.on_observation(obs, verbosity=verbosity)
        return [m.text for m in self.last]

    def test_discovery_scan(self):
        for lang, many, one in (
            ('ko', '탐색 스캔 완료, 천체 12개, 기타 신호 5개', '탐색 스캔 완료, 천체 1개'),
            ('en', 'Discovery scan complete, 12 bodies, 5 other signals', 'Discovery scan complete, 1 body'),
        ):
            with self.subTest(lang), self._start(lang):
                self.assertEqual(self._say('FSSDiscoveryScan', Progress=0.2, BodyCount=12, NonBodyCount=5), [many])
                self.assertEqual(self.last[0].priority, FOCUS)
                self.assertEqual(self.feedback.exploration.last_count[0], 12)
                self.assertEqual(self.feedback.exploration.body_count, 12)
                self.assertEqual(self._say('FSSDiscoveryScan', BodyCount=1, NonBodyCount=0), [one])

    def test_no_body_is_missing_once_all_are_known(self):
        with self._start('en'):
            self._say('FSSDiscoveryScan', Progress=1.0, BodyCount=13, NonBodyCount=32)
            self.assertIsNone(self.feedback.exploration.body_count)
            self.assertEqual(self.feedback.exploration.last_count[0], 13)
            self._say('FSSDiscoveryScan', Progress=0.5, BodyCount=13, NonBodyCount=32)
            self.assertEqual(self.feedback.exploration.body_count, 13)
            self._say('FSSAllBodiesFound', Count=13)
            self.assertIsNone(self.feedback.exploration.body_count)

    def test_a_carrier_jump_forgets_the_last_system(self):
        with self._start('en'):
            self._say('FSSDiscoveryScan', Progress=0.5, BodyCount=13, NonBodyCount=0)
            self._say('CarrierJump', StarSystem='Lai', SystemAddress=1)
            self.assertIsNone(self.feedback.exploration.body_count)

    def test_identified_bodies(self):
        for lang, planet, star in (
            ('ko', 'A 2, High metal content body, 테라포밍 가능, 착륙 가능, 최초 발견', 'AY Indi, M형 항성'),
            ('en', 'A 2, High metal content body, terraformable, landable, not discovered before',
             'AY Indi, Class M star'),
        ):
            with self.subTest(lang), self._start(lang):
                self.assertEqual(self._say('Scan', **PLANET), [planet])
                self.assertEqual(self._say('Scan', ScanType='Detailed', BodyName='AY Indi', BodyID=0,
                                           StarSystem='AY Indi', StarType='M', WasDiscovered=True), [star])

    def test_a_second_scan_of_the_same_body_is_silent_until_the_next_system(self):
        with self._start('en'):
            self.assertEqual(len(self._say('Scan', **PLANET)), 1)
            self.assertEqual(self._say('Scan', **PLANET), [])
            self._say('FSDJump', StarSystem='Lai', SystemAddress=1)
            self.assertIsNone(self.feedback.exploration.body_count)
            self.assertEqual(len(self._say('Scan', **PLANET)), 1)

    def test_scans_nobody_asked_for_are_silent(self):
        with self._start('en'):
            for kind in ('AutoScan', 'NavBeaconDetail', None):
                self.assertEqual(self._say('Scan', **{**PLANET, 'ScanType': kind}), [])
            self.assertEqual(len(self._say('Scan', **PLANET)), 1)

    def test_signals_on_a_body(self):
        signals = [
            {'Type': '$SAA_SignalType_Biological;', 'Type_Localised': 'Biological', 'Count': 2},
            {'Type': '$SAA_SignalType_Geological;', 'Type_Localised': 'Geological', 'Count': 3},
            {'Type': '$SAA_SignalType_Unknown;', 'Count': 1},
        ]
        for lang, said in (('ko', 'AY Indi A 2 신호, Biological 2, Geological 3'),
                           ('en', 'AY Indi A 2 signals, Biological 2, Geological 3')):
            with self.subTest(lang), self._start(lang):
                body = {'BodyName': 'AY Indi A 2', 'BodyID': 9, 'SystemAddress': 1}
                self.assertEqual(self._say('FSSBodySignals', Signals=signals, **body), [said])
                self.assertEqual(self._say('FSSBodySignals', Signals=signals, **body), [])

    def test_all_bodies_found(self):
        for lang, said in (('ko', '모든 천체 발견, 12개'), ('en', 'All bodies found, 12')):
            with self.subTest(lang), self._start(lang):
                self.assertEqual(self._say('FSSAllBodiesFound', SystemName='AY Indi', Count=12), [said])

    def test_in_the_scanner_all_bodies_found_waits_for_the_screen(self):
        for lang, text in (('en', 'All bodies found, 5'), ('ko', '모든 천체 발견, 5개')):
            with self.subTest(lang), self._start(lang):
                state = SimpleNamespace(status='current', value=9)
                with mock.patch.object(self.feedback.exploration.engine, 'read_state', return_value=state):
                    said = self.feedback.exploration.on_journal('FSSAllBodiesFound', {'Count': 5}, verbosity='normal')
                self.assertEqual(said, [])
                self.assertEqual(self.feedback.exploration.held_all_found[:2], (text, 5))

    def test_distance_of_a_body(self):
        for lang, said in (('en', 'AB 1, Icy body, 4587 light seconds'), ('ko', 'AB 1, Icy body, 4587광초')):
            with self.subTest(lang), self._start(lang):
                self.assertEqual(self._say('Scan', ScanType='Detailed', BodyName='AY Indi AB 1', BodyID=22,
                                           StarSystem='AY Indi', PlanetClass='Icy body', Landable=False,
                                           WasDiscovered=True, DistanceFromArrivalLS=4586.791254), [said])
                self.assertEqual(self.feedback.exploration.last_body[0], 'AY Indi AB 1')

    def test_quiet_and_damaged_events_say_nothing(self):
        with self._start('en'):
            self.assertEqual(self._say('Scan', verbosity='quiet', **PLANET), [])
            self.assertEqual(self._say('Scan', ScanType='Detailed'), [])
            self.assertEqual(self._say('FSSBodySignals', BodyName='X', Signals=None), [])
            self.assertEqual(self._say('SAAScanComplete', BodyName='', ProbesUsed=4), [])
            self.assertEqual(self._say('SAASignalsFound', BodyName='X', Signals=None, Genuses=None), [])
            self.assertEqual(self._say('FSSSignalDiscovered', SignalName='$USS;'), [])

    def test_saa_scan_complete_and_dedup(self):
        for lang, met, missed, single in (
            (
                'ko',
                '지표면 스캔 완료, AY Indi A 2, 프로브 4개, 효율 목표 6개 달성',
                '지표면 스캔 완료, AY Indi A 3, 프로브 7개, 효율 목표 6개',
                '지표면 스캔 완료, AY Indi A 4, 프로브 1개, 효율 목표 4개 달성',
            ),
            (
                'en',
                'Surface scan complete, AY Indi A 2, 4 probes, efficiency target 6 met',
                'Surface scan complete, AY Indi A 3, 7 probes, efficiency target 6',
                'Surface scan complete, AY Indi A 4, 1 probe, efficiency target 4 met',
            ),
        ):
            with self.subTest(lang), self._start(lang):
                self.assertEqual(
                    self._say('SAAScanComplete', BodyName='AY Indi A 2', BodyID=9, SystemAddress=1,
                              ProbesUsed=4, EfficiencyTarget=6),
                    [met],
                )
                self.assertEqual(
                    self._say('SAAScanComplete', BodyName='AY Indi A 2', BodyID=9, SystemAddress=1,
                              ProbesUsed=4, EfficiencyTarget=6),
                    [],
                )
                self.assertEqual(
                    self._say('SAAScanComplete', BodyName='AY Indi A 3', BodyID=10, SystemAddress=1,
                              ProbesUsed=7, EfficiencyTarget=6),
                    [missed],
                )
                self.assertEqual(
                    self._say('SAAScanComplete', BodyName='AY Indi A 4', BodyID=11, SystemAddress=1,
                              ProbesUsed=1, EfficiencyTarget=4),
                    [single],
                )

    def test_saa_signals_found_with_genuses_and_scan_dedup_alignment(self):
        signals = [{'Type': '$SAA_SignalType_Biological;', 'Type_Localised': 'Biological', 'Count': 2}]
        genuses = [
            {'Genus': '$Codex_Ent_Stratum_Genus_Name;', 'Genus_Localised': 'Stratum'},
            {'Genus': '$Codex_Ent_Bacterial_Genus_Name;', 'Genus_Localised': 'Bacterium'},
            {'Genus': '$Codex_Ent_Unknown_Genus_Name;'},
        ]
        for lang, fss_sig, saa_sig, ring_sig in (
            (
                'ko',
                'AY Indi A 2 신호, Biological 2',
                'AY Indi A 2 지표면 신호, Biological 2, 생물 속 Stratum, Bacterium',
                'AY Indi A 2 A Ring 지표면 신호, Alexandrite 2',
            ),
            (
                'en',
                'AY Indi A 2 signals, Biological 2',
                'AY Indi A 2 surface signals, Biological 2, genuses Stratum, Bacterium',
                'AY Indi A 2 A Ring surface signals, Alexandrite 2',
            ),
        ):
            with self.subTest(lang), self._start(lang):
                # FSS Detailed Scan + FSSBodySignals already spoken
                self.assertEqual(len(self._say('Scan', **PLANET)), 1)
                body = {'BodyName': 'AY Indi A 2', 'BodyID': 9, 'SystemAddress': 4756844024538}
                self.assertEqual(self._say('FSSBodySignals', Signals=signals, **body), [fss_sig])

                # DSS mapping writes SAAScanComplete, SAASignalsFound, and a second Detailed Scan:
                # SAAScanComplete & SAASignalsFound speak independently; second Scan stays silent.
                self.assertEqual(len(self._say('SAAScanComplete', ProbesUsed=5, EfficiencyTarget=6, **body)), 1)
                self.assertEqual(self._say('SAASignalsFound', Signals=signals, Genuses=genuses, **body), [saa_sig])
                self.assertEqual(self._say('SAASignalsFound', Signals=signals, Genuses=genuses, **body), [])
                self.assertEqual(self._say('Scan', WasMapped=True, **PLANET), [])

                # Ring hotspot mapping
                ring = {'BodyName': 'AY Indi A 2 A Ring', 'BodyID': 10, 'SystemAddress': 4756844024538}
                self.assertEqual(
                    self._say('SAASignalsFound', Signals=[{'Type': 'Alexandrite', 'Count': 2}], **ring),
                    [ring_sig],
                )

    def test_fss_signal_discovered_filters_noise_and_speaks_notable_signals(self):
        for lang, hge, nhss, station, megaship, cz in (
            (
                'ko',
                '신호 발견, High Grade Emissions',
                '신호 발견, Non-Human Signal Source, 위협 5',
                '신호 발견, Jameson Memorial',
                '신호 발견, FNS Farragut',
                '신호 발견, Conflict Zone [Low Intensity]',
            ),
            (
                'en',
                'Signal discovered, High Grade Emissions',
                'Signal discovered, Non-Human Signal Source, threat 5',
                'Signal discovered, Jameson Memorial',
                'Signal discovered, FNS Farragut',
                'Signal discovered, Conflict Zone [Low Intensity]',
            ),
        ):
            with self.subTest(lang), self._start(lang):
                # Noisy Fleet Carriers & routine USS MUST stay silent
                self.assertEqual(
                    self._say('FSSSignalDiscovered', SystemAddress=1, SignalName='X12-ABC',
                              IsStation=True, SignalType='FleetCarrier'),
                    [],
                )
                for uss_tok, uss_loc in (
                    ('$USS_Type_Salvage;', 'Degraded Emissions'),
                    ('$USS_Type_Aftermath;', 'Encoded Emissions'),
                    ('$USS_Type_Threat;', 'Weapons Fire'),
                    ('$USS_Type_DistressSignal;', 'Distress Call'),
                    ('$USS_Type_Convoy;', 'Convoy Dispersal Pattern'),
                ):
                    self.assertEqual(
                        self._say('FSSSignalDiscovered', SystemAddress=1, SignalName='$USS;',
                                  SignalName_Localised='Unidentified Signal Source',
                                  USSType=uss_tok, USSType_Localised=uss_loc,
                                  SignalType='USS', ThreatLevel=2, TimeRemaining=900.0),
                        [],
                    )
                # Unlocalised raw token without notable type is silent
                self.assertEqual(
                    self._say('FSSSignalDiscovered', SystemAddress=1, SignalName='$USS_Raw_Only;'),
                    [],
                )
                # Raw $...; token inside *_Localised must also stay silent
                self.assertEqual(
                    self._say('FSSSignalDiscovered', SystemAddress=1, SignalName='$Warzone_Test;',
                              SignalName_Localised='$Warzone_Test;', SignalType='Combat'),
                    [],
                )
                self.assertEqual(
                    self._say('FSSSignalDiscovered', SystemAddress=1, SignalName='$USS;',
                              USSType='$USS_Type_VeryValuableSalvage;',
                              USSType_Localised='$USS_Type_VeryValuableSalvage;', SignalType='USS'),
                    [],
                )

                # Notable USS, Station, Megaship, Combat Zone speak concisely and dedup
                self.assertEqual(
                    self._say('FSSSignalDiscovered', SystemAddress=1, SignalName='$USS;',
                              USSType='$USS_Type_VeryValuableSalvage;',
                              USSType_Localised='High Grade Emissions',
                              SignalType='USS', ThreatLevel=0),
                    [hge],
                )
                self.assertEqual(
                    self._say('FSSSignalDiscovered', SystemAddress=1, SignalName='$USS;',
                              USSType='$USS_Type_VeryValuableSalvage;',
                              USSType_Localised='High Grade Emissions',
                              SignalType='USS', ThreatLevel=0),
                    [],
                )
                self.assertEqual(
                    self._say('FSSSignalDiscovered', SystemAddress=1, SignalName='$USS;',
                              USSType='$USS_Type_NonHuman;',
                              USSType_Localised='Non-Human Signal Source',
                              SignalType='USS', ThreatLevel=5),
                    [nhss],
                )
                self.assertEqual(
                    self._say('FSSSignalDiscovered', SystemAddress=1, SignalName='Jameson Memorial',
                              IsStation=True, SignalType='Station'),
                    [station],
                )
                self.assertEqual(
                    self._say('FSSSignalDiscovered', SystemAddress=1, SignalName='FNS Farragut',
                              SignalType='Megaship'),
                    [megaship],
                )
                self.assertEqual(
                    self._say('FSSSignalDiscovered', SystemAddress=1, SignalName='$Warzone_PointRace_Low;',
                              SignalName_Localised='Conflict Zone [Low Intensity]', SignalType='Combat'),
                    [cz],
                )


if __name__ == '__main__':
    unittest.main()
