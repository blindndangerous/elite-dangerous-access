"""Offline unit tests for src/elite_access/mining_briefing.py in KO and EN."""
from __future__ import annotations

from types import SimpleNamespace
import unittest

from elite_access.i18n import use_language
from elite_access.mining_briefing import (
    build_ignore_key_set,
    extract_journal_prospected_material_keys,
    format_already_depleted_alert,
    format_mining_status,
    format_prospected_asteroid_briefing,
    format_refinery_jam_alert,
    is_depletion_ship_computer_text,
    is_resource_ignored,
    match_journal_depleted_rock,
    nearest_hostile_summary,
    normalize_resource_key,
    parse_prospector_remaining_pct,
)
from native.hubs.universe.models import AsteroidMaterialView, ReferenceFrame, RingAsteroidView


def _rock(
    pid: tuple[int, int] = (1, 1),
    *,
    world_pos: tuple[float, float, float] = (100.0, 0.0, 0.0),
    radius_m: float = 20.0,
    surface_m: float = 80.0,
    is_prospected: bool = True,
    is_depleted: bool = False,
    content_level: str = 'High',
    materials: tuple[AsteroidMaterialView, ...] = (),
    motherlode: str = '',
) -> RingAsteroidView:
    return RingAsteroidView(
        persist_id=pid,
        world_pos=world_pos,
        scale=1.0,
        radius_m=radius_m,
        distance_m=surface_m + radius_m,
        surface_m=surface_m,
        is_prospected=is_prospected,
        is_depleted=is_depleted,
        content_level=content_level,
        materials=materials,
        motherlode=motherlode,
    )


