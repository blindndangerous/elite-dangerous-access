"""StationContactApp Interstellar Factors (TransactionCentreLayout) and Material Trader (RefineryContact*) readers."""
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
    _read_refs_or_child_texts_batch,
    _read_string_fields_fast,
)


def _append_unique(items: list[str], candidate: str | None) -> None:
    cleaned = _clean_text_token(candidate) if isinstance(candidate, str) else None
    if not cleaned:
        return
    cf = cleaned.casefold()
    if any(existing.casefold() == cf for existing in items):
        return
    items.append(cleaned)


def _peek_refinery_option_button(
    graph: DiscoveryPacket,
    btn_node: dict,
    btn_obj: dict | None,
    texts: tuple[str, ...],
    description: str | None,
    cache: UISessionCache | None,
) -> tuple[tuple[str, ...], str | None]:
    """Read Material Trader RefineryOptionButton input/output names, amounts, and exchange ratio."""
    slot_vals = _read_string_fields_fast(
        graph,
        btn_obj,
        ('_inputName', '_inputAmount', '_inputRatio', '_outputRatio', '_outputAmount', '_outputName'),
        cache,
    ) if btn_obj is not None else {}

    in_name = _clean_text_token(slot_vals.get('_inputName'))
    in_amt = _clean_text_token(slot_vals.get('_inputAmount'))
    in_ratio = _clean_text_token(slot_vals.get('_inputRatio'))
    out_ratio = _clean_text_token(slot_vals.get('_outputRatio'))
    out_amt = _clean_text_token(slot_vals.get('_outputAmount'))
    out_name = _clean_text_token(slot_vals.get('_outputName'))

    if not (in_name or out_name or in_ratio or out_ratio):
        skin_txts = _read_refs_or_child_texts_batch(
            graph,
            btn_obj,
            btn_node,
            (
                'inputNameLabel',
                'inputAmountLabel',
                'inputRatioLabel',
                'outputRatioLabel',
                'outputAmountLabel',
                'outputNameLabel',
            ),
            cache,
            max_depth=3,
        )
        in_name = in_name or skin_txts.get('inputNameLabel')
        in_amt = in_amt or skin_txts.get('inputAmountLabel')
        in_ratio = in_ratio or skin_txts.get('inputRatioLabel')
        out_ratio = out_ratio or skin_txts.get('outputRatioLabel')
        out_amt = out_amt or skin_txts.get('outputAmountLabel')
        out_name = out_name or skin_txts.get('outputNameLabel')

    if not (in_name or out_name):
        return texts, description

    merged = list(texts)
    in_side = f'{in_name} ({in_amt})' if (in_name and in_amt) else (in_name or in_amt or '')
    out_side = f'{out_name} ({out_amt})' if (out_name and out_amt) else (out_name or out_amt or '')
    if in_side and out_side:
        merged = [_t('{0} -> {1}', '{0} -> {1}', in_side, out_side)]
    elif out_side:
        _append_unique(merged, out_side)
    elif in_side:
        _append_unique(merged, in_side)

    extra_desc: list[str] = []
    if in_ratio and out_ratio:
        extra_desc.append(_t('교환 비율 {0}:{1}', 'Ratio {0}:{1}', in_ratio, out_ratio))
    return tuple(merged), _merge_desc(description, extra_desc)


