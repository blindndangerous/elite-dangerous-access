"""NewsApp (GalNet) and PowerplayPledgeApp Scaleform focus context extractors."""
from __future__ import annotations

from native.hubs.scaleform._i18n import _pick, _t
from native.hubs.scaleform.discovery_packet import DiscoveryPacket
from native.hubs.scaleform.dom import (
    _collect_structured_texts,
    _find_ancestor,
    _merge_desc,
    _read_ref_or_child_node,
    _read_ref_or_child_text,
    _safe_from_display,
)
from native.hubs.scaleform.focus_format import _clean_text_token
from native.hubs.scaleform.memory import _read_fields_fast, _read_string_field_fast
from native.hubs.scaleform.models import UISessionCache
from native.hubs.scaleform.screens._batch import (
    _read_refs_or_child_nodes_batch,
    _read_refs_or_child_texts_batch,
)


_AUDIO_SUB_BUTTON_NAMES: frozenset[str] = frozenset({
    'playButton',
    'addButton',
    'removeButton',
    'backButton',
})


def _append_unique_text(items: list[str], candidate: str | None) -> None:
    cleaned = _clean_text_token(candidate) if isinstance(candidate, str) else None
    if not cleaned:
        return
    cf = cleaned.casefold()
    if any(existing.casefold() == cf for existing in items):
        return
    items.append(cleaned)


def _read_news_pane_details(
    graph: DiscoveryPacket,
    pane_obj: dict | None,
    pane_node: dict | None,
    cache: UISessionCache | None,
) -> tuple[str | None, list[str]]:
    if pane_obj is None and pane_node is None:
        return None, []
    pane_txts = _read_refs_or_child_texts_batch(
        graph,
        pane_obj,
        pane_node,
        ('titleField', 'dateField', 'contentQuote', 'contentText'),
        cache,
        max_depth=3,
    )
    pane_title = pane_txts.get('titleField')
    details: list[str] = []
    for fld in ('dateField', 'contentQuote', 'contentText'):
        val = pane_txts.get(fld)
        if val and val not in details:
            details.append(val)
    return pane_title, details


