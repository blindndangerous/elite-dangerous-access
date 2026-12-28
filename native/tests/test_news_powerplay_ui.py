"""Offline unit tests for GalNet NewsApp & PowerplayPledgeApp Scaleform + UIRoot integration."""
from __future__ import annotations

from pathlib import Path
import re
import threading
import time
from types import SimpleNamespace
import unittest

from elite_access.i18n import use_language
from elite_access.input_observation import InputEpochGate
from elite_access.product_provider import HostContextProof, ProductContext, ProviderStopProof
from elite_access.ui import UIProvider
from native.hubs.scaleform.constants import BUILD_ID
from native.hubs.scaleform.focus_extract import _extract_focused_node_hit
from native.hubs.scaleform.focus_format import format_ui_focus
from native.hubs.scaleform.labels import ROOT_PRIORITY
from native.hubs.scaleform.models import UIFocusSnapshot, UISessionCache
from native.hubs.ui_root import (
    AudioPlayerRootView,
    PowerplayRootView,
    ScaleformRootGate,
    UIRootHub,
    UIRootSnapshot,
    enrich_focus_text_from_ui_root,
    format_audio_player_summary,
    format_powerplay_summary,
    format_ui_root_context_summary,
)

_HANGUL_RE = re.compile(r'[\uac00-\ud7a3]')


class _FakeMenu:
    def __init__(self, children_map: dict[int, tuple[dict, ...]], texts_map: dict[int, str]) -> None:
        self._children = children_map
        self._texts = texts_map

    def children(self, node: dict) -> tuple[dict, ...]:
        return self._children.get(node['address'], ())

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
    ) -> None:
        self.nodes = nodes
        self._as3 = as3_map
        self._refs = refs_map or {}
        self.menu = _FakeMenu(children_map, texts_map)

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


def _to_snapshot(root_class: str, hit: dict, *, gui_focus: int | None = None) -> UIFocusSnapshot:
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
        gui_focus=gui_focus,
        validated=True,
        elapsed_ms=2,
        request_count=4,
    )


