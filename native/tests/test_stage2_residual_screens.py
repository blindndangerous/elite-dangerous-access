"""Offline unit tests for PR-6 Stage 2 residual screens, StationContactApp extensions, and social HUD overlays."""
from __future__ import annotations

from types import SimpleNamespace
import unittest
from unittest.mock import patch

from elite_access.i18n import use_language
from native.hubs.scaleform.constants import BUILD_ID
from native.hubs.scaleform.focus_extract import _extract_focused_node_hit
from native.hubs.scaleform.focus_format import format_ui_focus
from native.hubs.scaleform.focus_walk import _walk_focus_tree
from native.hubs.scaleform.hud.social_overlays import (
    WingPanelSnapshot,
    format_text_display_summary,
    format_voice_chat_summary,
    format_wing_panel_summary,
    read_social_overlays_hud,
    read_text_display_from_graph,
    read_voice_chat_from_graph,
    read_wing_panel_from_graph,
)
from native.hubs.scaleform.labels import NON_UI_HUD_APPS, ROOT_PRIORITY
from native.hubs.scaleform.models import UIFocusSnapshot, UISessionCache
from native.hubs.scaleform.root_select import _select_active_root


class _FakeMenu:
    def __init__(
        self,
        children_map: dict[int, tuple[dict, ...]],
        texts_map: dict[int, str],
        *,
        require_path: bool = False,
    ) -> None:
        self._children = children_map
        self._texts = texts_map
        self._require_path = require_path

    def children(self, node: dict) -> tuple[dict, ...]:
        kids = self._children.get(node['address'], ())
        if not self._require_path:
            return kids
        base_path = node['path']
        return tuple({**ch, 'path': [*base_path, ch['address']]} for ch in kids)

    def text(self, node: dict) -> str:
        return self._texts[node['address']]


class _FakeGraph:
    def __init__(
        self,
        nodes: dict[int, dict],
        as3_map: dict[int, dict],
        children_map: dict[int, tuple[dict, ...]],
        texts_map: dict[int, str],
        refs_map: dict[tuple[int, str], dict] | None = None,
        *,
        require_path: bool = False,
    ) -> None:
        self.nodes = nodes
        self._as3 = as3_map
        self._refs = refs_map or {}
        self.menu = _FakeMenu(children_map, texts_map, require_path=require_path)

    def from_display(self, addr: int, slot: int) -> dict:
        if addr not in self._as3:
            raise ValueError('no_as3')
        return self._as3[addr]

    def class_name(self, obj: dict) -> str:
        return obj['class']

    def value(self, obj: dict, name: str, kind: str):
        if kind not in {'boolean', 'int32', 'uint32', 'number', 'string_node', 'reference_wrapper'}:
            raise KeyError(kind)
        if name not in obj.get('values', {}):
            raise ValueError('missing')
        return obj['values'][name]

    def reference(self, obj: dict, name: str, *, text: bool = False) -> dict:
        ref = self._refs.get((obj['as3'], name))
        if ref is None:
            raise ValueError('missing_ref')
        return ref


def _n(addr: int, name: str | None = None, *, kind: str = 'container', visible: bool = True) -> dict:
    return {'address': addr, 'owner_slot': addr, 'name': name, 'kind': kind, 'own_visible': visible}


def _o(
    addr: int,
    cls: str,
    *,
    values: dict | None = None,
    visible: bool = True,
    text: str | None = None,
) -> dict:
    item = {
        'as3': addr + 0x10000,
        'traits': addr & 0xFFF,
        'owner_slot': addr,
        'display': addr,
        'class': cls,
        'own_visible': visible,
        'values': dict(values or {}),
    }
    if text is not None:
        item['text'] = text
    return item


def _to_snapshot(root_class: str, hit: dict) -> UIFocusSnapshot:
    return UIFocusSnapshot(
        screen_kind=ROOT_PRIORITY[root_class][1],
        root_class=root_class,
        screen_label=ROOT_PRIORITY[root_class][2],
        section_name=hit['section_name'],
        section_label=hit['section_label'],
        popup_label=hit['popup_label'],
        control_name=hit['control_name'],
        control_class=hit['control_class'],
        texts=hit['texts'],
        description=hit['description'],
        focused_index=hit['focused_index'],
        enabled=hit['enabled'],
        toggled=hit['toggled'],
        expanded=hit['expanded'],
        is_text_input=hit['is_text_input'],
        input_value=hit['input_value'],
        is_editing=hit['is_editing'],
        is_wait_state=hit['is_wait_state'],
        validated=True,
        elapsed_ms=2,
        request_count=4,
    )