def _peek_refinery_popup(
    graph: DiscoveryPacket,
    popup_node: dict,
    popup_obj: dict | None,
    popup_label: str | None,
    texts: tuple[str, ...],
    description: str | None,
    cache: UISessionCache | None,
) -> tuple[str | None, tuple[str, ...], str | None]:
    """Read Material Trader RefineryPopup material labels, ratios, output amount, and cargo/capacity."""
    if popup_label is None:
        popup_label = _pick('재료 교환', 'Material Exchange')

    ptxts = _read_refs_or_child_texts_batch(
        graph,
        popup_obj,
        popup_node,
        (
            'inputCategoryLabel',
            'inputItemLabel',
            'outputCategoryLabel',
            'outputItemLabel',
            'inputRatio',
            'outputRatio',
            'outputAmount',
            'capacityLabel',
            'cargoLabel',
        ),
        cache,
        max_depth=3,
    )
    in_item = ptxts.get('inputItemLabel')
    out_item = ptxts.get('outputItemLabel')
    in_cat = ptxts.get('inputCategoryLabel')
    out_cat = ptxts.get('outputCategoryLabel')
    in_ratio = ptxts.get('inputRatio')
    out_ratio = ptxts.get('outputRatio')
    out_amt = ptxts.get('outputAmount')
    cap_lbl = ptxts.get('capacityLabel')
    cargo_lbl = ptxts.get('cargoLabel')

    if (not in_ratio or not out_ratio) and popup_obj is not None:
        rvals = _read_fields_fast(
            graph,
            popup_obj,
            (('_inputRatio', 'int32'), ('_outputRatio', 'int32')),
            cache,
        )
        if not in_ratio and type(rvals.get('_inputRatio')) is int and rvals['_inputRatio'] > 0:
            in_ratio = str(rvals['_inputRatio'])
        if not out_ratio and type(rvals.get('_outputRatio')) is int and rvals['_outputRatio'] > 0:
            out_ratio = str(rvals['_outputRatio'])

    summary: list[str] = []
    in_label = f'{in_item} ({in_cat})' if (in_item and in_cat and in_cat.casefold() != in_item.casefold()) else (in_item or in_cat)
    out_label = f'{out_item} ({out_cat})' if (out_item and out_cat and out_cat.casefold() != out_item.casefold()) else (out_item or out_cat)
    if in_label and out_label:
        summary.append(_t('{0} -> {1}', '{0} -> {1}', in_label, out_label))
    elif out_label or in_label:
        summary.append(out_label or in_label or '')
    if in_ratio and out_ratio:
        summary.append(_t('교환 비율 {0}:{1}', 'Ratio {0}:{1}', in_ratio, out_ratio))
    if out_amt:
        summary.append(_t('획득 수량 {amount}', 'Output {amount}', amount=out_amt))
    if cap_lbl:
        summary.append(cap_lbl)
    if cargo_lbl and cargo_lbl != cap_lbl:
        summary.append(cargo_lbl)

    filtered_desc = [part for part in summary if part and part not in texts]
    return popup_label, texts, _merge_desc(description, filtered_desc)


def _peek_transaction_centre_context(
    graph: DiscoveryPacket,
    node: dict,
    short_cls: str,
    ancestors: tuple[tuple[dict, str | None], ...],
    section_label: str | None,
    texts: tuple[str, ...],
    description: str | None,
    cache: UISessionCache | None,
) -> tuple[str | None, tuple[str, ...], str | None]:
    """Read TransactionCentreLayout (Interstellar Factors) confirmation and jurisdiction context."""
    tc = _find_ancestor(ancestors, classes=('TransactionCentreLayout',))
    if tc is None:
        return section_label, texts, description

    tc_node, _ = tc
    tc_obj = _safe_from_display(graph, tc_node)

    if section_label is None:
        section_label = _pick('성간 중개소', 'Interstellar Factors')

    node_name = node.get('name') or ''
    merged = list(texts)
    extra_desc: list[str] = []

    # ConfirmationDataDisplay / ConfirmationContainer inside TransactionCentreLayout
    cdd = _find_ancestor(ancestors, classes=('ConfirmationDataDisplay', 'ConfirmationContainer'))
    if cdd is not None or _find_ancestor(ancestors, names=('confirmationContainer',)) is not None:
        cdd_node = cdd[0] if cdd is not None else None
        if cdd_node is None and (tc_obj is not None or tc_node is not None):
            _cc_obj, cc_node = _read_ref_or_child_node(
                graph, tc_obj, tc_node, 'confirmationContainer', cache, max_depth=2,
            )
            cdd_node = cc_node
        if cdd_node is not None:
            cdd_obj = _safe_from_display(graph, cdd_node)
            disp_obj, disp_node = _read_ref_or_child_node(
                graph, cdd_obj, cdd_node, 'confirmationDisplay', cache, max_depth=2,
            )
            target_obj = disp_obj if (disp_obj is not None or disp_node is not None) else cdd_obj
            target_node = disp_node if (disp_obj is not None or disp_node is not None) else cdd_node
            title_txt = _read_ref_or_child_text(
                graph, target_obj, target_node, 'titleField', cache, max_depth=2,
            )
            if title_txt and not any(title_txt.casefold() == t.casefold() for t in merged):
                extra_desc.append(title_txt)
            if target_node is not None:
                st_texts, st_desc = _collect_structured_texts(graph, target_node, max_nodes=48)
                for st_t in st_texts[:6]:
                    if st_t not in merged and st_t not in extra_desc:
                        extra_desc.append(st_t)
                if st_desc and st_desc not in extra_desc:
                    extra_desc.append(st_desc)

    # BaseConfirmationButton confirmation/cancel/locked states
    btn_obj = _safe_from_display(graph, node)
    if btn_obj is not None:
        if not merged:
            conf_str = _clean_text_token(_read_string_field_fast(graph, btn_obj, '_confirmationString', cache))
            if conf_str:
                _append_unique(merged, conf_str)
        conf_vals = _read_fields_fast(
            graph,
            btn_obj,
            (('_locked', 'boolean'), ('_preSelecting', 'boolean')),
            cache,
        )
        if conf_vals.get('_locked') is True:
            _append_unique(merged, _pick('잠김', 'Locked'))

    if short_cls in ('JurisdictionButton', 'ContactButton') and not merged and node_name:
        _append_unique(merged, node_name)

    return section_label, tuple(merged), _merge_desc(description, extra_desc)