class NewsPowerplayScaleformTests(unittest.TestCase):
    def test_root_priority_registers_news_and_powerplay_without_hangul(self) -> None:
        for lang in ('ko', 'en'):
            with self.subTest(lang=lang), use_language(lang):
                self.assertIn('NewsApp', ROOT_PRIORITY)
                self.assertIn('PowerplayPledgeApp', ROOT_PRIORITY)
                self.assertEqual(ROOT_PRIORITY['NewsApp'][:2], (2, 'overlay_panel'))
                self.assertEqual(ROOT_PRIORITY['PowerplayPledgeApp'][:2], (2, 'overlay_panel'))
                self.assertLess(ROOT_PRIORITY['DialogBoxApp'][0], ROOT_PRIORITY['NewsApp'][0])
                self.assertLess(ROOT_PRIORITY['NewsApp'][0], ROOT_PRIORITY['StationMenu2App'][0])
                for key, (_prio, _kind, lbl) in ROOT_PRIORITY.items():
                    self.assertFalse(_HANGUL_RE.search(lbl), f'ROOT_PRIORITY[{key}] leaked Hangul: {lbl!r}')

    def test_news_app_list_item_audio_state_newspane_stale_guard_and_subbuttons(self) -> None:
        content_n = _n(10, 'content')
        list_n = _n(20, 'list')
        item_n = _n(30, 'item0')
        title_tf = _n(31, 'titleField', kind='text')
        btns_box = _n(32, 'playerButtonsContainer')
        play_btn = _n(33, 'playButton')
        play_lbl = _n(34, 'label', kind='text')
        pane_n = _n(40, 'newsPane')
        ticker_n = _n(50, 'newsTicker')

        content_o = _o(10, 'components::Content')
        list_o = _o(20, 'core.components::VList')
        item_o = _o(30, 'components::NewsListItemRenderer', values={
            '_isAudioPlaying': True,
            '_isPaused': False,
            '_hasAudio': True,
            '_queuePosition': 2,
            '_enabled': True,
            '_toggleable': False,
            '_toggled': False,
            '_expanded': None,
        })
        play_o = _o(33, 'core.components::Button', values={'_enabled': True})
        pane_o = _o(40, 'components::NewsPane')
        ticker_o = _o(50, 'components::NewsTicker', values={'_text': 'GalNet Breaking: Thargoid Spire Activity'})

        nodes = {n['address']: n for n in (content_n, list_n, item_n, title_tf, btns_box, play_btn, play_lbl, pane_n, ticker_n)}
        as3_map = {10: content_o, 20: list_o, 30: item_o, 33: play_o, 40: pane_o, 50: ticker_o}
        children_map = {
            10: (list_n, pane_n, ticker_n),
            20: (item_n,),
            30: (title_tf, btns_box),
            32: (play_btn,),
            33: (play_lbl,),
        }
        texts_map = {
            31: 'Aegis Reports Breakthrough',
            34: 'Play',
        }
        refs_map = {
            (content_o['as3'], 'newsPane'): pane_o,
            (pane_o['as3'], 'titleField'): _o(141, 'core.components::Label', text='Aegis Reports Breakthrough'),
            (pane_o['as3'], 'dateField'): _o(142, 'core.components::Label', text='14 DEC 3312'),
            (pane_o['as3'], 'contentQuote'): _o(143, 'core.components::Label', text='Professor Palin issued a statement.'),
            (pane_o['as3'], 'contentText'): _o(144, 'core.components::TextArea', text='Full research details follow.'),
        }
        graph = _FakeGraph(nodes, as3_map, children_map, texts_map, refs_map)
        ancestors_item = ((content_n, 'components::Content'), (list_n, 'core.components::VList'))
        ancestors_play = (*ancestors_item, (item_n, 'components::NewsListItemRenderer'), (btns_box, 'core.components::VBox'))
        ancestors_ticker = ((content_n, 'components::Content'),)

        for lang, exp_play, exp_queue, exp_ctrl in (
            ('ko', '재생 중', '대기열 2번', '오디오 제어'),
            ('en', 'Playing', 'Queue #2', 'Audio Controls'),
        ):
            with self.subTest(lang=lang), use_language(lang):
                hit = _extract_focused_node_hit(
                    graph, item_n, item_o, 'components::NewsListItemRenderer',
                    cache=UISessionCache(), root_class='NewsApp', ancestors=ancestors_item,
                )
                assert hit is not None
                self.assertIn('Aegis Reports Breakthrough', hit['texts'])
                self.assertIn(exp_play, hit['texts'])
                self.assertIn(exp_queue, hit['texts'])
                self.assertIn('14 DEC 3312', hit['description'] or '')
                self.assertIn('Full research details follow.', hit['description'] or '')
                spoken = format_ui_focus(_to_snapshot('NewsApp', hit))
                self.assertIn(exp_play, spoken)

                # Sub-button inside NewsListItemRenderer gets Audio Controls popup + parent headline
                btn_hit = _extract_focused_node_hit(
                    graph, play_btn, play_o, 'core.components::Button',
                    cache=UISessionCache(), root_class='NewsApp', ancestors=ancestors_play,
                )
                assert btn_hit is not None
                self.assertEqual(btn_hit['popup_label'], exp_ctrl)
                self.assertEqual(btn_hit['texts'], ('Play',))
                self.assertIn('Aegis Reports Breakthrough', btn_hit['description'] or '')

                # NewsTicker reads _text slot
                t_hit = _extract_focused_node_hit(
                    graph, ticker_n, ticker_o, 'components::NewsTicker',
                    cache=UISessionCache(), root_class='NewsApp', ancestors=ancestors_ticker,
                )
                assert t_hit is not None
                self.assertEqual(t_hit['texts'], ('GalNet Breaking: Thargoid Spire Activity',))

        # Stale NewsPane guard: mismatched pane title must not attach another article's body
        refs_map[(pane_o['as3'], 'titleField')] = _o(141, 'core.components::Label', text='Completely Different Article')
        with use_language('en'):
            stale_hit = _extract_focused_node_hit(
                graph, item_n, item_o, 'components::NewsListItemRenderer',
                cache=UISessionCache(), root_class='NewsApp', ancestors=ancestors_item,
            )
            assert stale_hit is not None
            self.assertIsNone(stale_hit['description'])

    def test_powerplay_pledge_app_details_defect_warning_and_confirm_popup(self) -> None:
        content_n = _n(10, 'content')
        list_n = _n(20, 'powerList')
        power_btn_n = _n(21, 'powerBtn0')
        power_lbl_n = _n(22, 'titleField', kind='text')
        pledge_btn_n = _n(30, 'pledgeButton')
        pledge_lbl_n = _n(31, 'label', kind='text')
        det_n = _n(40, 'detailsContainer')
        popup_n = _n(50, 'confirmPopup')
        confirm_btn_n = _n(51, 'confirmButton')
        confirm_lbl_n = _n(52, 'label', kind='text')

        content_o = _o(10, 'components::Content', values={'_isDefectFlow': True})
        list_o = _o(20, 'core.components::VList')
        power_btn_o = _o(21, 'components.itemRenderers::PowerButton', values={'_enabled': True})
        pledge_btn_o = _o(30, 'elite.components::ProcessingButton', values={'_enabled': True})
        det_o = _o(40, 'powerplay.components::PowerDetailsDisplay')
        popup_o = _o(50, 'powerplay.components::PowerplayConfirmationPopup')
        confirm_btn_o = _o(51, 'core.components::Button', values={'_enabled': True})

        nodes = {
            n['address']: n for n in (
                content_n, list_n, power_btn_n, power_lbl_n,
                pledge_btn_n, pledge_lbl_n, det_n, popup_n, confirm_btn_n, confirm_lbl_n,
            )
        }
        as3_map = {
            10: content_o, 20: list_o, 21: power_btn_o, 30: pledge_btn_o,
            40: det_o, 50: popup_o, 51: confirm_btn_o,
        }
        children_map = {
            10: (list_n, det_n, pledge_btn_n, popup_n),
            20: (power_btn_n,),
            21: (power_lbl_n,),
            30: (pledge_lbl_n,),
            50: (confirm_btn_n,),
            51: (confirm_lbl_n,),
        }
        texts_map = {
            22: 'Aisling Duval',
            31: 'Defect',
            52: 'Confirm',
        }
        refs_map = {
            (content_o['as3'], 'detailsContainer'): det_o,
            (det_o['as3'], 'defectWarning'): _o(141, 'core.components::Label', text='Defecting forfeits stored merits'),
            (det_o['as3'], 'defectYourPower'): _o(142, 'core.components::Label', visible=False, text='YOUR POWER'),
            (det_o['as3'], 'powerQuoteLabel'): _o(143, 'core.components::Label', text='Stop slavery and build a modern Empire.'),
            (det_o['as3'], 'powerQuoteName'): _o(144, 'core.components::Label', text='Aisling Duval'),
            (det_o['as3'], 'powerDescription'): _o(145, 'core.components::TextArea', text='Cubeo based Imperial Princess.'),
            (popup_o['as3'], 'headingLabel'): _o(151, 'core.components::Label', text='Confirm Defection'),
            (popup_o['as3'], 'descriptionText'): _o(152, 'core.components::TextArea', text='Leave Jerome Archer and pledge to Aisling Duval?'),
        }
        graph = _FakeGraph(nodes, as3_map, children_map, texts_map, refs_map)

        with use_language('en'):
            btn_hit = _extract_focused_node_hit(
                graph, power_btn_n, power_btn_o, 'components.itemRenderers::PowerButton',
                cache=UISessionCache(), root_class='PowerplayPledgeApp',
                ancestors=((content_n, 'components::Content'), (list_n, 'core.components::VList')),
            )
            assert btn_hit is not None
            self.assertEqual(btn_hit['section_label'], 'Powers')
            self.assertEqual(btn_hit['texts'], ('Aisling Duval',))
            self.assertIn('Defecting forfeits stored merits', btn_hit['description'] or '')
            self.assertIn('Cubeo based Imperial Princess.', btn_hit['description'] or '')
            self.assertNotIn('YOUR POWER', btn_hit['texts'])

            pledge_hit = _extract_focused_node_hit(
                graph, pledge_btn_n, pledge_btn_o, 'elite.components::ProcessingButton',
                cache=UISessionCache(), root_class='PowerplayPledgeApp',
                ancestors=((content_n, 'components::Content'),),
            )
            assert pledge_hit is not None
            self.assertIn('Defecting forfeits stored merits', pledge_hit['description'] or '')

            pop_hit = _extract_focused_node_hit(
                graph, confirm_btn_n, confirm_btn_o, 'core.components::Button',
                cache=UISessionCache(), root_class='PowerplayPledgeApp',
                ancestors=((content_n, 'components::Content'), (popup_n, 'powerplay.components::PowerplayConfirmationPopup')),
            )
            assert pop_hit is not None
            self.assertEqual(pop_hit['popup_label'], 'Confirm Defection')
            self.assertIn('Leave Jerome Archer and pledge to Aisling Duval?', pop_hit['description'] or '')

        with use_language('ko'):
            btn_hit_ko = _extract_focused_node_hit(
                graph, power_btn_n, power_btn_o, 'components.itemRenderers::PowerButton',
                cache=UISessionCache(), root_class='PowerplayPledgeApp',
                ancestors=((content_n, 'components::Content'), (list_n, 'core.components::VList')),
            )
            assert btn_hit_ko is not None
            self.assertEqual(btn_hit_ko['section_label'], '세력 목록')