class MiningBriefingTests(unittest.TestCase):
    def test_resource_key_normalization_and_ignore_list_matching(self) -> None:
        self.assertEqual(normalize_resource_key('$LowTemperatureDiamond_name;'), 'lowtemperaturediamond')
        self.assertEqual(normalize_resource_key('Painite'), 'painite')
        self.assertEqual(normalize_resource_key('   '), '')
        data_flow = SimpleNamespace(
            ignore_list=SimpleNamespace(ignored_resources=('$Indite_name;', 'Low Temperature Diamond'))
        )
        keys = build_ignore_key_set(data_flow)
        self.assertTrue(is_resource_ignored('indite', keys))
        self.assertTrue(is_resource_ignored('$Indite_name;', keys))
        self.assertTrue(is_resource_ignored('lowtemperaturediamond', keys))
        self.assertFalse(is_resource_ignored('platinum', keys))
        self.assertFalse(is_resource_ignored('', keys))

    def test_prospector_remaining_pct_and_depletion_text(self) -> None:
        self.assertEqual(parse_prospector_remaining_pct('Minerals Remaining: 42.5%'), 42.5)
        self.assertEqual(parse_prospector_remaining_pct('minerals remaining 0%'), 0.0)
        self.assertEqual(parse_prospector_remaining_pct('Minerals Remaining - 100%'), 100.0)
        self.assertIsNone(parse_prospector_remaining_pct('Minerals Remaining: 105%'))
        self.assertIsNone(parse_prospector_remaining_pct('no percentage here'))
        self.assertIsNone(parse_prospector_remaining_pct(None))

        self.assertTrue(is_depletion_ship_computer_text('Asteroid   is depleted.'))
        self.assertTrue(is_depletion_ship_computer_text('Resources Depleted'))
        self.assertFalse(is_depletion_ship_computer_text('Limpet expired'))

    def test_prospected_briefing_fair_play_and_ignore_filtering(self) -> None:
        mats = (
            AsteroidMaterialView(1, 'platinum', 34.5),
            AsteroidMaterialView(2, 'indite', 12.0),
        )
        # Fair-play gate: unprospected rock must never expose mineral fields.
        unprospected = _rock(is_prospected=False, materials=mats, motherlode='monazite')
        self.assertEqual(format_prospected_asteroid_briefing(unprospected), ('', False))

        prospected = _rock(is_prospected=True, content_level='High', materials=mats, motherlode='monazite')
        for lang, expected_head, expected_core, expected_ign in (
            ('ko', '탐사 완료, 함량 높음', '코어', '무시 1종 제외'),
            ('en', 'Prospected, High content', 'core', '1 ignored excluded'),
        ):
            with self.subTest(lang=lang), use_language(lang):
                text, wanted = format_prospected_asteroid_briefing(prospected, ignored_keys=('indite',))
                self.assertTrue(wanted)
                self.assertIn(expected_head, text)
                self.assertIn('34.5%', text)
                self.assertIn(expected_core, text)
                self.assertIn(expected_ign, text)

        # All minerals ignored returns skip alert and has_wanted=False.
        with use_language('ko'):
            text, wanted = format_prospected_asteroid_briefing(
                prospected, ignored_keys=('platinum', 'indite', 'monazite')
            )
            self.assertFalse(wanted)
            self.assertIn('건너뛰세요', text)
        with use_language('en'):
            text, wanted = format_prospected_asteroid_briefing(
                prospected, ignored_keys=('platinum', 'indite', 'monazite')
            )
            self.assertFalse(wanted)
            self.assertIn('all minerals ignored', text)

        # Content tier fallback when no mineral names are populated.
        tier_only = _rock(is_prospected=True, content_level='Medium', materials=(), motherlode='')
        with use_language('en'):
            text, wanted = format_prospected_asteroid_briefing(tier_only)
            self.assertTrue(wanted)
            self.assertEqual(text, 'Prospected, Medium content')

    def test_refinery_jam_alert_and_already_depleted_alert(self) -> None:
        ref_named = SimpleNamespace(unallocated=(SimpleNamespace(name='platinum'), SimpleNamespace(name='osmium')))
        ref_empty = SimpleNamespace(unallocated=())
        with use_language('ko'):
            self.assertIn('정제기 막힘:', format_refinery_jam_alert(ref_named))
            self.assertIn('모든 정제 칸이 찼고', format_refinery_jam_alert(ref_empty))
            self.assertIn('다음 미탐사', format_already_depleted_alert(True))
            self.assertEqual(format_already_depleted_alert(False), '이미 고갈된 소행성')
        with use_language('en'):
            self.assertIn('Refinery jammed:', format_refinery_jam_alert(ref_named))
            self.assertIn('all bins full', format_refinery_jam_alert(ref_empty))
            self.assertIn('switching to next unprospected', format_already_depleted_alert(True))
            self.assertEqual(format_already_depleted_alert(False), 'Already depleted asteroid')

    def test_nearest_hostile_summary_hidden_empty_and_ranked(self) -> None:
        self.assertEqual(nearest_hostile_summary(None), (0, '', ''))
        hidden = SimpleNamespace(visible=False, blips=(SimpleNamespace(affiliation='hostile_red', distance_m=500.0),))
        self.assertEqual(nearest_hostile_summary(hidden), (0, '', ''))

        radar = SimpleNamespace(
            visible=True,
            blips=(
                SimpleNamespace(affiliation='friendly_green', distance_m=100.0, x=0.0, y=0.0, z=100.0),
                SimpleNamespace(affiliation='hostile_red', distance_m=2400.0, x=1.0, y=0.0, z=0.0),
                SimpleNamespace(affiliation='hostile_red', distance_m=600.0, x=0.0, y=0.0, z=1.0),
            ),
        )
        with use_language('en'):
            cnt, bearing, dist = nearest_hostile_summary(radar)
        self.assertEqual(cnt, 2)
        self.assertTrue(bearing)
        self.assertTrue(dist)

    def test_journal_depletion_matching_priority_and_range(self) -> None:
        payload_alive = {'event': 'ProspectedAsteroid', 'Remaining': 50.0, 'Materials': [{'Name': 'Platinum'}]}
        self.assertIsNone(extract_journal_prospected_material_keys(payload_alive))

        payload_zero = {
            'event': 'ProspectedAsteroid',
            'Remaining': 0.0,
            'Materials': [{'Name': 'Platinum'}, {'Name': 'Painite'}],
        }
        keys = extract_journal_prospected_material_keys(payload_zero)
        self.assertEqual(keys, frozenset({'platinum', 'painite'}))

        mats = (AsteroidMaterialView(1, 'platinum', 20.0), AsteroidMaterialView(2, 'painite', 10.0))
        far = _rock((10, 1), world_pos=(5000.0, 0.0, 0.0), surface_m=5000.0, materials=mats)
        near = _rock((10, 2), world_pos=(200.0, 0.0, 0.0), surface_m=180.0, materials=mats)
        active = _rock((10, 3), world_pos=(600.0, 0.0, 0.0), surface_m=580.0, materials=mats)
        new_attached = _rock((10, 4), world_pos=(900.0, 0.0, 0.0), surface_m=880.0, materials=mats)
        frame = ReferenceFrame((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))

        self.assertEqual(
            match_journal_depleted_rock(
                (far, near, active, new_attached), keys,
                active_id=(10, 3), newly_attached=((10, 4),), ref_frame=frame, max_range_m=500.0,
            ),
            (10, 4),
        )
        self.assertEqual(
            match_journal_depleted_rock(
                (far, near, active), keys,
                active_id=(10, 3), newly_attached=(), ref_frame=frame, max_range_m=500.0,
            ),
            (10, 3),
        )
        self.assertEqual(
            match_journal_depleted_rock(
                (far, near), keys,
                active_id=None, newly_attached=(), ref_frame=frame, max_range_m=500.0,
            ),
            (10, 2),
        )
        self.assertIsNone(
            match_journal_depleted_rock(
                (far,), keys,
                active_id=None, newly_attached=(), ref_frame=frame, max_range_m=500.0,
            )
        )

    def test_format_mining_status_empty_and_full_bilingual(self) -> None:
        with use_language('ko'):
            self.assertIn('아직 읽지 못했습니다', format_mining_status())
        with use_language('en'):
            self.assertIn('not available yet', format_mining_status())

        active = _rock(
            (1, 7),
            surface_m=120.0,
            is_prospected=True,
            materials=(AsteroidMaterialView(1, 'platinum', 40.0),),
            motherlode='alexandrite',
        )
        unprosp = _rock((1, 8), surface_m=300.0, is_prospected=False)
        universe = SimpleNamespace(local=SimpleNamespace(in_planetary_ring=True, asteroids=(active, unprosp)))
        ship = SimpleNamespace(cargo=SimpleNamespace(used=24, capacity=64), mining=None)
        data_flow = SimpleNamespace(
            ignore_list=SimpleNamespace(ignored_resources=('indite',)),
            refinery=SimpleNamespace(
                installed=True, occupied_bins=1, capacity=6, is_jammed=True, unallocated=(SimpleNamespace(name='platinum'),),
                bins=(SimpleNamespace(is_empty=False, name='platinum', fill_pct=80),),
            ),
            inventory_modules=SimpleNamespace(
                cargo_capacity=64, cargo_used=24,
                cargo_items=(SimpleNamespace(name='drones', localised_name='Limpet', count=10),),
            ),
        )
        with use_language('ko'):
            out_ko = format_mining_status(
                universe_snap=universe, ship_snap=ship, data_flow_snap=data_flow,
                hud_target_name='Minerals Remaining 65%', active_mining_id=(1, 7),
                visited_count=3, depleted_count=1,
            )
            for snippet in ('채굴 중 소행성', '잔여 65%', '고리 탐사 3개', '막힘 주의', '림펫 10기', '화물 24/64톤', '광물 14톤', '무시 목록 1종'):
                self.assertIn(snippet, out_ko)
        with use_language('en'):
            out_en = format_mining_status(
                universe_snap=universe, ship_snap=ship, data_flow_snap=data_flow,
                hud_target_name='Minerals Remaining 65%', active_mining_id=(1, 7),
                visited_count=3, depleted_count=1,
            )
            for snippet in ('Mining asteroid', '65% remaining', '3 prospected in ring', 'jammed', '10 limpets in cargo', 'Cargo 24/64t', '14t ore', '1 ignored'):
                self.assertIn(snippet, out_en)


if __name__ == '__main__':
    unittest.main()