class StationContactResidualTests(unittest.TestCase):
    def test_interstellar_factors_transaction_centre_layout_and_confirmation(self) -> None:
        bp_n = _n(10, 'basicPanel')
        tc_n = _n(20, 'transactionCentre')
        cc_n = _n(30, 'confirmationContainer')
        cd_n = _n(31, 'confirmationDisplay')
        btn_n = _n(40, 'payBountyBtn')
        btn_lbl = _n(41, 'label', kind='text')

        bp_o = _o(10, 'stationservices.components::BasicPanel')
        tc_o = _o(20, 'stationservices.components.layouts::TransactionCentreLayout')
        cc_o = _o(30, 'stationservices.components.ItemRenderers::ConfirmationContainer')
        cd_o = _o(31, 'stationservices.components.ItemRenderers::ConfirmationDataDisplay')
        btn_o = _o(40, 'stationservices.components::BaseConfirmationButton', values={
            '_enabled': True,
            '_locked': False,
            '_confirmationString': 'Pay Bounty 12,500 CR',
        })
        cd_title = _o(131, 'core.components::Label', text='Clear Local Bounties (25% Fee)')
        hdr_o = _o(110, 'stationservices.components::AbstractPanelHeader')

        nodes = {n['address']: n for n in (bp_n, tc_n, cc_n, cd_n, btn_n, btn_lbl)}
        as3_map = {10: bp_o, 20: tc_o, 30: cc_o, 31: cd_o, 40: btn_o}
        children_map = {
            10: (tc_n,),
            20: (cc_n,),
            30: (cd_n,),
            31: (btn_n,),
            40: (btn_lbl,),
        }
        texts_map = {41: 'Pay All Bounties'}
        refs_map = {
            (bp_o['as3'], 'header'): hdr_o,
            (hdr_o['as3'], 'titleField'): _o(111, 'core.components::Label', text='Interstellar Factors'),
            (hdr_o['as3'], 'subtitleField'): _o(112, 'core.components::Label', text='Legal Services'),
            (tc_o['as3'], 'confirmationContainer'): cc_o,
            (cc_o['as3'], 'confirmationDisplay'): cd_o,
            (cd_o['as3'], 'titleField'): cd_title,
        }
        graph = _FakeGraph(nodes, as3_map, children_map, texts_map, refs_map)
        ancestors = (
            (bp_n, 'stationservices.components::BasicPanel'),
            (tc_n, 'stationservices.components.layouts::TransactionCentreLayout'),
            (cc_n, 'stationservices.components.ItemRenderers::ConfirmationContainer'),
            (cd_n, 'stationservices.components.ItemRenderers::ConfirmationDataDisplay'),
        )
        for lang in ('ko', 'en'):
            with self.subTest(lang=lang), use_language(lang):
                as3_map[40] = btn_o
                children_map[40] = (btn_lbl,)
                hit = _extract_focused_node_hit(
                    graph, btn_n, btn_o, 'stationservices.components::BaseConfirmationButton',
                    cache=UISessionCache(), root_class='StationContactApp', ancestors=ancestors,
                )
                assert hit is not None
                self.assertEqual(hit['section_label'], 'Interstellar Factors, Legal Services')
                self.assertEqual(hit['texts'], ('Pay All Bounties',))
                self.assertIn('Clear Local Bounties (25% Fee)', hit['description'] or '')

                # Locked button fallback when label text is absent
                btn_locked = _o(40, 'stationservices.components::BaseConfirmationButton', values={
                    '_enabled': False,
                    '_locked': True,
                    '_confirmationString': 'Pay Fines',
                })
                as3_map[40] = btn_locked
                children_map[40] = ()
                hit_locked = _extract_focused_node_hit(
                    graph, btn_n, btn_locked, 'stationservices.components::BaseConfirmationButton',
                    cache=UISessionCache(), root_class='StationContactApp', ancestors=ancestors,
                )
                assert hit_locked is not None
                self.assertIn('Pay Fines', hit_locked['texts'])
                self.assertIn('잠김' if lang == 'ko' else 'Locked', hit_locked['texts'])
                as3_map[40] = btn_o
                children_map[40] = (btn_lbl,)

    def test_material_trader_refinery_panel_option_button_and_popup(self) -> None:
        rcp_n = _n(10, 'refineryPanel')
        tab_n = _n(11, 'catTab')
        ex_n = _n(20, 'exchangePanel')
        opt_n = _n(30, 'option0')
        pop_n = _n(40, 'refineryPopup')
        deliv_n = _n(41, 'deliverButton')
        deliv_lbl = _n(42, 'label', kind='text')

        rcp_o = _o(10, 'stationservices.components.layouts::RefineryContactPanel')
        tab_o = _o(11, 'stationservices.components.ItemRenderers::CategoryTabButton', values={'_enabled': True})
        ex_o = _o(20, 'stationservices.components.layouts::RefineryContactExchangeMaterialsPanel')
        opt_o = _o(30, 'stationservices.components.refinery::RefineryOptionButton', values={
            '_enabled': True,
            '_inputName': 'Iron',
            '_inputAmount': '18',
            '_inputRatio': '6',
            '_outputRatio': '1',
            '_outputAmount': '3',
            '_outputName': 'Nickel',
        })
        pop_o = _o(40, 'stationservices.components.refinery::RefineryPopup')
        deliv_o = _o(41, 'core.components::Button', values={'_enabled': True})
        tip_o = _o(111, 'stationservices.components::ButtonToolTip')

        nodes = {n['address']: n for n in (rcp_n, tab_n, ex_n, opt_n, pop_n, deliv_n, deliv_lbl)}
        as3_map = {10: rcp_o, 11: tab_o, 20: ex_o, 30: opt_o, 40: pop_o, 41: deliv_o}
        children_map = {10: (tab_n, ex_n, pop_n), 20: (opt_n,), 40: (deliv_n,), 41: (deliv_lbl,)}
        texts_map = {42: 'Exchange'}
        refs_map = {
            (rcp_o['as3'], 'tabToolTip'): tip_o,
            (tip_o['as3'], 'titleContainer'): _o(112, 'core.components::Label', text='Raw Materials'),
            (pop_o['as3'], 'inputCategoryLabel'): _o(141, 'core.components::Label', text='Grade 1'),
            (pop_o['as3'], 'inputItemLabel'): _o(142, 'core.components::Label', text='Iron'),
            (pop_o['as3'], 'outputCategoryLabel'): _o(143, 'core.components::Label', text='Grade 2'),
            (pop_o['as3'], 'outputItemLabel'): _o(144, 'core.components::Label', text='Nickel'),
            (pop_o['as3'], 'inputRatio'): _o(145, 'core.components::Label', text='6'),
            (pop_o['as3'], 'outputRatio'): _o(146, 'core.components::Label', text='1'),
            (pop_o['as3'], 'outputAmount'): _o(147, 'core.components::Label', text='3'),
            (pop_o['as3'], 'capacityLabel'): _o(148, 'core.components::Label', text='Capacity 150'),
            (pop_o['as3'], 'cargoLabel'): _o(149, 'core.components::Label', text='In Inventory 45'),
        }
        graph = _FakeGraph(nodes, as3_map, children_map, texts_map, refs_map)

        for lang, exp_ratio, exp_out in (
            ('ko', '교환 비율 6:1', '획득 수량 3'),
            ('en', 'Ratio 6:1', 'Output 3'),
        ):
            with self.subTest(lang=lang), use_language(lang):
                tab_hit = _extract_focused_node_hit(
                    graph, tab_n, tab_o, 'stationservices.components.ItemRenderers::CategoryTabButton',
                    cache=UISessionCache(), root_class='StationContactApp',
                    ancestors=((rcp_n, 'stationservices.components.layouts::RefineryContactPanel'),),
                )
                assert tab_hit is not None
                self.assertEqual(tab_hit['texts'], ('Raw Materials',))

                opt_hit = _extract_focused_node_hit(
                    graph, opt_n, opt_o, 'stationservices.components.refinery::RefineryOptionButton',
                    cache=UISessionCache(), root_class='StationContactApp',
                    ancestors=(
                        (rcp_n, 'stationservices.components.layouts::RefineryContactPanel'),
                        (ex_n, 'stationservices.components.layouts::RefineryContactExchangeMaterialsPanel'),
                    ),
                )
                assert opt_hit is not None
                self.assertEqual(opt_hit['texts'], ('Iron (18) -> Nickel (3)',))
                self.assertIn(exp_ratio, opt_hit['description'] or '')

                pop_hit = _extract_focused_node_hit(
                    graph, deliv_n, deliv_o, 'core.components::Button',
                    cache=UISessionCache(), root_class='StationContactApp',
                    ancestors=(
                        (rcp_n, 'stationservices.components.layouts::RefineryContactPanel'),
                        (pop_n, 'stationservices.components.refinery::RefineryPopup'),
                    ),
                )
                assert pop_hit is not None
                self.assertEqual(pop_hit['texts'], ('Exchange',))
                desc = pop_hit['description'] or ''
                self.assertIn('Iron (Grade 1) -> Nickel (Grade 2)', desc)
                self.assertIn(exp_ratio, desc)
                self.assertIn(exp_out, desc)
                self.assertIn('Capacity 150', desc)
                self.assertIn('In Inventory 45', desc)