class NewsPowerplayUIRootAndPollingTests(unittest.TestCase):
    def test_audio_player_and_powerplay_root_formatters_and_enrichment(self) -> None:
        hub = UIRootHub()
        ap_playing = hub.build_audio_player_view(None, {}, {
            'currentlyPlayingTitle': 'GalNet Weekly',
            'state': 1,
            'position': 12.0,
            'duration': 60.0,
            'playlist': {'0': {'title': 'GalNet Weekly'}, '1': {'title': 'Imperial News'}},
        })
        self.assertTrue(ap_playing.is_playing)
        self.assertFalse(ap_playing.is_paused)
        self.assertEqual(format_audio_player_summary(ap_playing, lang='ko'), '재생 중: GalNet Weekly, 대기열 2건')
        self.assertEqual(format_audio_player_summary(ap_playing, lang='en'), 'Playing: GalNet Weekly, 2 items in queue')

        ap_paused = AudioPlayerRootView(title='GalNet Weekly', state=2, position=5.0, duration=30.0, playlist_count=1)
        self.assertTrue(ap_paused.is_paused)
        self.assertEqual(format_audio_player_summary(ap_paused, lang='ko'), '일시정지됨: GalNet Weekly, 대기열 1건')
        self.assertEqual(format_audio_player_summary(ap_paused, lang='en'), 'Paused: GalNet Weekly, 1 item in queue')

        pp_view = hub.build_powerplay_view(None, {}, {
            'PlayerData': {'pledgedName': 'Aisling Duval', 'rank': '12', 'totalMerits': '4,500', 'cycleEndString': '2D 4H'},
            'PowerList': {'Aisling Duval': {'name': 'Aisling Duval'}, 'Jerome Archer': {'name': 'Jerome Archer'}},
            'Assignments': {'0': {'id': 1}},
        })
        self.assertEqual(pp_view.player_power, 'Aisling Duval')
        self.assertEqual(pp_view.cycle_end, '2D 4H')
        self.assertIn('2D 4H', format_powerplay_summary(pp_view, lang='en'))

        ui_root = UIRootSnapshot(
            status=None,
            active_contexts=('audioPlayer', 'Powerplay'),
            game_state={},
            gate=ScaleformRootGate(),
            audio_player=ap_playing,
            powerplay=pp_view,
        )
        self.assertIn('GalNet Weekly', format_ui_root_context_summary(ui_root, active_root_class='NewsApp', lang='en') or '')
        self.assertIn('Aisling Duval', format_ui_root_context_summary(ui_root, active_root_class='PowerplayPledgeApp', lang='ko') or '')

        news_focus = SimpleNamespace(root_class='NewsApp', control_class='NewsListItemRenderer', section_name='list', control_name='item0')
        enr_news_en = enrich_focus_text_from_ui_root(news_focus, ui_root, 'Aegis Report', prev_obs=None, lang='en')
        self.assertIn('Playing: GalNet Weekly, 2 items in queue', enr_news_en)
        enr_news_ko = enrich_focus_text_from_ui_root(news_focus, ui_root, 'Aegis Report', prev_obs=None, lang='ko')
        self.assertIn('재생 중: GalNet Weekly, 대기열 2건', enr_news_ko)
        # Intra-screen move stays concise (no repeated audio player banner)
        self.assertEqual(
            enrich_focus_text_from_ui_root(news_focus, ui_root, 'Next Article', prev_obs=news_focus, lang='en'),
            'Next Article',
        )

    def test_ui_provider_polling_wires_news_audio_player_and_powerplay_lazily(self) -> None:
        ctx = ProductContext(
            build_id=BUILD_ID,
            session_id='test-news-pp',
            generation=1,
            pid=51234,
            creation=134000000000000000,
            executable=r'C:\Game\EliteDangerous64.exe',
        )
        owned = object()
        stop = threading.Event()
        gate = InputEpochGate(ctx, owned)
        gate.bind()
        gate.foreground(True, neutral=True)

        ui_root_news = UIRootSnapshot(
            status=None,
            active_contexts=('audioPlayer',),
            game_state={'isOnline': True},
            gate=ScaleformRootGate(),
            audio_player=AudioPlayerRootView(
                title='GalNet Digest',
                state=1,
                position=10.0,
                duration=45.0,
                playlist_count=1,
            ),
        )
        ui_root_pp = UIRootSnapshot(
            status=None,
            active_contexts=('Powerplay',),
            game_state={'isOnline': True},
            gate=ScaleformRootGate(),
            powerplay=PowerplayRootView(
                player_power='Jerome Archer',
                player_rank='5',
                player_merits='2,000',
                power_count=12,
                assignments_count=3,
            ),
        )
        state = {'mode': 'news'}
        root_calls: list[dict] = []

        class FakeNewsPowerplayReader:
            def read_focus(self, context, *, gui_focus=None, should_abort=None):
                if state['mode'] == 'news':
                    snap = UIFocusSnapshot(
                        screen_kind='overlay_panel',
                        root_class='NewsApp',
                        screen_label='GalNet News',
                        section_name='list',
                        section_label='Articles',
                        popup_label=None,
                        control_name='item0',
                        control_class='NewsListItemRenderer',
                        texts=('Federal Election Update',),
                        description=None,
                        focused_index=0,
                        enabled=True,
                        toggled=None,
                        expanded=None,
                        gui_focus=None,
                        validated=True,
                        elapsed_ms=2,
                        request_count=4,
                    )
                else:
                    snap = UIFocusSnapshot(
                        screen_kind='overlay_panel',
                        root_class='PowerplayPledgeApp',
                        screen_label='Powerplay',
                        section_name='powerList',
                        section_label='Powers',
                        popup_label=None,
                        control_name='power0',
                        control_class='PowerButton',
                        texts=('Jerome Archer',),
                        description=None,
                        focused_index=0,
                        enabled=True,
                        toggled=None,
                        expanded=None,
                        gui_focus=None,
                        validated=True,
                        elapsed_ms=2,
                        request_count=4,
                    )
                return snap, time.monotonic_ns()

            def read_ui_root_snapshot(self, context, **kwargs):
                root_calls.append(kwargs)
                snap = ui_root_news if state['mode'] == 'news' else ui_root_pp
                return snap, time.monotonic_ns()

            def close(self):
                return ProviderStopProof(no_attach_verified=True, recovery_required=False, detail='ok')

        with use_language('en'):
            prov = UIProvider(
                Path(__file__).resolve().parents[2],
                host_check=lambda c, h: HostContextProof(c, 'tok', True, True),
                _reader_factory=lambda _proj: FakeNewsPowerplayReader(),
            )
            prov.bind_input_gate(gate)
            prov.start(ctx, owned_handle=owned, stop=stop)
            try:
                deadline = time.monotonic() + 1.5
                news_msgs = []
                while time.monotonic() < deadline and not news_msgs:
                    news_msgs = prov.poll_messages(verified_only=True)
                    if not news_msgs:
                        time.sleep(0.02)
                self.assertEqual(len(news_msgs), 1)
                self.assertIn('Federal Election Update', news_msgs[0].text)
                self.assertIn('Playing: GalNet Digest', news_msgs[0].text)
                self.assertTrue(root_calls)
                self.assertTrue(root_calls[0].get('include_audio_player'))
                self.assertFalse(root_calls[0].get('include_powerplay'))

                # Transition to PowerplayPledgeApp
                state['mode'] = 'powerplay'
                prov.request_focus_refresh()
                deadline2 = time.monotonic() + 1.5
                pp_msgs = []
                while time.monotonic() < deadline2 and not pp_msgs:
                    pp_msgs = prov.poll_messages(verified_only=True)
                    if not pp_msgs:
                        time.sleep(0.02)
                self.assertEqual(len(pp_msgs), 1)
                self.assertIn('Jerome Archer', pp_msgs[0].text)
                self.assertIn('Rank 5', pp_msgs[0].text)
                pp_call = next((c for c in root_calls if c.get('include_powerplay')), None)
                self.assertIsNotNone(pp_call)
                assert pp_call is not None
                self.assertFalse(pp_call.get('include_audio_player'))
            finally:
                stop.set()
                prov.stop()


if __name__ == '__main__':
    unittest.main()