def _peek_news_context(
    graph: DiscoveryPacket,
    node: dict,
    obj: dict,
    short_cls: str,
    ancestors: tuple[tuple[dict, str | None], ...],
    section_label: str | None,
    popup_label: str | None,
    texts: tuple[str, ...],
    description: str | None,
    cache: UISessionCache | None,
) -> tuple[str | None, str | None, tuple[str, ...], str | None]:
    """Extract GalNet NewsApp list item audio state, ticker text, and NewsPane article details."""
    node_name = node.get('name') or ''
    content = _find_ancestor(ancestors, classes=('Content',))
    if content is None and ancestors:
        content = ancestors[0]
    c_node = content[0] if content is not None else None
    c_obj = _safe_from_display(graph, c_node) if c_node is not None else None

    merged = list(texts)
    extra_desc: list[str] = []

    # 1. NewsTicker focus (_text slot or _tf child)
    if short_cls == 'NewsTicker' or node_name == 'newsTicker':
        if section_label is None:
            section_label = _pick('속보', 'News Ticker')
        if not merged:
            ticker_txt = _clean_text_token(_read_string_field_fast(graph, obj, '_text', cache))
            if not ticker_txt:
                ticker_txt = _read_ref_or_child_text(graph, obj, node, '_tf', cache, max_depth=2)
            _append_unique_text(merged, ticker_txt)
        return section_label, popup_label, tuple(merged), description

    # 2. Sub-buttons inside NewsListItemRenderer.playerButtonsContainer
    item_anc = _find_ancestor(ancestors, classes=('NewsListItemRenderer',))
    if item_anc is not None and (
        node_name in _AUDIO_SUB_BUTTON_NAMES
        or _find_ancestor(ancestors, names=('playerButtonsContainer',)) is not None
    ):
        if section_label is None:
            section_label = _pick('기사 목록', 'Articles')
        if popup_label is None:
            popup_label = _pick('오디오 제어', 'Audio Controls')
        item_node, _item_cls = item_anc
        item_obj = _safe_from_display(graph, item_node)
        item_title = _read_ref_or_child_text(graph, item_obj, item_node, 'titleField', cache, max_depth=3)
        if item_title and not any(item_title.casefold() in m.casefold() for m in merged):
            extra_desc.append(item_title)
        return section_label, popup_label, tuple(merged), _merge_desc(description, extra_desc)

    # 3. Direct NewsListItemRenderer focus -> audio playback/queue status + matching NewsPane body
    if short_cls == 'NewsListItemRenderer':
        if section_label is None:
            section_label = _pick('기사 목록', 'Articles')
        if not merged:
            _append_unique_text(merged, _read_ref_or_child_text(graph, obj, node, 'titleField', cache, max_depth=3))
        audio_vals = _read_fields_fast(
            graph,
            obj,
            (
                ('_isAudioPlaying', 'boolean'),
                ('_isPaused', 'boolean'),
                ('_hasAudio', 'boolean'),
                ('_queuePosition', 'int32'),
            ),
            cache,
        )
        is_playing = audio_vals.get('_isAudioPlaying') is True
        is_paused = audio_vals.get('_isPaused') is True
        has_audio = audio_vals.get('_hasAudio') is True
        qpos = audio_vals.get('_queuePosition')
        if is_paused:
            _append_unique_text(merged, _pick('일시정지됨', 'Paused'))
        elif is_playing:
            _append_unique_text(merged, _pick('재생 중', 'Playing'))
        if type(qpos) is int and qpos > 0:
            _append_unique_text(merged, _t('대기열 {}번', 'Queue #{}', qpos))
        elif has_audio and not is_playing and not is_paused:
            _append_unique_text(merged, _pick('오디오 있음', 'Audio available'))

        if c_obj is not None or c_node is not None:
            pane_obj, pane_node = _read_ref_or_child_node(graph, c_obj, c_node, 'newsPane', cache, max_depth=2)
            pane_title, pane_details = _read_news_pane_details(graph, pane_obj, pane_node, cache)
            if pane_details:
                focused_title = merged[0] if merged else ''
                title_matches = (
                    not pane_title
                    or not focused_title
                    or pane_title.casefold() in focused_title.casefold()
                    or focused_title.casefold() in pane_title.casefold()
                )
                if title_matches:
                    extra_desc.extend(pane_details)
        return section_label, popup_label, tuple(merged), _merge_desc(description, extra_desc)

    # 4. Inside NewsPane (ScrollPane / TextArea / buttons)
    pane_anc = _find_ancestor(ancestors, classes=('NewsPane',), names=('newsPane',))
    if pane_anc is not None or short_cls == 'NewsPane' or node_name == 'newsPane':
        if section_label is None:
            section_label = _pick('기사 본문', 'Article')
        pane_node = node if (short_cls == 'NewsPane' or node_name == 'newsPane') else pane_anc[0]
        pane_obj = obj if pane_node is node else _safe_from_display(graph, pane_node)
        pane_title, pane_details = _read_news_pane_details(graph, pane_obj, pane_node, cache)
        if not merged:
            _append_unique_text(merged, pane_title)
        if not description and pane_details:
            extra_desc.extend(pane_details)
        return section_label, popup_label, tuple(merged), _merge_desc(description, extra_desc)

    return section_label, popup_label, tuple(merged), description


