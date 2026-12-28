"""Offline tests for KO/EN Scaleform list boundary and wrap-around announcements."""
from __future__ import annotations

import re
from types import SimpleNamespace
import unittest

from elite_access.i18n import use_language
from native.hubs.scaleform.focus_format import format_ui_focus
from native.hubs.scaleform.models import UIFocusSnapshot, UISessionCache
from native.hubs.scaleform.screens.generic_layout import enrich_generic_ui_layout

_HANGUL_RE = re.compile(r'[\uac00-\ud7a3]')


def _snap(
    *,
    root_class: str = 'CodexApp',
    screen_kind: str = 'codex',
    screen_label: str = 'Codex',
    section_name: str | None = 'discoveriesList',
    section_label: str | None = 'Discoveries',
    popup_label: str | None = None,
    control_name: str | None = None,
    control_class: str | None = 'core.components::Button',
    texts: tuple[str, ...] = ('Item',),
    focused_index: int | None = 0,
    list_count: int | None = 4,
    is_text_input: bool = False,
    map_focus_meta: dict | None = None,
) -> UIFocusSnapshot:
    return UIFocusSnapshot(
        screen_kind=screen_kind,
        root_class=root_class,
        screen_label=screen_label,
        section_name=section_name,
        section_label=section_label,
        popup_label=popup_label,
        control_name=control_name,
        control_class=control_class,
        texts=texts,
        focused_index=focused_index,
        list_count=list_count,
        enabled=True,
        is_text_input=is_text_input,
        map_focus_meta=map_focus_meta,
    )


class _MiniGraph:
    def __init__(self, nodes: dict[int, dict], objs: dict[int, dict], cmap: dict[int, list[dict]]) -> None:
        self.nodes = nodes
        self._objs = objs
        self._cmap = cmap
        self.menu = SimpleNamespace(
            children=lambda n: self._cmap.get(n['address'], []),
            text=lambda _n: '',
        )

    def from_display(self, addr: int, _owner_slot: int) -> dict:
        return self._objs[addr]

    def class_name(self, obj: dict) -> str:
        return obj['class']