class Stage2ResidualInteractiveScreensTests(unittest.TestCase):
    def test_squadrons2_app_wait_applications_leaderboard_and_popups(self) -> None:
        content_n = _n(10, 'content')
        wait_n = _n(15, 'waitPopup')
        am_n = _n(20, 'appMgmt')
        app_btn_n = _n(21, 'applicant0')
        app_tab_n = _n(22, 'appTab')
        approve_n = _n(23, 'approveButton')
        approve_lbl = _n(24, 'label', kind='text')
        lb_n = _n(30, 'leaderboardPanel')
        lb_btn_n = _n(31, 'lbBtn')
        apps_pop_n = _n(40, 'applicationsPopup')
        inc_btn_n = _n(41, 'incomingApplicationsButton')
        inc_lbl = _n(42, 'label', kind='text')

        content_o = _o(10, 'components::Content')
        wait_o = _o(15, 'components::WaitPopup')
        am_o = _o(20, 'components.panels::ApplicationManagementPanel')
        app_btn_o = _o(21, 'squadrons.components::ApplicantManagementButton', values={
            '_enabled': True, '_commanderName': 'CMDR Vega', '_timeStatus': '2h ago',
        })
        app_tab_o = _o(22, 'components::ApplicationTab')
        approve_o = _o(23, 'core.components::Button', values={'_enabled': True})
        lb_o = _o(30, 'components.panels::SquadronLeaderboardPanel')
        lb_btn_o = _o(31, 'squadrons.components::LeaderboardOtherOptionButton', values={
            '_enabled': True, '_leaderboardButtonName': 'Combat Season 9',
        })
        apps_pop_o = _o(40, 'components::ApplicationsHomePopup', values={
            '_incomingCount': 3, '_outgoingCount': 1,
        })
        inc_btn_o = _o(41, 'core.components::Button', values={'_enabled': True})

        hdr_o = _o(120, 'components::Header')
        lb_tab_o = _o(130, 'components::LeaderboardTab')

        nodes = {
            n['address']: n for n in (
                content_n, wait_n, am_n, app_btn_n, app_tab_n, approve_n, approve_lbl,
                lb_n, lb_btn_n, apps_pop_n, inc_btn_n, inc_lbl,
            )
        }
        as3_map = {
            10: content_o, 15: wait_o, 20: am_o, 21: app_btn_o, 22: app_tab_o, 23: approve_o,
            30: lb_o, 31: lb_btn_o, 40: apps_pop_o, 41: inc_btn_o,
        }
        children_map = {
            10: (wait_n, am_n, lb_n, apps_pop_n),
            20: (app_btn_n, app_tab_n),
            22: (approve_n,),
            23: (approve_lbl,),
            30: (lb_btn_n,),
            40: (inc_btn_n,),
            41: (inc_lbl,),
        }
        texts_map = {24: 'Approve', 42: 'Incoming Applications'}
        refs_map = {
            (wait_o['as3'], 'loadingLabel'): _o(115, 'core.components::Label', text='Loading squadron data'),
            (am_o['as3'], 'header'): hdr_o,
            (hdr_o['as3'], 'titleLabel'): _o(121, 'core.components::Label', text='Applications'),
            (hdr_o['as3'], 'squadronNameLabel'): _o(122, 'core.components::Label', text='CANONN'),
            (am_o['as3'], 'applicantNameTitle'): _o(123, 'core.components::Label', text='CMDR Vega'),
            (am_o['as3'], 'onlineStatus'): _o(124, 'core.components::Label', text='Online'),
            (app_tab_o['as3'], 'applicationDescription'): _o(125, 'core.components::TextArea', text='Explorer applying for expedition.'),
            (lb_o['as3'], 'header'): hdr_o,
            (lb_o['as3'], 'leaderboardInfoTab'): lb_tab_o,
            (lb_tab_o['as3'], 'tabName'): _o(131, 'core.components::Label', text='Exploration'),
            (lb_tab_o['as3'], 'subLabel'): _o(132, 'core.components::Label', text='Rank #4'),
            (apps_pop_o['as3'], 'incomingLabel'): _o(141, 'core.components::Label', text='Squadron Applications'),
        }
        graph = _FakeGraph(nodes, as3_map, children_map, texts_map, refs_map)

        with use_language('en'):
            wait_hit = _extract_focused_node_hit(
                graph, wait_n, wait_o, 'components::WaitPopup',
                cache=UISessionCache(), root_class='Squadrons2App',
                ancestors=((content_n, 'components::Content'),),
            )
            assert wait_hit is not None
            self.assertTrue(wait_hit['is_wait_state'])
            self.assertIn('Loading squadron data', wait_hit['texts'])

            btn_hit = _extract_focused_node_hit(
                graph, app_btn_n, app_btn_o, 'squadrons.components::ApplicantManagementButton',
                cache=UISessionCache(), root_class='Squadrons2App',
                ancestors=((content_n, 'components::Content'), (am_n, 'components.panels::ApplicationManagementPanel')),
            )
            assert btn_hit is not None
            self.assertEqual(btn_hit['section_label'], 'Applications, CANONN')
            self.assertEqual(btn_hit['texts'], ('CMDR Vega',))
            self.assertIn('2h ago', btn_hit['description'] or '')

            approve_hit = _extract_focused_node_hit(
                graph, approve_n, approve_o, 'core.components::Button',
                cache=UISessionCache(), root_class='Squadrons2App',
                ancestors=(
                    (content_n, 'components::Content'),
                    (am_n, 'components.panels::ApplicationManagementPanel'),
                    (app_tab_n, 'components::ApplicationTab'),
                ),
            )
            assert approve_hit is not None
            self.assertIn('Explorer applying for expedition.', approve_hit['description'] or '')

            lb_hit = _extract_focused_node_hit(
                graph, lb_btn_n, lb_btn_o, 'squadrons.components::LeaderboardOtherOptionButton',
                cache=UISessionCache(), root_class='Squadrons2App',
                ancestors=((content_n, 'components::Content'), (lb_n, 'components.panels::SquadronLeaderboardPanel')),
            )
            assert lb_hit is not None
            self.assertEqual(lb_hit['texts'], ('Combat Season 9',))
            self.assertIn('Rank #4', lb_hit['description'] or '')

            pop_hit = _extract_focused_node_hit(
                graph, inc_btn_n, inc_btn_o, 'core.components::Button',
                cache=UISessionCache(), root_class='Squadrons2App',
                ancestors=((content_n, 'components::Content'), (apps_pop_n, 'components::ApplicationsHomePopup')),
            )
            assert pop_hit is not None
            self.assertEqual(pop_hit['popup_label'], 'Squadron Applications')
            self.assertIn('Incoming 3', pop_hit['description'] or '')
            self.assertIn('Outgoing 1', pop_hit['description'] or '')

        with use_language('ko'):
            pop_hit_ko = _extract_focused_node_hit(
                graph, inc_btn_n, inc_btn_o, 'core.components::Button',
                cache=UISessionCache(), root_class='Squadrons2App',
                ancestors=((content_n, 'components::Content'), (apps_pop_n, 'components::ApplicationsHomePopup')),
            )
            assert pop_hit_ko is not None
            self.assertIn('받은 지원서 3건', pop_hit_ko['description'] or '')

    def test_commander_log_app_engineers_details_and_help_popup(self) -> None:
        content_n = _n(10, 'content')
        eng_n = _n(20, 'engineers')
        kl_n = _n(30, 'knownEngineersList')
        item_n = _n(31, 'engItem0')
        item_lbl = _n(32, 'label', kind='text')
        det_n = _n(40, 'engineerDetails')
        help_n = _n(50, 'help')
        help_exit_n = _n(51, 'exitButton')
        help_exit_lbl = _n(52, 'label', kind='text')

        content_o = _o(10, 'components::Content')
        eng_o = _o(20, 'components::Engineers')
        kl_o = _o(30, 'components::KnownEngineersList')
        item_o = _o(31, 'components::KnownEngineersListItem', values={'_enabled': True})
        det_o = _o(40, 'components::EngineerDetails')
        help_o = _o(50, 'components::EngineerHelp')
        help_exit_o = _o(51, 'core.components::Button', values={'_enabled': True})

        nodes = {n['address']: n for n in (content_n, eng_n, kl_n, item_n, item_lbl, det_n, help_n, help_exit_n, help_exit_lbl)}
        as3_map = {10: content_o, 20: eng_o, 30: kl_o, 31: item_o, 40: det_o, 50: help_o, 51: help_exit_o}
        children_map = {10: (eng_n,), 20: (kl_n, det_n, help_n), 30: (item_n,), 31: (item_lbl,), 50: (help_exit_n,), 51: (help_exit_lbl,)}
        texts_map = {32: 'Felicity Farseer', 52: 'Close'}
        refs_map = {
            (eng_o['as3'], 'engineerDetails'): det_o,
            (det_o['as3'], 'engineerName'): _o(141, 'core.components::Label', text='Felicity Farseer'),
            (det_o['as3'], 'specialisations'): _o(142, 'core.components::Label', text='Frame Shift Drive, Thrusters'),
            (det_o['as3'], 'homeworldName'): _o(143, 'core.components::Label', text='Deciat'),
            (det_o['as3'], 'allegianceName'): _o(144, 'core.components::Label', text='Independent'),
            (help_o['as3'], 'heading'): _o(151, 'core.components::Label', text='Engineers Overview'),
            (help_o['as3'], 'introText'): _o(152, 'core.components::TextArea', text='Invite engineers by meeting prerequisites.'),
        }
        graph = _FakeGraph(nodes, as3_map, children_map, texts_map, refs_map)

        for lang, exp_sec in (('ko', '알려진 엔지니어'), ('en', 'Known Engineers')):
            with self.subTest(lang=lang), use_language(lang):
                hit = _extract_focused_node_hit(
                    graph, item_n, item_o, 'components::KnownEngineersListItem',
                    cache=UISessionCache(), root_class='CommanderLogApp',
                    ancestors=((content_n, 'components::Content'), (eng_n, 'components::Engineers'), (kl_n, 'components::KnownEngineersList')),
                )
                assert hit is not None
                self.assertEqual(hit['section_label'], exp_sec)
                self.assertEqual(hit['texts'], ('Felicity Farseer',))
                self.assertIn('Frame Shift Drive, Thrusters', hit['description'] or '')
                self.assertIn('Deciat', hit['description'] or '')

                help_hit = _extract_focused_node_hit(
                    graph, help_exit_n, help_exit_o, 'core.components::Button',
                    cache=UISessionCache(), root_class='CommanderLogApp',
                    ancestors=((content_n, 'components::Content'), (eng_n, 'components::Engineers'), (help_n, 'components::EngineerHelp')),
                )
                assert help_hit is not None
                self.assertEqual(help_hit['popup_label'], 'Engineers Overview')
                self.assertIn('Invite engineers by meeting prerequisites.', help_hit['description'] or '')

        # Stale guard: different engineer in details panel must not attach to focused list item
        refs_map[(det_o['as3'], 'engineerName')] = _o(141, 'core.components::Label', text='Elvira Martuuk')
        with use_language('en'):
            stale_hit = _extract_focused_node_hit(
                graph, item_n, item_o, 'components::KnownEngineersListItem',
                cache=UISessionCache(), root_class='CommanderLogApp',
                ancestors=((content_n, 'components::Content'), (eng_n, 'components::Engineers'), (kl_n, 'components::KnownEngineersList')),
            )
            assert stale_hit is not None
            self.assertIsNone(stale_hit['description'])

    def test_session_report_app_stats_rewards_and_popup(self) -> None:
        content_n = _n(10, 'content')
        sr_n = _n(20, 'sessionReport')
        menu_n = _n(30, 'buttonMenu')
        claim_btn_n = _n(31, 'claimBtn')
        claim_lbl = _n(32, 'label', kind='text')
        pop_n = _n(40, 'popup')
        pop_ok_n = _n(41, 'confirmButton')
        pop_ok_lbl = _n(42, 'label', kind='text')

        content_o = _o(10, 'components::Content')
        sr_o = _o(20, 'components::SessionReport')
        menu_o = _o(30, 'core.components::VMenu')
        claim_btn_o = _o(31, 'core.components::Button', values={'_enabled': True})
        pop_o = _o(40, 'components::SessionPopup')
        pop_ok_o = _o(41, 'core.components::Button', values={'_enabled': True})
        dp_o = _o(140, 'core.components::VBox')
        dp_n = _n(140, 'datapane')
        dp_row_lbl = _n(141, 'label', kind='text')
        dp_row_val = _n(142, 'value', kind='text')

        nodes = {n['address']: n for n in (content_n, sr_n, menu_n, claim_btn_n, claim_lbl, pop_n, pop_ok_n, pop_ok_lbl, dp_n, dp_row_lbl, dp_row_val)}
        as3_map = {10: content_o, 20: sr_o, 30: menu_o, 31: claim_btn_o, 40: pop_o, 41: pop_ok_o, 140: dp_o}
        children_map = {
            10: (sr_n,),
            20: (menu_n, pop_n),
            30: (claim_btn_n,),
            31: (claim_lbl,),
            40: (pop_ok_n, dp_n),
            41: (pop_ok_lbl,),
            140: (dp_row_lbl, dp_row_val),
        }
        texts_map = {32: 'Continue', 42: 'Confirm', 141: 'Bounties Earned', 142: '450,000 CR'}
        refs_map = {
            (sr_o['as3'], 'sessionHeading'): _o(121, 'core.components::Label', text='Combat Session Complete'),
            (sr_o['as3'], 'claimedRejectedLabel'): _o(122, 'core.components::Label', text='Rewards Claimed'),
            (pop_o['as3'], 'headingLabel'): _o(143, 'core.components::Label', text='Confirm Payout'),
            (pop_o['as3'], 'datapane'): dp_o,
        }
        graph = _FakeGraph(nodes, as3_map, children_map, texts_map, refs_map)

        with use_language('en'):
            btn_hit = _extract_focused_node_hit(
                graph, claim_btn_n, claim_btn_o, 'core.components::Button',
                cache=UISessionCache(), root_class='SessionReportApp',
                ancestors=((content_n, 'components::Content'), (sr_n, 'components::SessionReport'), (menu_n, 'core.components::VMenu')),
            )
            assert btn_hit is not None
            self.assertEqual(btn_hit['section_label'], 'Combat Session Complete')
            self.assertEqual(btn_hit['texts'], ('Continue',))
            self.assertIn('Rewards Claimed', btn_hit['description'] or '')

            pop_hit = _extract_focused_node_hit(
                graph, pop_ok_n, pop_ok_o, 'core.components::Button',
                cache=UISessionCache(), root_class='SessionReportApp',
                ancestors=((content_n, 'components::Content'), (sr_n, 'components::SessionReport'), (pop_n, 'components::SessionPopup')),
            )
            assert pop_hit is not None
            self.assertEqual(pop_hit['popup_label'], 'Confirm Payout')
            self.assertIn('Bounties Earned: 450,000 CR', pop_hit['description'] or '')

    def test_chat_window2_app_channel_unread_popup_and_text_entry(self) -> None:
        content_n = _n(10, 'content')
        tcp_n = _n(20, 'textChatPanel')
        ch_btn_n = _n(21, 'channel0')
        cw_n = _n(30, 'chatWindow')
        te_n = _n(31, 'textEntry')
        te_tf = _n(32, '_inputField', kind='text')
        ls_n = _n(33, 'logStack')
        cmp_n = _n(40, 'popup')
        blk_btn_n = _n(41, 'blockBtn')
        blk_lbl = _n(42, 'label', kind='text')

        content_o = _o(10, 'components::Content')
        tcp_o = _o(20, 'components::TextChatPanel')
        ch_btn_o = _o(21, 'components.ItemRenderers::ChannelButton', values={
            '_enabled': True,
            '_isCurrentChannel': True,
        })
        cw_o = _o(30, 'components::CommsChatWindow')
        te_o = _o(31, 'components::TextEntry', values={'_infocus': True, '_editing': True})
        ls_o = _o(33, 'components::LogStack', values={'_numUnreadMessages': 2})
        cmp_o = _o(40, 'components::ChatMessagePopup')
        blk_btn_o = _o(41, 'core.components::Button', values={'_enabled': True})

        nodes = {n['address']: n for n in (content_n, tcp_n, ch_btn_n, cw_n, te_n, te_tf, ls_n, cmp_n, blk_btn_n, blk_lbl)}
        as3_map = {10: content_o, 20: tcp_o, 21: ch_btn_o, 30: cw_o, 31: te_o, 33: ls_o, 40: cmp_o, 41: blk_btn_o}
        children_map = {10: (tcp_n,), 20: (ch_btn_n, cw_n, cmp_n), 30: (te_n, ls_n), 31: (te_tf,), 40: (blk_btn_n,), 41: (blk_lbl,)}
        texts_map = {32: 'o7 CMDR', 42: 'Block'}
        refs_map = {
            (tcp_o['as3'], 'currentChannel'): _o(120, 'core.components::Label', text='System'),
            (tcp_o['as3'], 'chatWindow'): cw_o,
            (cw_o['as3'], 'logStack'): ls_o,
            (ch_btn_o['as3'], 'labelField'): _o(121, 'core.components::Label', text='Wing'),
            (ch_btn_o['as3'], 'notification'): _o(122, 'core.components::Label', text='3'),
            (cmp_o['as3'], 'commanderName'): _o(141, 'core.components::Label', text='CMDR Jameson'),
        }
        graph = _FakeGraph(nodes, as3_map, children_map, texts_map, refs_map)

        for lang, exp_unread_btn, exp_unread_log in (
            ('ko', '새 메시지 3', '읽지 않은 메시지 2개'),
            ('en', 'Unread 3', '2 unread messages'),
        ):
            with self.subTest(lang=lang), use_language(lang):
                ch_hit = _extract_focused_node_hit(
                    graph, ch_btn_n, ch_btn_o, 'components.ItemRenderers::ChannelButton',
                    cache=UISessionCache(), root_class='ChatWindow2App',
                    ancestors=((content_n, 'components::Content'), (tcp_n, 'components::TextChatPanel')),
                )
                assert ch_hit is not None
                self.assertEqual(ch_hit['section_label'], 'System')
                self.assertEqual(ch_hit['texts'], ('Wing',))
                self.assertTrue(ch_hit['toggled'])
                self.assertIn(exp_unread_btn, ch_hit['description'] or '')
                self.assertIn(exp_unread_log, ch_hit['description'] or '')
                spoken = format_ui_focus(_to_snapshot('ChatWindow2App', ch_hit))
                self.assertIn('Wing', spoken)

                te_hit = _extract_focused_node_hit(
                    graph, te_n, te_o, 'components::TextEntry',
                    cache=UISessionCache(), root_class='ChatWindow2App',
                    ancestors=((content_n, 'components::Content'), (tcp_n, 'components::TextChatPanel'), (cw_n, 'components::CommsChatWindow')),
                )
                assert te_hit is not None
                self.assertTrue(te_hit['is_text_input'])
                self.assertEqual(te_hit['input_value'], 'o7 CMDR')
                self.assertEqual(te_hit['section_label'], 'System')

                pop_hit = _extract_focused_node_hit(
                    graph, blk_btn_n, blk_btn_o, 'core.components::Button',
                    cache=UISessionCache(), root_class='ChatWindow2App',
                    ancestors=((content_n, 'components::Content'), (tcp_n, 'components::TextChatPanel'), (cmp_n, 'components::ChatMessagePopup')),
                )
                assert pop_hit is not None
                self.assertEqual(pop_hit['popup_label'], 'CMDR Jameson')