def _peek_powerplay_context(
    graph: DiscoveryPacket,
    node: dict,
    obj: dict,
    short_cls: str,
    ancestors: tuple[tuple[dict, str | None], ...],
    section_label: str | None,
    popup_label: str | None,
    texts: tuple[str, ...],
    description: str | None,
    cache: UISessionCache | None,
) -> tuple[str | None, str | None, tuple[str, ...], str | None]:
    """Extract PowerplayPledgeApp power details, defect warnings, and confirmation popup."""
    node_name = node.get('name') or ''
    content = _find_ancestor(ancestors, classes=('Content',))
    if content is None and ancestors:
        content = ancestors[0]
    c_node = content[0] if content is not None else None
    c_obj = _safe_from_display(graph, c_node) if c_node is not None else None

    merged = list(texts)
    extra_desc: list[str] = []

    # 1. PowerplayConfirmationPopup (confirmPopup)
    cp_anc = _find_ancestor(
        ancestors,
        classes=('PowerplayConfirmationPopup',),
        names=('confirmPopup',),
    )
    if cp_anc is not None or short_cls == 'PowerplayConfirmationPopup' or node_name == 'confirmPopup':
        cp_node = node if (short_cls == 'PowerplayConfirmationPopup' or node_name == 'confirmPopup') else cp_anc[0]
        cp_obj = obj if cp_node is node else _safe_from_display(graph, cp_node)
        cp_txts = _read_refs_or_child_texts_batch(
            graph, cp_obj, cp_node, ('headingLabel', 'descriptionText'), cache, max_depth=3,
        )
        heading = cp_txts.get('headingLabel')
        if heading:
            popup_label = heading
        elif popup_label is None:
            popup_label = _pick('세력 서약 확인', 'Powerplay Confirmation')
        if cp_txts.get('descriptionText'):
            extra_desc.append(cp_txts['descriptionText'])
        return section_label, popup_label, tuple(merged), _merge_desc(description, extra_desc)

    is_defect_flow = (
        _read_fields_fast(graph, c_obj, (('_isDefectFlow', 'boolean'),), cache).get('_isDefectFlow') is True
        if c_obj is not None
        else False
    )

    in_power_list = (
        short_cls == 'PowerButton'
        or _find_ancestor(ancestors, names=('powerList',)) is not None
    )
    in_details = (
        short_cls == 'PowerDetailsDisplay'
        or _find_ancestor(ancestors, classes=('PowerDetailsDisplay',), names=('detailsContainer',)) is not None
    )
    on_pledge_btn = node_name == 'pledgeButton'

    if in_power_list and section_label is None:
        section_label = _pick('세력 목록', 'Powers')
    elif in_details and section_label is None:
        section_label = _pick('세력 상세', 'Power Details')

    if in_power_list and not merged:
        btn_txts = _read_refs_or_child_texts_batch(
            graph, obj, node, ('titleField', 'labelField', 'powerName'), cache, max_depth=2,
        )
        for fld in ('titleField', 'labelField', 'powerName'):
            if btn_txts.get(fld):
                _append_unique_text(merged, btn_txts[fld])
                break
        if not merged:
            _append_unique_text(merged, _read_string_field_fast(graph, obj, '_title', cache))

    if (in_power_list or on_pledge_btn or in_details) and (c_obj is not None or c_node is not None):
        c_nodes = _read_refs_or_child_nodes_batch(
            graph, c_obj, c_node, ('detailsContainer', 'header'), cache, max_depth=2,
        )
        det_obj, det_node = c_nodes.get('detailsContainer', (None, None))
        if det_obj is not None or det_node is not None:
            det_txts = _read_refs_or_child_texts_batch(
                graph,
                det_obj,
                det_node,
                ('defectWarning', 'defectYourPower', 'powerQuoteLabel', 'powerQuoteName', 'powerDescription'),
                cache,
                max_depth=3,
            )
            defect_warn = det_txts.get('defectWarning')
            your_power = det_txts.get('defectYourPower')
            if defect_warn:
                extra_desc.append(defect_warn)
            elif is_defect_flow and on_pledge_btn:
                extra_desc.append(_pick('기존 세력에서 전향 주의', 'Defecting from current power'))
            if in_power_list and your_power:
                _append_unique_text(merged, your_power)
            if in_power_list or on_pledge_btn:
                quote = det_txts.get('powerQuoteLabel')
                quote_by = det_txts.get('powerQuoteName')
                if quote and quote_by:
                    extra_desc.append(f'{quote} — {quote_by}')
                elif quote:
                    extra_desc.append(quote)
                if det_txts.get('powerDescription'):
                    extra_desc.append(det_txts['powerDescription'])
            if in_details and not merged and det_node is not None:
                st_texts, st_desc = _collect_structured_texts(graph, det_node, max_nodes=96)
                for st_t in st_texts[:6]:
                    _append_unique_text(merged, st_t)
                if st_desc:
                    extra_desc.append(st_desc)

    return section_label, popup_label, tuple(merged), _merge_desc(description, extra_desc)