def _peek_refinery_and_transaction_context(
    graph: DiscoveryPacket,
    node: dict,
    short_cls: str,
    ancestors: tuple[tuple[dict, str | None], ...],
    section_label: str | None,
    texts: tuple[str, ...],
    description: str | None,
    cache: UISessionCache | None,
) -> tuple[str | None, tuple[str, ...], str | None]:
    """Extract StationContactApp TransactionCentreLayout (Interstellar Factors) & RefineryContact* (Material Trader)."""
    # 1. Material Trader RefineryPopup
    rp = (
        (node, short_cls)
        if short_cls == 'RefineryPopup' or (node.get('name') or '') == 'refineryPopup'
        else _find_ancestor(ancestors, classes=('RefineryPopup',), names=('refineryPopup',))
    )
    if rp is not None:
        rp_node, _ = rp
        rp_obj = _safe_from_display(graph, rp_node)
        pop_lbl, pop_texts, pop_desc = _peek_refinery_popup(
            graph, rp_node, rp_obj, None, texts, description, cache,
        )
        if section_label is None:
            section_label = pop_lbl
        return section_label, pop_texts, pop_desc

    # 2. Material Trader RefineryOptionButton & RefineryContactExchangeMaterialsPanel
    ref_panel = _find_ancestor(
        ancestors,
        classes=('RefineryContactExchangeMaterialsPanel', 'RefineryContactPanel'),
    )
    opt_anc = (
        (node, short_cls)
        if short_cls == 'RefineryOptionButton'
        else _find_ancestor(ancestors, classes=('RefineryOptionButton',))
    )
    if ref_panel is not None or opt_anc is not None:
        if section_label is None:
            section_label = _pick('재료 교환상', 'Material Trader')
        if opt_anc is not None:
            opt_node, _ = opt_anc
            opt_obj = _safe_from_display(graph, opt_node)
            texts, description = _peek_refinery_option_button(
                graph, opt_node, opt_obj, texts, description, cache,
            )
        elif ref_panel is not None and not texts:
            rp_node, _ = ref_panel
            rp_obj = _safe_from_display(graph, rp_node)
            leg_obj, leg_node = _read_ref_or_child_node(
                graph, rp_obj, rp_node, 'legendContainer', cache, max_depth=2,
            )
            if leg_node is not None:
                leg_texts, _ = _collect_structured_texts(graph, leg_node, max_nodes=24)
                if leg_texts:
                    description = _merge_desc(description, list(leg_texts[:4]))
        return section_label, texts, description

    # 3. Interstellar Factors TransactionCentreLayout
    if _find_ancestor(ancestors, classes=('TransactionCentreLayout',)) is not None:
        return _peek_transaction_centre_context(
            graph, node, short_cls, ancestors, section_label, texts, description, cache,
        )

    # 4. MaterialTransferConfirmationButton (Tech Broker / Material Exchange confirmation row)
    mtb = (
        (node, short_cls)
        if short_cls == 'MaterialTransferConfirmationButton'
        else _find_ancestor(ancestors, classes=('MaterialTransferConfirmationButton',))
    )
    if mtb is not None:
        mtb_node, _ = mtb
        mtb_obj = _safe_from_display(graph, mtb_node)
        if mtb_obj is not None:
            mvals = _read_fields_fast(
                graph,
                mtb_obj,
                (('_numAvailable', 'uint32'), ('_toHandIn', 'uint32')),
                cache,
            )
            avail = mvals.get('_numAvailable')
            hand_in = mvals.get('_toHandIn')
            if type(avail) is int and type(hand_in) is int and hand_in > 0:
                description = _merge_desc(
                    description,
                    [_t('보유 {avail} / 필요 {req}', 'Available {avail} / Required {req}', avail=avail, req=hand_in)],
                )
        return section_label, texts, description

    return section_label, texts, description