class Stage2SocialOverlaysAndNonFocusTests(unittest.TestCase):
    def test_social_overlays_stay_in_non_ui_hud_apps_and_never_steal_focus(self) -> None:
        for app_cls in ('CockpitWingPanelApp', 'VoiceChatPanelApp', 'TextDisplayApp'):
            self.assertIn(app_cls, NON_UI_HUD_APPS)
            self.assertNotIn(app_cls, ROOT_PRIORITY)

        res_info = {
            0x1000: ('CockpitWingPanelApp', True, False),
            0x2000: ('VoiceChatPanelApp', True, False),
            0x3000: ('TextDisplayApp', True, False),
        }

        def _fake_registry(*args, **kwargs):
            return {'components': [{'manager': '0x5000', 'manager_owner_slot': '0x5010', 'component': '0x5100'}]}

        def _fake_resources(io, base, comp):
            return {
                'manager': '0x5000',
                'settled': True,
                'resources': [
                    {'resource': hex(r), 'node': hex(0x6000 + i * 0x20), 'target_mask_set': True}
                    for i, r in enumerate(res_info)
                ],
            }

        def _fake_chain(io, base, res, slot, mgr):
            return {'root': hex(res + 0x100), 'root_owner_slot': hex(res + 0x110)}

        class _FakeDP:
            def __init__(self, io, base):
                self.nodes = {}

            def from_display(self, root_addr, slot):
                res = root_addr - 0x100
                cls, is_open, is_closing = res_info[res]
                return {
                    'as3': res + 0x200,
                    'traits': res,
                    'owner_slot': slot,
                    'display': root_addr,
                    'class': cls,
                    'values': {'isOpen': is_open, 'isClosing': is_closing},
                }

            def class_name(self, item):
                return item['class']

            def value(self, item, name, kind):
                return item.get('values', {}).get(name)

            def reference(self, item, name, *, text=False):
                raise ValueError('no_ref')

        io = SimpleNamespace(read=None, module_read=None, phase='discovery')
        with patch('native.hubs.scaleform.root_select.read_ui_scheduler_components', side_effect=_fake_registry), \
             patch('native.hubs.scaleform.root_select._read_registered_resources_fast', side_effect=_fake_resources), \
             patch('native.hubs.scaleform.root_select._read_resource_chain_fast', side_effect=_fake_chain), \
             patch('native.hubs.scaleform.root_select.DiscoveryPacket', _FakeDP):
            selected = _select_active_root(io, 0x140000000, gui_focus=None, cache=None)
        self.assertIsNone(selected)

    def test_cockpit_wing_panel_reader_and_formatting(self) -> None:
        root_n = _n(10, 'root')
        content_n = _n(20, '_content')
        w0_n = _n(30, 'wing0')
        w1_n = _n(40, 'wing1', visible=False)
        nai_n = _n(31, 'nameAndIcon')
        ts_n = _n(32, 'targetSelection')
        int_n = _n(33, 'interdiction')
        win_n = _n(34, 'win')
        lose_n = _n(35, 'lose', visible=False)

        root_o = _o(10, 'CockpitWingPanelApp')
        content_o = _o(20, 'components::Content')
        w0_o = _o(30, 'components::WingStatus')
        w1_o = _o(40, 'components::WingStatus', visible=False)
        nai_o = _o(31, 'components::NameAndIcon')
        ts_o = _o(32, 'components::Target')
        int_o = _o(33, 'components::Interdiction')
        win_o = _o(34, 'flash.display::MovieClip')
        lose_o = _o(35, 'flash.display::MovieClip', visible=False)

        nodes = {n['address']: n for n in (root_n, content_n, w0_n, w1_n, nai_n, ts_n, int_n, win_n, lose_n)}
        as3_map = {10: root_o, 20: content_o, 30: w0_o, 40: w1_o, 31: nai_o, 32: ts_o, 33: int_o, 34: win_o, 35: lose_o}
        refs_map = {
            (root_o['as3'], '_content'): content_o,
            (content_o['as3'], 'wing0'): w0_o,
            (content_o['as3'], 'wing1'): w1_o,
            (content_o['as3'], 'leavingTimer'): _o(121, 'core.components::Label', text='00:08'),
            (w0_o['as3'], 'nameAndIcon'): nai_o,
            (nai_o['as3'], 'wingname'): _o(131, 'core.components::Label', text='CMDR Wingmate'),
            (w0_o['as3'], 'targetSelection'): ts_o,
            (ts_o['as3'], 'target'): _o(132, 'core.components::Label', text='Pirate Anaconda'),
            (w0_o['as3'], 'interdiction'): int_o,
            (int_o['as3'], 'win'): win_o,
            (int_o['as3'], 'lose'): lose_o,
        }
        graph = _FakeGraph(nodes, as3_map, {}, {}, refs_map)
        snap = read_wing_panel_from_graph(graph, root_o, root_n, UISessionCache())
        self.assertTrue(snap.visible)
        self.assertEqual(len(snap.members), 1)
        self.assertEqual(snap.members[0].commander_name, 'CMDR Wingmate')
        self.assertEqual(snap.members[0].target_name, 'Pirate Anaconda')
        self.assertTrue(snap.members[0].interdicting)
        self.assertFalse(snap.members[0].interdicted)
        self.assertEqual(snap.leaving_timer, '00:08')
        self.assertEqual(
            format_wing_panel_summary(snap, lang='ko'),
            'CMDR Wingmate (대상: Pirate Anaconda), 차단 시도 중, 이탈 00:08',
        )
        self.assertEqual(
            format_wing_panel_summary(snap, lang='en'),
            'CMDR Wingmate (target: Pirate Anaconda), interdicting, leaving 00:08',
        )

        # Leaving-timer-only wing panel formats cleanly even without active member slots
        leaving_only = WingPanelSnapshot(visible=True, members=(), leaving_timer='00:12')
        self.assertEqual(format_wing_panel_summary(leaving_only, lang='ko'), '윙 이탈 00:12')
        self.assertEqual(format_wing_panel_summary(leaving_only, lang='en'), 'Wing leaving 00:12')

        # Hidden root fails closed
        hidden_root = _n(10, 'root', visible=False)
        self.assertFalse(read_wing_panel_from_graph(graph, root_o, hidden_root, UISessionCache()).visible)

    def test_voice_chat_panel_reader_and_formatting(self) -> None:
        root_n = _n(10, 'root')
        content_n = _n(20, '_content')
        cp_n = _n(30, 'chatPanel')
        lc_n = _n(40, 'listContainer')
        m1_n = _n(41, 'item0')
        m2_n = _n(42, 'item1')

        root_o = _o(10, 'VoiceChatPanelApp')
        content_o = _o(20, 'components::Content')
        cp_o = _o(30, 'components::ChatPanel', values={'_numPlayers': 2})
        lc_o = _o(40, 'flash.display::MovieClip')
        m1_o = _o(41, 'components::ChatMemberItemRenderer')
        m2_o = _o(42, 'components::ChatMemberItemRenderer')

        nodes = {n['address']: n for n in (root_n, content_n, cp_n, lc_n, m1_n, m2_n)}
        as3_map = {10: root_o, 20: content_o, 30: cp_o, 40: lc_o, 41: m1_o, 42: m2_o}
        children_map = {10: (content_n,), 20: (cp_n,), 30: (lc_n,), 40: (m1_n, m2_n)}
        refs_map = {
            (root_o['as3'], '_content'): content_o,
            (content_o['as3'], 'chatPanel'): cp_o,
            (cp_o['as3'], 'listContainer'): lc_o,
            (m1_o['as3'], 'commanderNameLabel'): _o(141, 'core.components::Label', text='CMDR Alpha'),
            (m2_o['as3'], 'commanderNameLabel'): _o(142, 'core.components::Label', text='CMDR Bravo'),
        }
        graph = _FakeGraph(nodes, as3_map, children_map, {}, refs_map)
        snap = read_voice_chat_from_graph(graph, root_o, root_n, UISessionCache())
        self.assertTrue(snap.visible)
        self.assertEqual(snap.num_players, 2)
        self.assertEqual(snap.members, ('CMDR Alpha', 'CMDR Bravo'))
        self.assertEqual(format_voice_chat_summary(snap, lang='ko'), '음성 채팅: CMDR Alpha, CMDR Bravo')
        self.assertEqual(format_voice_chat_summary(snap, lang='en'), 'Voice chat: CMDR Alpha, CMDR Bravo')

    def test_text_display_app_reads_root_without_content_wrapper(self) -> None:
        root_n = _n(10, 'root')
        ta_n = _n(11, 'textArea0')
        tf_n = _n(12, 'textField', kind='text')
        root_o = _o(10, 'TextDisplayApp')
        ta_o = _o(11, 'core.components::TextArea')
        graph = _FakeGraph(
            {10: root_n, 11: ta_n, 12: tf_n},
            {10: root_o, 11: ta_o},
            {10: (ta_n,), 11: (tf_n,)},
            {12: 'System Link Active'},
        )
        snap = read_text_display_from_graph(graph, root_o, root_n, UISessionCache())
        self.assertTrue(snap.visible)
        self.assertEqual(snap.texts, ('System Link Active',))
        self.assertEqual(format_text_display_summary(snap), 'System Link Active')

        hidden_root = _n(10, 'root', visible=False)
        self.assertFalse(read_text_display_from_graph(graph, root_o, hidden_root, UISessionCache()).visible)


