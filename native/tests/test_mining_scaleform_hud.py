"""Offline unit tests for Mining Scaleform HUD readers and bilingual formatters."""
from __future__ import annotations

import json
import unittest
from unittest.mock import Mock, patch

from elite_access.i18n import use_language
from native.hubs.scaleform.constants import BUILD_ID
from native.hubs.scaleform.hud.combat import read_combat_hud
from native.hubs.scaleform.hud.ship_computer import read_ship_computer_hud
from native.hubs.scaleform.hud.telemetry import read_hud_telemetry
from native.hubs.scaleform.hud.telemetry_format import (
    format_hud_telemetry,
    format_mining_telemetry,
)
from native.hubs.scaleform.models import (
    CombatHudSnapshot,
    HudTelemetrySnapshot,
    ShipComputerSnapshot,
    TargetSightSnapshot,
    UISessionCache,
)


class _FakeSession:
    game = {'pid': 3333, 'creation': 133000000000000000, 'path': r'C:\Games\EliteDangerous64.exe'}
    build_id = BUILD_ID
    module_base = 0x3000

    def begin(self, *args, **kwargs) -> None:
        pass


class MiningScaleformHudTests(unittest.TestCase):
    def test_snapshot_defaults_and_to_record_keys(self) -> None:
        hud = HudTelemetrySnapshot()
        self.assertFalse(hud.mining_active)
        self.assertIsNone(hud.mining_progress)
        self.assertFalse(hud.mining_minigame_active)
        self.assertIsNone(hud.mining_extraction_succeeded)
        hud_rec = hud.to_record()
        for key in (
            'mining_active',
            'mining_progress',
            'mining_minigame_active',
            'mining_minigame_progress',
            'mining_drill_state',
            'mining_minigame_header',
            'mining_minigame_footer',
            'mining_density_header',
            'mining_quality_header',
            'mining_drill_controls',
            'mining_prep_header',
            'mining_prep_description',
            'mining_extraction_succeeded',
            'mining_extraction_text',
        ):
            self.assertIn(key, hud_rec)

        sc = ShipComputerSnapshot()
        self.assertFalse(sc.material_scan_visible)
        self.assertEqual(sc.material_scan_rows, ())
        self.assertFalse(sc.motherlode_detonation_visible)
        self.assertIsNone(sc.motherlode_detonation_succeeded)
        self.assertIsNone(sc.motherlode_detonation_text)
        sc_rec = sc.to_record()
        for key in (
            'material_scan_visible',
            'material_scan_remaining_header',
            'material_scan_remaining_value',
            'material_scan_details_header',
            'material_scan_page',
            'material_scan_total_pages',
            'material_scan_rows',
            'motherlode_detonation_visible',
            'motherlode_time_header',
            'motherlode_time_value',
            'motherlode_yield_header',
            'motherlode_yield_status',
            'motherlode_detonation_succeeded',
            'motherlode_detonation_text',
        ):
            self.assertIn(key, sc_rec)

        ts = TargetSightSnapshot()
        self.assertEqual(ts.mining_marker_count, 0)
        self.assertFalse(ts.mining_marker_highlighted)
        self.assertFalse(ts.mining_marker_ignored)
        ts_rec = ts.to_record()
        for key in (
            'mining_marker_count',
            'mining_marker_highlighted',
            'mining_marker_ignored',
            'mining_marker_highlighted_count',
            'mining_marker_ignored_count',
        ):
            self.assertIn(key, ts_rec)

    def test_cockpit_gauge_mining_info_container_and_displacement_minigame(self) -> None:
        def _run_gauge(
            topic: str,
            *,
            mc_vis: bool = True,
            dm_vis: bool = True,
            succ_vis: bool = False,
            fail_vis: bool = False,
            drill_state: int = 1,
            mining_prog: float = 0.65,
            dm_prog: float = 0.42,
        ):
            refs = {
                (1, '_content'): {'as3': 2, 'own_visible': True},
                (2, 'targetPanel'): {'as3': 3, 'own_visible': True},
                (3, 'miningInfoContainer'): {'as3': 10, 'own_visible': mc_vis},
                (10, '_displacementMissileMiniGame'): {'as3': 11, 'own_visible': dm_vis},
                (11, 'resourceExtractionSuccesfulAnim'): {'as3': 12, 'own_visible': succ_vis},
                (11, 'resourceExtractionFailedAnim'): {'as3': 13, 'own_visible': fail_vis},
            }
            texts = {
                (3, 'shipName'): 'Sub-Surface Deposit',
                (3, 'distance'): '180m',
                (11, 'headerLabel'): 'SUB-SURFACE EXTRACTION',
                (11, 'footerLabel'): 'LOW TEMPERATURE DIAMONDS',
                (11, 'densityHeaderLabel'): 'DENSITY',
                (11, 'qualityHeaderLabel'): 'YIELD',
                (11, 'drillControlsLabel'): 'HOLD TO DRILL / RELEASE TO DETONATE',
                (11, 'miningPreparationHeaderLabel'): 'DEPLOYING DRILL',
                (11, 'miningPreparationDescriptionLabel'): 'STAND BY FOR EXTRACTION',
                (12, 'text'): 'EXTRACTION SUCCESSFUL',
                (13, 'text'): 'EXTRACTION FAILED',
            }
            fields = {(11, '_currentDrillState'): drill_state}
            nums = {(10, '_miningProgress'): mining_prog, (11, '_currentProgress'): dm_prog}
            touched: list[str] = []

            def _fake_ref(_g, obj, fld, _c, **_kw):
                touched.append(fld)
                return refs.get((obj['as3'], fld))

            fake_graph = Mock()
            fake_graph.nodes = {}
            fake_graph.from_display.return_value = {'as3': 1}

            with patch('native.hubs.scaleform.hud.telemetry.read_ui_scheduler_components', return_value={'components': [0]}), \
                 patch('native.hubs.scaleform.hud.telemetry._read_registered_resources_fast', return_value={'settled': True, 'manager': '0x10', 'resources': [{'resource': '0x100', 'node': '0x200'}]}), \
                 patch('native.hubs.scaleform.hud.telemetry._read_resource_chain_fast', return_value={'root': '0x300', 'root_owner_slot': '0x301'}), \
                 patch('native.hubs.scaleform.hud.telemetry.DiscoveryPacket', return_value=fake_graph), \
                 patch('native.hubs.scaleform.hud.telemetry._cached_class_name', return_value='CockpitGaugePanelApp'), \
                 patch('native.hubs.scaleform.memory._read_reference_fast', side_effect=_fake_ref), \
                 patch('native.hubs.scaleform.hud.telemetry._read_reference_fast', side_effect=_fake_ref), \
                 patch('native.hubs.scaleform.hud.telemetry._read_text_ref', side_effect=lambda _g, obj, fld, _c: texts.get((obj['as3'], fld))), \
                 patch('native.hubs.scaleform.hud.telemetry._read_field_fast', side_effect=lambda _g, obj, fld, _k, _c: fields.get((obj['as3'], fld))), \
                 patch('native.hubs.scaleform.hud.telemetry._read_number_field', side_effect=lambda _g, obj, fld, _c: nums.get((obj['as3'], fld))), \
                 patch('native.hubs.scaleform.hud.telemetry._finish_packet', return_value={'validated': True, 'identity_and_file_verified_at_end': True}):
                snap = read_hud_telemetry(_FakeSession(), game=_FakeSession.game, topic=topic)
            return snap, touched

        # 1. Fast topic='mining' reads only miningInfoContainer on targetPanel, skipping combat/vitals/cruise/docking
        snap_ok, touched = _run_gauge('mining', succ_vis=True, drill_state=1)
        self.assertIsNotNone(snap_ok)
        self.assertTrue(snap_ok.mining_active)
        self.assertEqual(snap_ok.mining_progress, 0.65)
        self.assertTrue(snap_ok.mining_minigame_active)
        self.assertEqual(snap_ok.mining_minigame_progress, 0.42)
        self.assertEqual(snap_ok.mining_drill_state, 1)
        self.assertEqual(snap_ok.mining_minigame_header, 'SUB-SURFACE EXTRACTION')
        self.assertEqual(snap_ok.mining_minigame_footer, 'LOW TEMPERATURE DIAMONDS')
        self.assertEqual(snap_ok.mining_density_header, 'DENSITY')
        self.assertEqual(snap_ok.mining_quality_header, 'YIELD')
        self.assertEqual(snap_ok.mining_drill_controls, 'HOLD TO DRILL / RELEASE TO DETONATE')
        self.assertEqual(snap_ok.mining_prep_header, 'DEPLOYING DRILL')
        self.assertEqual(snap_ok.mining_prep_description, 'STAND BY FOR EXTRACTION')
        self.assertTrue(snap_ok.mining_extraction_succeeded)
        self.assertEqual(snap_ok.mining_extraction_text, 'EXTRACTION SUCCESSFUL')
        for forbidden in ('speed', 'heat', 'shields', 'playerHullIndicator', 'cruisePanel', 'dockingInfo', 'locationPanel', 'targetShields'):
            self.assertNotIn(forbidden, touched)

        # 2. Failed extraction anim uses slot 'text' (and drill_state=0 without prep header speaks localized drill state)
        snap_fail, _ = _run_gauge('mining', fail_vis=True, drill_state=0)
        self.assertFalse(snap_fail.mining_extraction_succeeded)
        self.assertEqual(snap_fail.mining_extraction_text, 'EXTRACTION FAILED')
        self.assertEqual(snap_fail.mining_drill_state, 0)

        from dataclasses import replace as _dc_replace
        snap_deploy_no_prep = _dc_replace(snap_fail, mining_prep_header=None)

        # 3. Hidden miningInfoContainer fails closed (no stale minigame text leaked)
        snap_hidden, _ = _run_gauge('mining', mc_vis=False, succ_vis=True)
        self.assertFalse(snap_hidden.mining_active)
        self.assertFalse(snap_hidden.mining_minigame_active)
        self.assertIsNone(snap_hidden.mining_minigame_header)
        self.assertIsNone(snap_hidden.mining_extraction_text)

        # 4. Bilingual formatting in KO & EN
        with use_language('ko'):
            ko_text = format_hud_telemetry(snap_ok, 'mining')
            self.assertIn('추출 성공, EXTRACTION SUCCESSFUL', ko_text)
            self.assertIn('드릴 작동 중', ko_text)
            self.assertIn('진행률 42%', ko_text)
            self.assertIn('LOW TEMPERATURE DIAMONDS', ko_text)
            self.assertIn('드릴 전개 중', format_hud_telemetry(snap_deploy_no_prep, 'mining'))
            self.assertEqual(format_hud_telemetry(None, 'mining'), '채굴 정보 확인 불가')
            self.assertEqual(format_mining_telemetry(snap_hidden), '채굴 정보 없음')
            self.assertIn('추출 성공', format_hud_telemetry(snap_ok, 'all'))

        with use_language('en'):
            en_text = format_hud_telemetry(snap_fail, 'mining')
            self.assertIn('Extraction failed, EXTRACTION FAILED', en_text)
            self.assertIn('DEPLOYING DRILL', en_text)
            self.assertIn('Progress 42%', en_text)
            self.assertIn('Deploying drill', format_hud_telemetry(snap_deploy_no_prep, 'mining'))
            self.assertEqual(format_hud_telemetry(None, 'mining'), 'Mining telemetry unavailable')
            self.assertEqual(format_mining_telemetry(snap_hidden), 'No mining telemetry')
            self.assertIn('Extraction failed', format_hud_telemetry(snap_fail, 'all'))

    def test_cockpit_info_panel_material_scan_and_motherlode_detonation(self) -> None:
        def _run_info(
            *,
            nps_vis: bool = True,
            msr_vis: bool = True,
            mdp_vis: bool = True,
            good_yield_vis: bool = False,
            too_high_vis: bool = False,
            det_succ_vis: bool = False,
            det_fail_vis: bool = False,
            row2_vis: bool = False,
        ):
            msr_node = {'address': 0x410, 'owner_slot': 0x410, 'kind': 'container', 'name': 'materialScanResultsPanel', 'own_visible': msr_vis}
            row0_node = {'address': 0x411, 'owner_slot': 0x411, 'kind': 'container', 'name': 'row0', 'own_visible': True}
            row1_node = {'address': 0x412, 'owner_slot': 0x412, 'kind': 'container', 'name': 'row1', 'own_visible': True}
            row2_node = {'address': 0x413, 'owner_slot': 0x413, 'kind': 'container', 'name': 'row2', 'own_visible': row2_vis}

            children_map = {
                0x410: [row0_node, row1_node, row2_node],
            }
            cls_map = {
                0x300: 'CockpitInfoPanelApp',
                0x411: 'components.notificationPanels::MaterialScanResultsRow',
                0x412: 'components.notificationPanels::MaterialScanResultsRow',
                0x413: 'components.notificationPanels::MaterialScanResultsRow',
            }
            refs = {
                (0x300, 'content'): {'as3': 0x310, 'own_visible': True},
                (0x310, 'notificationPanelStack'): {'as3': 0x400, 'own_visible': nps_vis},
                (0x400, 'materialScanResultsPanel'): {'as3': 0x410, 'display': 0x410, 'owner_slot': 0x410, 'own_visible': msr_vis},
                (0x410, 'pageIndicator'): {'as3': 0x420, 'own_visible': True},
                (0x400, 'motherlodeDetonationPanel'): {'as3': 0x500, 'own_visible': mdp_vis},
                (0x500, 'motherlodeDetonationGraph'): {'as3': 0x510, 'own_visible': True},
                (0x510, 'goodYieldIndicator'): {'as3': 0x511, 'own_visible': good_yield_vis},
                (0x510, 'tooHighYieldIndicator'): {'as3': 0x512, 'own_visible': too_high_vis},
                (0x500, 'motherlodeDetonationSuccessful'): {'as3': 0x520, 'own_visible': det_succ_vis},
                (0x500, 'motherlodeDetonationFailed'): {'as3': 0x530, 'own_visible': det_fail_vis},
            }
            fields = {
                (0x410, '_currentMaterialPage'): 1,
                (0x420, '_numPages'): 3,
            }
            texts = {
                (0x410, 'materialsRemainingHeader'): 'MATERIALS REMAINING',
                (0x410, 'materialsRemainingValue'): '82.4%',
                (0x410, 'materialDetailsHeader'): 'COMPOSITION',
                (0x411, 'materialNameLabel'): 'Void Opals',
                (0x411, 'percentageLabel'): '28.50%',
                (0x412, 'materialNameLabel'): 'Bromellite',
                (0x412, 'percentageLabel'): '14.20%',
                (0x413, 'materialNameLabel'): 'Stale Hidden Row',
                (0x413, 'percentageLabel'): '99.00%',
                (0x500, 'detonationTimeHeaderLabel'): 'DETONATION IN',
                (0x500, 'detonationTimeValueLabel'): '0:42',
                (0x500, 'detonationYieldHeaderLabel'): 'YIELD LEVEL',
                (0x520, 'placeholderText'): 'DETONATION SUCCESSFUL',
                (0x530, 'placeholderText'): 'DETONATION FAILED',
                # Verify we read placeholderText (not text) on detonation anim clips
                (0x520, 'text'): 'WRONG_SLOT_NAME',
                (0x530, 'text'): 'WRONG_SLOT_NAME',
            }

            fake_graph = Mock()
            fake_graph.nodes = {0x410: msr_node}
            fake_graph.menu = Mock()
            fake_graph.menu.children.side_effect = lambda node: children_map.get(node['address'], ())
            fake_graph.from_display.side_effect = lambda addr, _slot: {'as3': addr, 'own_visible': True}

            with patch('native.hubs.scaleform.hud.ship_computer.read_ui_scheduler_components', return_value={'components': [0]}), \
                 patch('native.hubs.scaleform.hud.ship_computer._read_registered_resources_fast', return_value={'settled': True, 'manager': '0x10', 'resources': [{'resource': '0x100', 'node': '0x200'}]}), \
                 patch('native.hubs.scaleform.hud.ship_computer._read_resource_chain_fast', return_value={'root': '0x300', 'root_owner_slot': '0x301'}), \
                 patch('native.hubs.scaleform.hud.ship_computer.DiscoveryPacket', return_value=fake_graph), \
                 patch('native.hubs.scaleform.memory._cached_class_name', side_effect=lambda _g, obj, _c: cls_map.get(obj['as3'], '')), \
                 patch('native.hubs.scaleform.hud.ship_computer._cached_class_name', side_effect=lambda _g, obj, _c: cls_map.get(obj['as3'], '')), \
                 patch('native.hubs.scaleform.hud.ship_computer._read_reference_fast', side_effect=lambda _g, obj, fld, _c, **_kw: refs.get((obj['as3'], fld))), \
                 patch('native.hubs.scaleform.hud.ship_computer._read_field_fast', side_effect=lambda _g, obj, fld, _k, _c: fields.get((obj['as3'], fld))), \
                 patch('native.hubs.scaleform.hud.ship_computer._read_text_ref', side_effect=lambda _g, obj, fld, _c: texts.get((obj['as3'], fld))), \
                 patch('native.hubs.scaleform.hud.ship_computer._finish_packet', return_value={'validated': True, 'identity_and_file_verified_at_end': True}):
                return read_ship_computer_hud(_FakeSession(), game=_FakeSession.game, skip_overlay_scan=True)

        # 1. Both material scan results and good-yield successful detonation read via notificationPanelStack
        snap_ok = _run_info(good_yield_vis=True, det_succ_vis=True)
        self.assertIsNotNone(snap_ok)
        self.assertTrue(snap_ok.material_scan_visible)
        self.assertEqual(snap_ok.material_scan_remaining_header, 'MATERIALS REMAINING')
        self.assertEqual(snap_ok.material_scan_remaining_value, '82.4%')
        self.assertEqual(snap_ok.material_scan_details_header, 'COMPOSITION')
        self.assertEqual(snap_ok.material_scan_page, 2)
        self.assertEqual(snap_ok.material_scan_total_pages, 3)
        self.assertEqual(
            snap_ok.material_scan_rows,
            (
                {'name': 'Void Opals', 'percentage': '28.50%'},
                {'name': 'Bromellite', 'percentage': '14.20%'},
            ),
        )
        self.assertTrue(snap_ok.motherlode_detonation_visible)
        self.assertEqual(snap_ok.motherlode_time_header, 'DETONATION IN')
        self.assertEqual(snap_ok.motherlode_time_value, '0:42')
        self.assertEqual(snap_ok.motherlode_yield_header, 'YIELD LEVEL')
        self.assertEqual(snap_ok.motherlode_yield_status, 'good')
        self.assertTrue(snap_ok.motherlode_detonation_succeeded)
        self.assertEqual(snap_ok.motherlode_detonation_text, 'DETONATION SUCCESSFUL')

        # 2. Overcharged yield + failed detonation reads placeholderText cleanly
        snap_fail = _run_info(too_high_vis=True, det_fail_vis=True)
        self.assertEqual(snap_fail.motherlode_yield_status, 'too_high')
        self.assertFalse(snap_fail.motherlode_detonation_succeeded)
        self.assertEqual(snap_fail.motherlode_detonation_text, 'DETONATION FAILED')

        # 3. Hidden notificationPanelStack fails closed
        snap_hidden = _run_info(nps_vis=False, det_succ_vis=True)
        self.assertFalse(snap_hidden.material_scan_visible)
        self.assertEqual(snap_hidden.material_scan_rows, ())
        self.assertFalse(snap_hidden.motherlode_detonation_visible)
        self.assertIsNone(snap_hidden.motherlode_detonation_text)

    def test_target_sights_asteroid_mining_markers_and_indicator_pool(self) -> None:
        sml_node = {'address': 0x510, 'owner_slot': 0x510, 'kind': 'container', 'name': '_smallIndicators', 'own_visible': True}
        sml_pool_node = {'address': 0x515, 'owner_slot': 0x515, 'kind': 'container', 'name': '_indicatorPool', 'own_visible': True}
        root_pool_node = {'address': 0x520, 'owner_slot': 0x520, 'kind': 'container', 'name': '_indicatorPool', 'own_visible': True}

        m_hl = {'address': 0x601, 'owner_slot': 0x601, 'kind': 'container', 'name': 'm1', 'own_visible': True}
        m_ig = {'address': 0x602, 'owner_slot': 0x602, 'kind': 'container', 'name': 'm2', 'own_visible': True}
        m_hid = {'address': 0x603, 'owner_slot': 0x603, 'kind': 'container', 'name': 'm3', 'own_visible': False}
        m_pool = {'address': 0x604, 'owner_slot': 0x604, 'kind': 'container', 'name': 'm4', 'own_visible': True}

        children_map = {
            0x510: [m_hl, m_hid],
            0x515: [m_ig, m_hl],  # m_hl repeated -> deduplicated by seen_addrs
            0x520: [m_pool],
        }
        cls_map = {
            0x310: 'TargetSightsApp',
            0x601: 'components::AsteroidMiningMarkersSmall',
            0x602: 'components::AsteroidMiningMarkersSmall',
            0x603: 'components::AsteroidMiningMarkersSmall',
            0x604: 'components::AsteroidMiningMarkersSmall',
        }
        refs = {
            (0x310, '_smallIndicators'): {'as3': 0x510, 'display': 0x510, 'owner_slot': 0x510, 'own_visible': True},
            (0x510, '_indicatorPool'): {'as3': 0x515, 'display': 0x515, 'owner_slot': 0x515, 'own_visible': True},
            (0x310, '_indicatorPool'): {'as3': 0x520, 'display': 0x520, 'owner_slot': 0x520, 'own_visible': True},
            (0x601, 'highlightBox'): {'as3': 0x701, 'own_visible': True},
            (0x601, 'highlightBoxIgnored'): {'as3': 0x702, 'own_visible': False},
            (0x602, 'highlightBox'): {'as3': 0x703, 'own_visible': False},
            (0x602, 'highlightBoxIgnored'): {'as3': 0x704, 'own_visible': True},
            (0x604, 'highlightBox'): {'as3': 0x705, 'own_visible': True},
            (0x604, 'highlightBoxIgnored'): {'as3': 0x706, 'own_visible': False},
        }

        fake_graph = Mock()
        fake_graph.nodes = {0x510: sml_node, 0x515: sml_pool_node, 0x520: root_pool_node}
        fake_graph.menu = Mock()
        fake_graph.menu.children.side_effect = lambda node: children_map.get(node['address'], ())
        fake_graph.from_display.side_effect = lambda addr, _slot: {'as3': addr, 'own_visible': True}

        cache = UISessionCache(_FakeSession.module_base)
        with patch('native.hubs.scaleform.hud.combat.read_ui_scheduler_components', return_value={'components': [0]}), \
             patch('native.hubs.scaleform.hud.combat._read_registered_resources_fast', return_value={'settled': True, 'manager': '0x10', 'resources': [{'resource': '0x101', 'node': '0x210'}]}), \
             patch('native.hubs.scaleform.hud.combat._read_resource_chain_fast', return_value={'root': '0x310', 'root_owner_slot': '0x311'}), \
             patch('native.hubs.scaleform.hud.combat.DiscoveryPacket', return_value=fake_graph), \
             patch('native.hubs.scaleform.memory._cached_class_name', side_effect=lambda _g, obj, _c: cls_map.get(obj['as3'], '')), \
             patch('native.hubs.scaleform.hud.combat._cached_class_name', side_effect=lambda _g, obj, _c: cls_map.get(obj['as3'], '')), \
             patch('native.hubs.scaleform.hud.combat._read_reference_fast', side_effect=lambda _g, obj, fld, _c, **_kw: refs.get((obj['as3'], fld))), \
             patch('native.hubs.scaleform.hud.combat._finish_packet', return_value={'validated': True, 'identity_and_file_verified_at_end': True}):
            snap = read_combat_hud(_FakeSession(), _FakeSession.game, cache=cache)

        self.assertIsInstance(snap, CombatHudSnapshot)
        ts = snap.target_sights
        self.assertEqual(ts.mining_marker_count, 3)  # m_hid skipped, m_hl deduplicated
        self.assertTrue(ts.mining_marker_highlighted)
        self.assertTrue(ts.mining_marker_ignored)
        self.assertEqual(ts.mining_marker_highlighted_count, 2)
        self.assertEqual(ts.mining_marker_ignored_count, 1)

    def test_boundary_malformed_as3_cyclic_pool_and_json_serialization(self) -> None:
        # 1. None sub-clips and NaN/inf/bool numeric fields fail closed without raising
        refs = {
            (1, '_content'): {'as3': 2, 'own_visible': True},
            (2, 'targetPanel'): {'as3': 3, 'own_visible': True},
            (3, 'miningInfoContainer'): {'as3': 10, 'own_visible': True},
            (10, '_displacementMissileMiniGame'): {'as3': 11, 'own_visible': True},
        }
        fake_graph = Mock()
        fake_graph.nodes = {}
        fake_graph.from_display.return_value = {'as3': 1}
        with patch('native.hubs.scaleform.hud.telemetry.read_ui_scheduler_components', return_value={'components': [0]}), \
             patch('native.hubs.scaleform.hud.telemetry._read_registered_resources_fast', return_value={'settled': True, 'manager': '0x10', 'resources': [{'resource': '0x100', 'node': '0x200'}]}), \
             patch('native.hubs.scaleform.hud.telemetry._read_resource_chain_fast', return_value={'root': '0x300', 'root_owner_slot': '0x301'}), \
             patch('native.hubs.scaleform.hud.telemetry.DiscoveryPacket', return_value=fake_graph), \
             patch('native.hubs.scaleform.hud.telemetry._cached_class_name', return_value='CockpitGaugePanelApp'), \
             patch('native.hubs.scaleform.memory._read_reference_fast', side_effect=lambda _g, obj, fld, _c, **_kw: refs.get((obj['as3'], fld))), \
             patch('native.hubs.scaleform.hud.telemetry._read_reference_fast', side_effect=lambda _g, obj, fld, _c, **_kw: refs.get((obj['as3'], fld))), \
             patch('native.hubs.scaleform.hud.telemetry._read_text_ref', return_value=None), \
             patch('native.hubs.scaleform.hud.telemetry._read_field_fast', return_value=99), \
             patch('native.hubs.scaleform.hud.telemetry._read_number_field', side_effect=lambda _g, obj, fld, _c: float('nan') if fld == '_miningProgress' else float('inf')), \
             patch('native.hubs.scaleform.hud.telemetry._finish_packet', return_value={'validated': True, 'identity_and_file_verified_at_end': True}):
            snap = read_hud_telemetry(_FakeSession(), game=_FakeSession.game, topic='mining')
        self.assertIsNotNone(snap)
        self.assertTrue(snap.mining_active)
        self.assertIsNone(snap.mining_progress)
        self.assertIsNone(snap.mining_minigame_progress)
        self.assertIsNone(snap.mining_drill_state)
        json.dumps(snap.to_record(), allow_nan=False)

        # 2. Empty _materialRows + cyclic child node on CockpitInfoPanelApp
        msr_node = {'address': 0x410, 'owner_slot': 0x410, 'kind': 'container', 'name': 'materialScanResultsPanel', 'own_visible': True}
        refs_info = {
            (0x300, 'content'): {'as3': 0x310, 'own_visible': True},
            (0x310, 'notificationPanelStack'): {'as3': 0x400, 'own_visible': True},
            (0x400, 'materialScanResultsPanel'): {'as3': 0x410, 'display': 0x410, 'owner_slot': 0x410, 'own_visible': True},
        }
        fake_graph_i = Mock()
        fake_graph_i.nodes = {0x410: msr_node}
        fake_graph_i.menu = Mock()
        fake_graph_i.menu.children.return_value = [msr_node]
        fake_graph_i.from_display.side_effect = lambda addr, _slot: {'as3': addr, 'own_visible': True}
        with patch('native.hubs.scaleform.hud.ship_computer.read_ui_scheduler_components', return_value={'components': [0]}), \
             patch('native.hubs.scaleform.hud.ship_computer._read_registered_resources_fast', return_value={'settled': True, 'manager': '0x10', 'resources': [{'resource': '0x100', 'node': '0x200'}]}), \
             patch('native.hubs.scaleform.hud.ship_computer._read_resource_chain_fast', return_value={'root': '0x300', 'root_owner_slot': '0x301'}), \
             patch('native.hubs.scaleform.hud.ship_computer.DiscoveryPacket', return_value=fake_graph_i), \
             patch('native.hubs.scaleform.memory._cached_class_name', return_value='CockpitInfoPanelApp'), \
             patch('native.hubs.scaleform.hud.ship_computer._cached_class_name', return_value='CockpitInfoPanelApp'), \
             patch('native.hubs.scaleform.hud.ship_computer._read_reference_fast', side_effect=lambda _g, obj, fld, _c, **_kw: refs_info.get((obj['as3'], fld))), \
             patch('native.hubs.scaleform.hud.ship_computer._read_field_fast', return_value=None), \
             patch('native.hubs.scaleform.hud.ship_computer._read_text_ref', return_value=None), \
             patch('native.hubs.scaleform.hud.ship_computer._finish_packet', return_value={'validated': True, 'identity_and_file_verified_at_end': True}):
            sc = read_ship_computer_hud(_FakeSession(), game=_FakeSession.game, skip_overlay_scan=True)
        self.assertTrue(sc.material_scan_visible)
        self.assertEqual(sc.material_scan_rows, ())
        json.dumps(sc.to_record(), allow_nan=False)

        # 3. Cyclic _indicatorPool and >72 indicators (90 items)
        sml_node = {'address': 0x510, 'owner_slot': 0x510, 'kind': 'container', 'name': '_smallIndicators', 'own_visible': True}
        pool_node = {'address': 0x520, 'owner_slot': 0x520, 'kind': 'container', 'name': '_indicatorPool', 'own_visible': True}
        pool_items = [
            {'address': 0x1000 + idx, 'owner_slot': 0x1000 + idx, 'kind': 'container', 'name': f'm{idx}', 'own_visible': True}
            for idx in range(90)
        ]
        cls_map = {0x310: 'TargetSightsApp', **{0x1000 + idx: 'components::AsteroidMiningMarkersSmall' for idx in range(90)}}
        refs_ts = {
            (0x310, '_smallIndicators'): {'as3': 0x510, 'display': 0x510, 'owner_slot': 0x510, 'own_visible': True},
            (0x510, '_indicatorPool'): {'as3': 0x510, 'display': 0x510, 'owner_slot': 0x510, 'own_visible': True},
            (0x310, '_indicatorPool'): {'as3': 0x520, 'display': 0x520, 'owner_slot': 0x520, 'own_visible': True},
        }
        for idx in range(90):
            refs_ts[(0x1000 + idx, 'highlightBox')] = {'as3': 0x8000 + idx, 'own_visible': (idx % 2 == 0)}
            refs_ts[(0x1000 + idx, 'highlightBoxIgnored')] = {'as3': 0x9000 + idx, 'own_visible': (idx % 2 == 1)}
        fake_graph_c = Mock()
        fake_graph_c.nodes = {0x510: sml_node, 0x520: pool_node}
        fake_graph_c.menu = Mock()
        fake_graph_c.menu.children.side_effect = lambda node: pool_items if node['address'] == 0x520 else [sml_node]
        fake_graph_c.from_display.side_effect = lambda addr, _slot: {'as3': addr, 'own_visible': True}
        with patch('native.hubs.scaleform.hud.combat.read_ui_scheduler_components', return_value={'components': [0]}), \
             patch('native.hubs.scaleform.hud.combat._read_registered_resources_fast', return_value={'settled': True, 'manager': '0x10', 'resources': [{'resource': '0x101', 'node': '0x210'}]}), \
             patch('native.hubs.scaleform.hud.combat._read_resource_chain_fast', return_value={'root': '0x310', 'root_owner_slot': '0x311'}), \
             patch('native.hubs.scaleform.hud.combat.DiscoveryPacket', return_value=fake_graph_c), \
             patch('native.hubs.scaleform.memory._cached_class_name', side_effect=lambda _g, obj, _c: cls_map.get(obj['as3'], '')), \
             patch('native.hubs.scaleform.hud.combat._cached_class_name', side_effect=lambda _g, obj, _c: cls_map.get(obj['as3'], '')), \
             patch('native.hubs.scaleform.hud.combat._read_reference_fast', side_effect=lambda _g, obj, fld, _c, **_kw: refs_ts.get((obj['as3'], fld))), \
             patch('native.hubs.scaleform.hud.combat._finish_packet', return_value={'validated': True, 'identity_and_file_verified_at_end': True}):
            combat_snap = read_combat_hud(_FakeSession(), _FakeSession.game)
        self.assertEqual(combat_snap.target_sights.mining_marker_count, 90)
        self.assertEqual(combat_snap.target_sights.mining_marker_highlighted_count, 45)
        self.assertEqual(combat_snap.target_sights.mining_marker_ignored_count, 45)
        json.dumps(combat_snap.to_record(), allow_nan=False)

    def test_format_mining_telemetry_rejects_bool_nan_and_whitespace_extraction(self) -> None:
        bool_snap = HudTelemetrySnapshot(mining_active=True, mining_progress=True)  # type: ignore[arg-type]
        nan_fallback = HudTelemetrySnapshot(
            mining_active=True,
            mining_progress=0.5,
            mining_minigame_progress=float('nan'),
        )
        ws_extract = HudTelemetrySnapshot(
            mining_active=True,
            mining_extraction_succeeded=True,
            mining_extraction_text='   ',
        )
        with use_language('en'):
            self.assertEqual(format_mining_telemetry(bool_snap), 'Mining telemetry active')
            self.assertEqual(format_mining_telemetry(nan_fallback), 'Progress 50%')
            self.assertEqual(format_mining_telemetry(ws_extract), 'Extraction succeeded')
        with use_language('ko'):
            self.assertEqual(format_mining_telemetry(bool_snap), '채굴 정보 활성')
            self.assertEqual(format_mining_telemetry(nan_fallback), '진행률 50%')
            self.assertEqual(format_mining_telemetry(ws_extract), '추출 성공')


if __name__ == '__main__':
    unittest.main()