class FocusListBoundsTests(unittest.TestCase):
    def test_boundary_and_wrap_cues_ko_and_en(self) -> None:
        cases = (
            ('ko', '4개 중 1', '4개 중 2', '4개 중 4', '첫 항목', '마지막 항목', '처음으로 돌아감', '마지막으로 돌아감'),
            ('en', '1 of 4', '2 of 4', '4 of 4', 'first item', 'last item', 'wrapped to first', 'wrapped to last'),
        )
        for lang, p1, p2, p4, first_tok, last_tok, wrap_first, wrap_last in cases:
            with self.subTest(lang=lang), use_language(lang):
                s0 = _snap(texts=('Alpha',), focused_index=0, list_count=4)
                s1 = _snap(texts=('Bravo',), focused_index=1, list_count=4)
                s2 = _snap(texts=('Charlie',), focused_index=2, list_count=4)
                s3 = _snap(texts=('Delta',), focused_index=3, list_count=4)

                # Initial entry does not append a boundary cue.
                entry = format_ui_focus(s0)
                self.assertEqual(entry, f'Codex, Discoveries, Alpha, {p1}')

                # Middle navigation emits position only.
                mid = format_ui_focus(s1, prev_obs=s0)
                self.assertEqual(mid, f'Bravo, {p2}')

                # Step to last item -> last item boundary.
                to_last = format_ui_focus(s3, prev_obs=s2)
                self.assertEqual(to_last, f'Delta, {p4}, {last_tok}')

                # Wrap from last (3) to first (0) -> wrapped to first.
                wrapped_top = format_ui_focus(s0, prev_obs=s3)
                self.assertEqual(wrapped_top, f'Alpha, {p1}, {wrap_first}')

                # Wrap from first (0) to last (3) -> wrapped to last.
                wrapped_bot = format_ui_focus(s3, prev_obs=s0)
                self.assertEqual(wrapped_bot, f'Delta, {p4}, {wrap_last}')

                # Step back to first item -> first item boundary.
                to_first = format_ui_focus(s0, prev_obs=s1)
                self.assertEqual(to_first, f'Alpha, {p1}, {first_tok}')

                if lang == 'en':
                    for text in (entry, mid, to_last, wrapped_top, wrapped_bot, to_first):
                        self.assertFalse(_HANGUL_RE.search(text))

    def test_two_item_list_distinguishes_boundaries_without_false_wrap_ko_and_en(self) -> None:
        for lang, p1, p2, first_tok, last_tok, wrap_kw in (
            ('ko', '2개 중 1', '2개 중 2', '첫 항목', '마지막 항목', '돌아감'),
            ('en', '1 of 2', '2 of 2', 'first item', 'last item', 'wrapped'),
        ):
            with self.subTest(lang=lang), use_language(lang):
                s0 = _snap(texts=('Confirm',), focused_index=0, list_count=2)
                s1 = _snap(texts=('Cancel',), focused_index=1, list_count=2)

                down = format_ui_focus(s1, prev_obs=s0)
                up = format_ui_focus(s0, prev_obs=s1)
                self.assertEqual(down, f'Cancel, {p2}, {last_tok}')
                self.assertEqual(up, f'Confirm, {p1}, {first_tok}')
                self.assertNotIn(wrap_kw, down)
                self.assertNotIn(wrap_kw, up)

    def test_single_item_and_unknown_count_omit_boundary_cues_ko_and_en(self) -> None:
        for lang, p1_1, ord1, ord3, tokens in (
            ('ko', '1개 중 1', '1번째', '3번째', ('첫 항목', '마지막 항목', '처음으로 돌아감', '마지막으로 돌아감')),
            ('en', '1 of 1', 'item 1', 'item 3', ('first item', 'last item', 'wrapped to first', 'wrapped to last')),
        ):
            with self.subTest(lang=lang), use_language(lang):
                one = _snap(texts=('Solo',), focused_index=0, list_count=1)
                self.assertEqual(format_ui_focus(one, prev_obs=one), f'Solo, {p1_1}')

                u0 = _snap(texts=('Row A',), focused_index=0, list_count=None)
                u2 = _snap(texts=('Row C',), focused_index=2, list_count=None)
                self.assertEqual(format_ui_focus(u2, prev_obs=u0), f'Row C, {ord3}')
                self.assertEqual(format_ui_focus(u0, prev_obs=u2), f'Row A, {ord1}')

                oob = _snap(texts=('Overflow',), focused_index=3, list_count=3)
                out_oob = format_ui_focus(oob, prev_obs=_snap(texts=('Row A',), focused_index=0, list_count=3))
                for tok in tokens:
                    self.assertNotIn(tok, out_oob)

    def test_non_same_list_transitions_and_repeat_suppress_boundary_cues(self) -> None:
        for lang, tokens in (
            ('ko', ('첫 항목', '마지막 항목', '처음으로 돌아감', '마지막으로 돌아감')),
            ('en', ('first item', 'last item', 'wrapped to first', 'wrapped to last')),
        ):
            with self.subTest(lang=lang), use_language(lang):
                s0 = _snap(texts=('First',), focused_index=0, list_count=3)
                s2 = _snap(texts=('Third',), focused_index=2, list_count=3)

                # Same-index refresh and full=True repeat never emit boundary/wrap cues.
                for txt in (
                    format_ui_focus(s0, prev_obs=s0),
                    format_ui_focus(s2, prev_obs=s0, full=True),
                    format_ui_focus(s0, prev_obs=s2, full=True),
                ):
                    for tok in tokens:
                        self.assertNotIn(tok, txt)

                # Different root, section_name, section_label, popup_label, or list_count.
                diff_root = _snap(root_class='StationMenu2App', screen_label='Station', texts=('First',), focused_index=0, list_count=3)
                diff_sec_name = _snap(section_name='otherList', texts=('First',), focused_index=0, list_count=3)
                diff_sec_lbl = _snap(section_label='Saved', texts=('First',), focused_index=0, list_count=3)
                diff_popup = _snap(popup_label='Details', texts=('First',), focused_index=0, list_count=3)
                diff_count = _snap(texts=('First',), focused_index=0, list_count=5)
                for cur in (diff_root, diff_sec_name, diff_sec_lbl, diff_popup, diff_count):
                    txt = format_ui_focus(cur, prev_obs=s2)
                    for tok in tokens:
                        self.assertNotIn(tok, txt)

                # Partial SimpleNamespace stub (as used in transitions.py) works safely.
                stub = SimpleNamespace(
                    root_class='CodexApp',
                    screen_label='Codex',
                    section_name='discoveriesList',
                    popup_label=None,
                    description=None,
                    is_text_input=False,
                    control_name=None,
                    control_class=None,
                    texts=(),
                    enabled=True,
                    focused_index=None,
                    toggled=None,
                    expanded=None,
                    companion_texts=(),
                    focus_locked=False,
                )
                txt_stub = format_ui_focus(s0, prev_obs=stub)
                for tok in tokens:
                    self.assertNotIn(tok, txt_stub)

                # Text input and FireGroupSelector never emit list boundary cues.
                ti0 = _snap(texts=('Search',), focused_index=0, list_count=3, is_text_input=True)
                ti2 = _snap(texts=('Query',), focused_index=2, list_count=3, is_text_input=True)
                for tok in tokens:
                    self.assertNotIn(tok, format_ui_focus(ti2, prev_obs=ti0))

                fg0 = _snap(control_class='components.fireGroups::FireGroupSelector', texts=('Pulse Laser', 'group A', 'primary fire'), focused_index=0, list_count=3)
                fg2 = _snap(control_class='components.fireGroups::FireGroupSelector', texts=('Pulse Laser', 'group A', 'secondary fire'), focused_index=2, list_count=3)
                for tok in tokens:
                    self.assertNotIn(tok, format_ui_focus(fg2, prev_obs=fg0))

                # MapUIApp map_focus_meta suppresses cues across groups/subzones, allows within same list.
                m_g0 = _snap(
                    root_class='MapUIApp', screen_kind='map_ui', screen_label='Galaxy Map',
                    section_name='leftHandPanel', section_label='Left panel',
                    texts=('Bookmarks',), focused_index=0, list_count=3,
                    map_focus_meta={'zone': 'left_menu', 'subzone': 'left_level0', 'group_index': 0},
                )
                m_g1 = _snap(
                    root_class='MapUIApp', screen_kind='map_ui', screen_label='Galaxy Map',
                    section_name='leftHandPanel', section_label='Left panel',
                    texts=('Pilots Federation',), focused_index=2, list_count=3,
                    map_focus_meta={'zone': 'left_menu', 'subzone': 'left_level0', 'group_index': 1},
                )
                m_g0_last = _snap(
                    root_class='MapUIApp', screen_kind='map_ui', screen_label='Galaxy Map',
                    section_name='leftHandPanel', section_label='Left panel',
                    texts=('Route Settings',), focused_index=2, list_count=3,
                    map_focus_meta={'zone': 'left_menu', 'subzone': 'left_level0', 'group_index': 0},
                )
                for tok in tokens:
                    self.assertNotIn(tok, format_ui_focus(m_g1, prev_obs=m_g0))
                expected_wrap = '마지막으로 돌아감' if lang == 'ko' else 'wrapped to last'
                self.assertIn(expected_wrap, format_ui_focus(m_g0_last, prev_obs=m_g0))

    def test_generic_layout_end_to_end_list_boundary_and_wrap_ko_and_en(self) -> None:
        nodes = {
            1: {'address': 1, 'owner_slot': 1, 'name': 'content', 'kind': 'container', 'own_visible': True},
            2: {'address': 2, 'owner_slot': 1, 'name': 'menuList', 'kind': 'container', 'own_visible': True},
            10: {'address': 10, 'owner_slot': 2, 'name': 'btn0', 'kind': 'container', 'own_visible': True},
            11: {'address': 11, 'owner_slot': 2, 'name': 'btn1', 'kind': 'container', 'own_visible': True},
            12: {'address': 12, 'owner_slot': 2, 'name': 'btn2', 'kind': 'container', 'own_visible': True},
        }
        objs = {
            1: {'as3': 101, 'traits': 1, 'owner_slot': 1, 'display': 1, 'class': 'components::Content'},
            2: {'as3': 102, 'traits': 2, 'owner_slot': 1, 'display': 2, 'class': 'core.components::VList'},
            10: {'as3': 110, 'traits': 3, 'owner_slot': 2, 'display': 10, 'class': 'core.components::Button'},
            11: {'as3': 111, 'traits': 3, 'owner_slot': 2, 'display': 11, 'class': 'core.components::Button'},
            12: {'as3': 112, 'traits': 3, 'owner_slot': 2, 'display': 12, 'class': 'core.components::Button'},
        }
        cmap = {1: [nodes[2]], 2: [nodes[10], nodes[11], nodes[12]]}
        graph = _MiniGraph(nodes, objs, cmap)
        ancestors = ((nodes[1], objs[1]['class']), (nodes[2], objs[2]['class']))

        def _make_snap(idx: int, label: str, cache: UISessionCache) -> UIFocusSnapshot:
            ctx = enrich_generic_ui_layout(
                graph,
                nodes[10 + idx],
                'Button',
                ancestors,
                section_name='mainSection',
                section_label='Actions',
                popup_label=None,
                texts=(label,),
                description=None,
                focused_index=idx,
                reader_lines=(),
                cache=cache,
            )
            return UIFocusSnapshot(
                screen_kind='generic_ui',
                root_class='StarportRosterLoungeApp',
                screen_label='Starport Roster Lounge',
                section_name=ctx['section_name'],
                section_label=ctx['section_label'],
                popup_label=ctx['popup_label'],
                control_name=f'btn{idx}',
                control_class='core.components::Button',
                texts=ctx['texts'],
                description=ctx['description'],
                focused_index=idx,
                list_count=ctx['list_count'],
                enabled=True,
                reader_lines=ctx['reader_lines'],
            )

        for lang, p1, p2, p3, first_tok, last_tok, wrap_first, wrap_last in (
            ('ko', '3개 중 1', '3개 중 2', '3개 중 3', '첫 항목', '마지막 항목', '처음으로 돌아감', '마지막으로 돌아감'),
            ('en', '1 of 3', '2 of 3', '3 of 3', 'first item', 'last item', 'wrapped to first', 'wrapped to last'),
        ):
            with self.subTest(lang=lang), use_language(lang):
                cache = UISessionCache()
                s0 = _make_snap(0, 'Option A', cache)
                s1 = _make_snap(1, 'Option B', cache)
                s2 = _make_snap(2, 'Option C', cache)
                self.assertEqual(s0.list_count, 3)
                self.assertEqual(format_ui_focus(s0), f'Starport Roster Lounge, Actions, Option A, {p1}')
                self.assertEqual(format_ui_focus(s1, prev_obs=s0), f'Option B, {p2}')
                self.assertEqual(format_ui_focus(s2, prev_obs=s1), f'Option C, {p3}, {last_tok}')
                self.assertEqual(format_ui_focus(s0, prev_obs=s2), f'Option A, {p1}, {wrap_first}')
                self.assertEqual(format_ui_focus(s2, prev_obs=s0), f'Option C, {p3}, {wrap_last}')
                self.assertEqual(format_ui_focus(s0, prev_obs=s1), f'Option A, {p1}, {first_tok}')


if __name__ == '__main__':
    unittest.main()