class Stage2ResidualRegressionTests(unittest.TestCase):
    def test_commander_log_stale_engineer_details_does_not_leak_on_missing_or_empty_name(self) -> None:
        content_n = _n(10, 'content')
        eng_n = _n(20, 'engineers')
        kl_n = _n(30, 'knownEngineersList')
        item_n = _n(31, 'engItem0')
        item_lbl = _n(32, 'label', kind='text')
        det_n = _n(40, 'engineerDetails')

        content_o = _o(10, 'components::Content')
        eng_o = _o(20, 'components::Engineers')
        kl_o = _o(30, 'components::KnownEngineersList')
        item_o = _o(31, 'components::KnownEngineersListItem', values={'_enabled': True})
        det_o = _o(40, 'components::EngineerDetails')

        nodes = {n['address']: n for n in (content_n, eng_n, kl_n, item_n, item_lbl, det_n)}
        as3_map = {10: content_o, 20: eng_o, 30: kl_o, 31: item_o, 40: det_o}
        children_map = {10: (eng_n,), 20: (kl_n, det_n), 30: (item_n,), 31: (item_lbl,)}
        texts_map = {32: 'Felicity Farseer'}
        refs_map = {
            (eng_o['as3'], 'engineerDetails'): det_o,
            (det_o['as3'], 'engineerName'): _o(141, 'core.components::Label', text='$Engineer_Name;'),
            (det_o['as3'], 'specialisations'): _o(142, 'core.components::Label', text='Plasma Accelerator'),
            (det_o['as3'], 'homeworldName'): _o(143, 'core.components::Label', text='Kuk'),
        }
        graph = _FakeGraph(nodes, as3_map, children_map, texts_map, refs_map)
        anc = (
            (content_n, 'components::Content'),
            (eng_n, 'components::Engineers'),
            (kl_n, 'components::KnownEngineersList'),
        )
        with use_language('en'):
            hit_missing_name = _extract_focused_node_hit(
                graph, item_n, item_o, 'components::KnownEngineersListItem',
                cache=UISessionCache(), root_class='CommanderLogApp', ancestors=anc,
            )
            assert hit_missing_name is not None
            self.assertIsNone(hit_missing_name['description'])

            texts_map[32] = '$Engineer_Unknown;'
            refs_map[(det_o['as3'], 'engineerName')] = _o(141, 'core.components::Label', text='Elvira Martuuk')
            hit_empty_focus = _extract_focused_node_hit(
                graph, item_n, item_o, 'components::KnownEngineersListItem',
                cache=UISessionCache(), root_class='CommanderLogApp', ancestors=anc,
            )
            assert hit_empty_focus is not None
            self.assertIsNone(hit_empty_focus['description'])

    def test_walk_focus_tree_popup_labels_override_generic_popup_and_english_fallbacks(self) -> None:
        content_n = _n(10, 'content')
        tcp_n = _n(20, 'textChatPanel')
        cmp_n = _n(40, 'popup')
        blk_btn_n = _n(41, 'blockBtn')
        blk_lbl = _n(42, 'label', kind='text')

        content_o = _o(10, 'components::Content', values={'_isChildFocused': True})
        tcp_o = _o(20, 'components::TextChatPanel', values={'_isChildFocused': True})
        cmp_o = _o(40, 'components::ChatMessagePopup', values={'_isChildFocused': True})
        blk_btn_o = _o(41, 'core.components::Button', values={'_isFocused': True, '_enabled': True})
        chat_graph = _FakeGraph(
            {10: content_n, 20: tcp_n, 40: cmp_n, 41: blk_btn_n, 42: blk_lbl},
            {10: content_o, 20: tcp_o, 40: cmp_o, 41: blk_btn_o},
            {10: (tcp_n,), 20: (cmp_n,), 40: (blk_btn_n,), 41: (blk_lbl,)},
            {42: 'Block'},
            {(cmp_o['as3'], 'commanderName'): _o(141, 'core.components::Label', text='CMDR Jameson')},
        )
        for lang in ('ko', 'en'):
            with self.subTest(lang=lang), use_language(lang):
                hit = _walk_focus_tree(chat_graph, content_n, cache=UISessionCache(), root_class='ChatWindow2App')
                assert hit is not None
                self.assertEqual(hit['popup_label'], 'CMDR Jameson')

        sq_w_n = _n(50, 'warningPopup')
        sq_btn_n = _n(51, 'okBtn')
        sq_btn_lbl = _n(52, 'label', kind='text')
        sq_c_o = _o(10, 'components::Content', values={'_isChildFocused': True})
        sq_w_o = _o(50, 'components::WarningPopup', values={'_isChildFocused': True})
        sq_btn_o = _o(51, 'core.components::Button', values={'_isFocused': True, '_enabled': True})
        sq_graph = _FakeGraph(
            {10: content_n, 50: sq_w_n, 51: sq_btn_n, 52: sq_btn_lbl},
            {10: sq_c_o, 50: sq_w_o, 51: sq_btn_o},
            {10: (sq_w_n,), 50: (sq_btn_n,), 51: (sq_btn_lbl,)},
            {52: 'OK'},
            {(sq_w_o['as3'], 'titleLabel'): _o(151, 'core.components::Label', text='Disband Squadron?')},
        )
        with use_language('ko'):
            sq_hit = _walk_focus_tree(sq_graph, content_n, cache=UISessionCache(), root_class='Squadrons2App')
            assert sq_hit is not None
            self.assertEqual(sq_hit['popup_label'], 'Disband Squadron?')

        sr_n = _n(20, 'sessionReport')
        sp_n = _n(40, 'popup')
        sp_ok_n = _n(41, 'okBtn')
        sp_ok_lbl = _n(42, 'label', kind='text')
        sr_o = _o(20, 'components::SessionReport', values={'_isChildFocused': True})
        sp_o = _o(40, 'components::SessionPopup', values={'_isChildFocused': True})
        sp_ok_o = _o(41, 'core.components::Button', values={'_isFocused': True, '_enabled': True})
        sr_graph = _FakeGraph(
            {10: content_n, 20: sr_n, 40: sp_n, 41: sp_ok_n, 42: sp_ok_lbl},
            {10: content_o, 20: sr_o, 40: sp_o, 41: sp_ok_o},
            {10: (sr_n,), 20: (sp_n,), 40: (sp_ok_n,), 41: (sp_ok_lbl,)},
            {42: 'OK'},
            {},
        )
        with use_language('ko'):
            sr_hit = _walk_focus_tree(sr_graph, content_n, cache=UISessionCache(), root_class='SessionReportApp')
            assert sr_hit is not None
            self.assertEqual(sr_hit['popup_label'], '세션 보고서 상세')

    def test_read_social_overlays_hud_uses_valid_packet_and_scheduler_contracts(self) -> None:
        root_n = _n(0x1100, 'root')
        ta_n = _n(0x1101, 'textArea0')
        tf_n = _n(0x1102, 'textField', kind='text')
        root_o = _o(0x1100, 'TextDisplayApp')
        ta_o = _o(0x1101, 'core.components::TextArea')

        fake_graph = _FakeGraph(
            {0x1100: root_n, 0x1101: ta_n, 0x1102: tf_n},
            {0x1100: root_o, 0x1101: ta_o},
            {0x1100: (ta_n,), 0x1101: (tf_n,)},
            {0x1102: 'System Link Active'},
            require_path=True,
        )

        def _fake_begin(max_requests: int, max_ms: int, *, fast: bool = False) -> None:
            return None

        def _fake_end_retry() -> dict:
            return {'validated': True, 'identity_and_file_verified_at_end': True, 'elapsed_ms': 3}

        session = SimpleNamespace(
            build_id=BUILD_ID,
            module_base=0x140000000,
            supports_fast_packet=False,
            supports_read_batch=False,
            read=lambda *a, **kw: b'',
            module_read=lambda *a, **kw: b'',
            begin=_fake_begin,
            end=_fake_end_retry,
            end_retry=_fake_end_retry,
            discard=lambda: None,
        )

        def _fake_scheduler(read, module_read, *, build_id, module_base, max_reads=4096, max_seconds=3.0, recheck=True):
            return {'components': [{'manager': '0x5000', 'manager_owner_slot': '0x5010', 'component': '0x5100'}]}

        def _fake_reg_res(io, module_base: int, component: dict):
            return {
                'manager': '0x5000',
                'settled': True,
                'resources': [{'resource': '0x1000', 'node': '0x6000', 'manager': '0x5000', 'target_mask_set': True}],
            }

        def _fake_chain(io, module_base: int, resource: int, resource_slot: int, manager: int | None):
            return {'root': '0x1100', 'root_owner_slot': '0x1110', 'holder': '0x1200'}

        def _fake_validate(io, cache, rows, target_classes, seen=frozenset()):
            return frozenset()

        def _fake_finish(sess, *, discard_only: bool):
            return {'validated': True, 'identity_and_file_verified_at_end': True, 'elapsed_ms': 3}

        class _FakePacket:
            def __init__(self, io, base):
                self.nodes = fake_graph.nodes
                self.menu = fake_graph.menu
                self._as3 = fake_graph._as3
                self._refs = fake_graph._refs

            def from_display(self, addr: int, slot: int) -> dict:
                return fake_graph.from_display(addr, slot)

            def class_name(self, obj: dict) -> str:
                return fake_graph.class_name(obj)

            def value(self, obj: dict, name: str, kind: str):
                return fake_graph.value(obj, name, kind)

            def reference(self, obj: dict, name: str, *, text: bool = False) -> dict:
                return fake_graph.reference(obj, name, text=text)

        with patch('native.hubs.scaleform.hud.social_overlays.read_ui_scheduler_components', side_effect=_fake_scheduler), \
             patch('native.hubs.scaleform.hud.social_overlays._read_registered_resources_fast', side_effect=_fake_reg_res), \
             patch('native.hubs.scaleform.hud.social_overlays._read_resource_chain_fast', side_effect=_fake_chain), \
             patch('native.hubs.scaleform.hud.social_overlays._validate_group_non_target_holders', side_effect=_fake_validate), \
             patch('native.hubs.scaleform.hud.social_overlays._finish_packet', side_effect=_fake_finish), \
             patch('native.hubs.scaleform.hud.social_overlays.DiscoveryPacket', _FakePacket):
            snap = read_social_overlays_hud(session, game={}, cache=UISessionCache())

        assert snap is not None
        self.assertTrue(snap.validated)
        assert snap.text_display is not None
        self.assertTrue(snap.text_display.visible)
        self.assertEqual(snap.text_display.texts, ('System Link Active',))

        # Fallback dict when root_addr is absent from graph.nodes also preserves path=[]
        fake_graph.nodes.pop(0x1100)
        with patch('native.hubs.scaleform.hud.social_overlays.read_ui_scheduler_components', side_effect=_fake_scheduler), \
             patch('native.hubs.scaleform.hud.social_overlays._read_registered_resources_fast', side_effect=_fake_reg_res), \
             patch('native.hubs.scaleform.hud.social_overlays._read_resource_chain_fast', side_effect=_fake_chain), \
             patch('native.hubs.scaleform.hud.social_overlays._validate_group_non_target_holders', side_effect=_fake_validate), \
             patch('native.hubs.scaleform.hud.social_overlays._finish_packet', side_effect=_fake_finish), \
             patch('native.hubs.scaleform.hud.social_overlays.DiscoveryPacket', _FakePacket):
            snap_fallback = read_social_overlays_hud(session, game={}, cache=UISessionCache())
        assert snap_fallback is not None
        assert snap_fallback.text_display is not None
        self.assertEqual(snap_fallback.text_display.texts, ('System Link Active',))

    def test_format_wing_panel_summary_whitespace_and_inactive_leaving_timer(self) -> None:
        inactive = WingPanelSnapshot(visible=False, members=(), leaving_timer='00:12')
        whitespace_only = WingPanelSnapshot(visible=True, members=(), leaving_timer='   ')
        for lang in ('ko', 'en'):
            with self.subTest(lang=lang):
                self.assertIsNone(format_wing_panel_summary(inactive, lang=lang))
                self.assertIsNone(format_wing_panel_summary(whitespace_only, lang=lang))


if __name__ == '__main__':
    unittest.main()
