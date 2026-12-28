"""Stage 2 residual interactive screen extractors: Squadrons2App, CommanderLogApp, SessionReportApp, ChatWindow2App."""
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


_GENERIC_POPUP_LABELS = frozenset({
    'Popup',
    'Warning',
    'Confirm Purchase',
    'Confirmation',
    'Details',
})


def _read_squadron_header_label(
    graph: DiscoveryPacket,
    panel_node: dict,
    panel_obj: dict | None,
    cache: UISessionCache | None,
) -> str | None:
    for hfield in ('header', 'infoHeader'):
        h_obj, h_node = _read_ref_or_child_node(graph, panel_obj, panel_node, hfield, cache, max_depth=2)
        if h_obj is None and h_node is None:
            continue
        htxts = _read_refs_or_child_texts_batch(
            graph,
            h_obj,
            h_node,
            ('squadronNameLabel', 'titleLabel', 'infoLabel'),
            cache,
            max_depth=2,
        )
        parts = [
            htxts[k]
            for k in ('titleLabel', 'squadronNameLabel', 'infoLabel')
            if htxts.get(k)
        ]
        if parts:
            deduped: list[str] = []
            for p in parts:
                _append_unique(deduped, p)
            return ', '.join(deduped)
    return None


_SQUADRONS_POPUP_SPECS: tuple[tuple[tuple[str, ...], tuple[str, ...], tuple[str, str], tuple[str, ...], tuple[str, ...]], ...] = (
    (
        ('ApplicationsHomePopup',),
        ('applicationsPopup',),
        ('비행대 지원서', 'Squadron Applications'),
        ('incomingLabel', 'outgoingLabel'),
        ('incomingLabel', 'outgoingLabel'),
    ),
    (
        ('LeaderboardSquadronPopup',),
        ('leaderboardPopup',),
        ('순위표 비행대 정보', 'Leaderboard Squadron'),
        ('mainLabelTitle', 'subLabelTitle'),
        ('mainLabelTitle', 'subLabelTitle', 'squadronInfoHeader'),
    ),
    (
        ('ApplicationPopup',),
        (),
        ('지원서 상세', 'Application Details'),
        ('applicationTitle', 'commanderName'),
        ('commanderName', 'onlineStatus', 'descriptionLabel', 'blockedDescriptionLabel', 'noteLabel'),
    ),
    (
        ('RosterPopup',),
        (),
        ('멤버 관리', 'Roster Action'),
        ('titleLabel',),
        ('rankLabel', 'descriptionLabel', 'warningMessage'),
    ),
    (
        ('WarningPopup',),
        ('warningPopup',),
        ('경고', 'Warning'),
        ('titleLabel',),
        ('descriptionLabel',),
    ),
    (
        ('ConfirmPurchasePopup',),
        ('confirmPurchasePopup',),
        ('구매 확인', 'Confirm Purchase'),
        ('itemNameLbl', 'categoryLbl'),
        ('categoryLbl', 'itemNameLbl', 'itemCost', 'itemDesc'),
    ),
    (
        ('DefectingPopup',),
        ('defectingPopup',),
        ('비행대 탈퇴', 'Leave Squadron'),
        ('defectTitleLabel', 'squadronNameLabel'),
        ('squadronNameLabel', 'defectDescLabel'),
    ),
    (
        ('BankingCreditsPopup',),
        ('withdrawDepositPopup',),
        ('비행대 금고', 'Squadron Bank Credits'),
        ('title',),
        ('yourBalanceLabel', 'destinationBalanceLabel', 'warningLabel', 'transferStateLabel'),
    ),
    (
        ('BankingPopup',),
        ('bankingPopup',),
        ('비행대 금고', 'Squadron Bank'),
        ('title',),
        (),
    ),
    (
        ('DeletePermissionGroupPopup',),
        ('deletePermissionGroupPopup',),
        ('권한 그룹 삭제', 'Delete Permission Group'),
        (),
        (),
    ),
    (
        ('UnsavedPermissionChangesPopup',),
        ('unsavedPermissionChangesPopup',),
        ('저장되지 않은 변경 사항', 'Unsaved Changes'),
        (),
        (),
    ),
)


def _peek_squadrons_context(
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
) -> tuple[str | None, str | None, tuple[str, ...], str | None, bool]:
    """Extract Squadrons2App WaitPopup, management/leaderboard panels, item buttons, and popups."""
    node_name = node.get('name') or ''
    merged = list(texts)
    extra_desc: list[str] = []

    # 1. WaitPopup
    wp = (
        (node, short_cls)
        if short_cls == 'WaitPopup' or node_name == 'waitPopup'
        else _find_ancestor(ancestors, classes=('WaitPopup',), names=('waitPopup',))
    )
    if wp is not None:
        wp_node, _ = wp
        wp_obj = obj if wp_node is node else _safe_from_display(graph, wp_node)
        wait_txt = _read_ref_or_child_text(graph, wp_obj, wp_node, 'loadingLabel', cache, max_depth=2)
        if wait_txt:
            _append_unique(merged, wait_txt)
        return section_label, popup_label, tuple(merged), description, True

    # 2. Modal popups inside Squadrons2App
    for pop_classes, pop_names, (ko_lbl, en_lbl), title_fields, desc_fields in _SQUADRONS_POPUP_SPECS:
        if pop_names and short_cls not in pop_classes and node_name not in pop_names:
            pop_anc = _find_ancestor(ancestors, classes=pop_classes, names=pop_names)
        else:
            pop_anc = (
                (node, short_cls)
                if (short_cls in pop_classes or (pop_names and node_name in pop_names))
                else _find_ancestor(ancestors, classes=pop_classes)
            )
        if pop_anc is None:
            continue
        p_node, _ = pop_anc
        p_obj = obj if p_node is node else _safe_from_display(graph, p_node)
        all_fields = tuple(dict.fromkeys((*title_fields, *desc_fields)))
        ptxts = _read_refs_or_child_texts_batch(graph, p_obj, p_node, all_fields, cache, max_depth=3) if all_fields else {}
        if popup_label is None or popup_label in _GENERIC_POPUP_LABELS:
            resolved_title = next((ptxts.get(tf) for tf in title_fields if ptxts.get(tf)), None)
            popup_label = resolved_title or _pick(ko_lbl, en_lbl)
        for df in desc_fields:
            val = ptxts.get(df)
            if val and not any(val.casefold() == t.casefold() for t in merged):
                if val not in extra_desc:
                    extra_desc.append(val)
        if 'ApplicationsHomePopup' in pop_classes:
            counts = _read_fields_fast(
                graph,
                p_obj,
                (('_incomingCount', 'uint32'), ('_outgoingCount', 'uint32')),
                cache,
            ) if p_obj is not None else {}
            inc_c = counts.get('_incomingCount')
            out_c = counts.get('_outgoingCount')
            if type(inc_c) is int and inc_c >= 0:
                extra_desc.append(_t('받은 지원서 {n}건', 'Incoming {n}', n=inc_c))
            if type(out_c) is int and out_c >= 0:
                extra_desc.append(_t('보낸 지원서 {n}건', 'Outgoing {n}', n=out_c))
        if any(c in pop_classes for c in ('LeaderboardSquadronPopup', 'DeletePermissionGroupPopup')) and p_node is not None:
            _os_obj, os_node = _read_ref_or_child_node(graph, p_obj, p_node, 'optionStats', cache, max_depth=2)
            if os_node is not None:
                st_texts, _ = _collect_structured_texts(graph, os_node, max_nodes=48)
                for st in st_texts[:6]:
                    if st not in merged and st not in extra_desc:
                        extra_desc.append(st)
        break

    # 3. Item renderers / list buttons in Squadrons2App
    if short_cls == 'ApplicantManagementButton' and not merged:
        svals = _read_string_fields_fast(graph, obj, ('_commanderName', '_timeStatus'), cache)
        _append_unique(merged, svals.get('_commanderName'))
        if svals.get('_timeStatus'):
            extra_desc.append(svals['_timeStatus'])
    elif short_cls == 'SquadronApplicationInviteButton' and not merged:
        svals = _read_string_fields_fast(graph, obj, ('_squadronName', '_timeStamp'), cache)
        _append_unique(merged, svals.get('_squadronName'))
        if svals.get('_timeStamp'):
            extra_desc.append(svals['_timeStamp'])
    elif short_cls == 'BlockedCommanderButton' and not merged:
        svals = _read_string_fields_fast(graph, obj, ('_commanderName', '_blockButtonLable'), cache)
        _append_unique(merged, svals.get('_commanderName'))
        _append_unique(merged, svals.get('_blockButtonLable'))
    elif short_cls == 'LeaderboardOtherOptionButton' and not merged:
        _append_unique(merged, _read_string_field_fast(graph, obj, '_leaderboardButtonName', cache))

    # 4. Panel context: ApplicationManagementPanel / ApplicationTab / SquadronLeaderboardPanel / generic panel
    app_mgmt = _find_ancestor(ancestors, classes=('ApplicationManagementPanel',))
    if app_mgmt is not None:
        am_node, _ = app_mgmt
        am_obj = _safe_from_display(graph, am_node)
        if section_label is None:
            section_label = _read_squadron_header_label(graph, am_node, am_obj, cache) or _pick('지원서 관리', 'Application Management')
        am_txts = _read_refs_or_child_texts_batch(
            graph,
            am_obj,
            am_node,
            ('activeApplicantLabel', 'applicantNameTitle', 'onlineStatus', 'noResultsDisplay', 'noApplicationDisplay'),
            cache,
            max_depth=2,
        )
        for k in ('applicantNameTitle', 'onlineStatus'):
            if am_txts.get(k) and am_txts[k] not in merged and am_txts[k] not in extra_desc:
                extra_desc.append(am_txts[k])
        app_tab = _find_ancestor(ancestors, classes=('ApplicationTab',))
        if app_tab is not None:
            at_node, _ = app_tab
            at_obj = _safe_from_display(graph, at_node)
            at_txts = _read_refs_or_child_texts_batch(
                graph,
                at_obj,
                at_node,
                ('applicantName', 'applicationDescription'),
                cache,
                max_depth=2,
            )
            for k in ('applicantName', 'applicationDescription'):
                if at_txts.get(k) and at_txts[k] not in merged and at_txts[k] not in extra_desc:
                    extra_desc.append(at_txts[k])
            info_tab = _find_ancestor(ancestors, classes=('ApplicantInfoTab',))
            if info_tab is not None:
                it_texts, _ = _collect_structured_texts(graph, info_tab[0], max_nodes=48)
                for it in it_texts[:6]:
                    if it not in merged and it not in extra_desc:
                        extra_desc.append(it)
        if not merged:
            _append_unique(merged, am_txts.get('noResultsDisplay') or am_txts.get('noApplicationDisplay'))
        return section_label, popup_label, tuple(merged), _merge_desc(description, extra_desc), False

    lb_panel = _find_ancestor(ancestors, classes=('SquadronLeaderboardPanel',))
    if lb_panel is not None:
        lb_node, _ = lb_panel
        lb_obj = _safe_from_display(graph, lb_node)
        if section_label is None:
            section_label = _read_squadron_header_label(graph, lb_node, lb_obj, cache) or _pick('비행대 순위표', 'Squadron Leaderboards')
        lb_tabs = _read_refs_or_child_nodes_batch(
            graph,
            lb_obj,
            lb_node,
            ('leaderboardInfoTab', 'leaderboardStandingOverviewInfoTab'),
            cache,
            max_depth=2,
        )
        for tab_key in ('leaderboardInfoTab', 'leaderboardStandingOverviewInfoTab'):
            t_obj, t_node = lb_tabs.get(tab_key, (None, None))
            if t_obj is None and t_node is None:
                continue
            if t_node is not None and t_node.get('own_visible') is False:
                continue
            t_txts = _read_refs_or_child_texts_batch(
                graph, t_obj, t_node, ('tabName', 'subLabel', 'timeUpdate', 'leftButtonName'), cache, max_depth=2,
            )
            for k in ('tabName', 'subLabel', 'timeUpdate'):
                if t_txts.get(k) and t_txts[k] not in merged and t_txts[k] not in extra_desc:
                    extra_desc.append(t_txts[k])
        if not merged:
            empty_txts = _read_refs_or_child_texts_batch(
                graph, lb_obj, lb_node, ('noResultsDisplay', 'noSquadronInviteListDisplay'), cache, max_depth=2,
            )
            _append_unique(merged, empty_txts.get('noResultsDisplay') or empty_txts.get('noSquadronInviteListDisplay'))
        return section_label, popup_label, tuple(merged), _merge_desc(description, extra_desc), False

    if section_label is None:
        for anc_node, anc_cls in reversed(ancestors):
            short_anc = (anc_cls or '').rsplit('::', 1)[-1]
            if short_anc.endswith('Panel'):
                anc_obj = _safe_from_display(graph, anc_node)
                hdr = _read_squadron_header_label(graph, anc_node, anc_obj, cache)
                if hdr:
                    section_label = hdr
                break

    return section_label, popup_label, tuple(merged), _merge_desc(description, extra_desc), False


def _peek_commander_log_context(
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
    """Extract CommanderLogApp Engineers list, details, grade progress, help, and engineer popups."""
    node_name = node.get('name') or ''
    merged = list(texts)
    extra_desc: list[str] = []

    # 1. EngineerHelp popup
    help_anc = (
        (node, short_cls)
        if short_cls == 'EngineerHelp' or node_name == 'help'
        else _find_ancestor(ancestors, classes=('EngineerHelp',), names=('help',))
    )
    if help_anc is not None:
        h_node, _ = help_anc
        h_obj = obj if h_node is node else _safe_from_display(graph, h_node)
        htxts = _read_refs_or_child_texts_batch(graph, h_obj, h_node, ('heading', 'introText'), cache, max_depth=2)
        if htxts.get('heading'):
            popup_label = htxts['heading']
        elif popup_label is None or popup_label in _GENERIC_POPUP_LABELS:
            popup_label = _pick('엔지니어 도움말', 'Engineer Help')
        if htxts.get('introText') and htxts['introText'] not in merged:
            extra_desc.append(htxts['introText'])
        return section_label, popup_label, tuple(merged), _merge_desc(description, extra_desc)

    # 2. Engineer popups (PopUpEngineerModule / PopUpEngineerNotification / PopUpEngineerDialogue)
    if short_cls == 'PopUpEngineerModule' or _find_ancestor(ancestors, classes=('PopUpEngineerModule',)) is not None:
        pm_anc = (node, short_cls) if short_cls == 'PopUpEngineerModule' else _find_ancestor(ancestors, classes=('PopUpEngineerModule',))
        pm_node = pm_anc[0]
        pm_obj = obj if pm_node is node else _safe_from_display(graph, pm_node)
        pm_txts = _read_refs_or_child_texts_batch(
            graph, pm_obj, pm_node, ('labelField', 'moduleRatingLabel', 'stateField'), cache, max_depth=2,
        )
        for k in ('labelField', 'moduleRatingLabel', 'stateField'):
            _append_unique(merged, pm_txts.get(k))
        if popup_label is None or popup_label in _GENERIC_POPUP_LABELS:
            popup_label = _pick('엔지니어 개조', 'Engineer Modification')
        return section_label, popup_label, tuple(merged), _merge_desc(description, extra_desc)

    if short_cls == 'PopUpEngineerNotification' or _find_ancestor(ancestors, classes=('PopUpEngineerNotification',)) is not None:
        pn_anc = (node, short_cls) if short_cls == 'PopUpEngineerNotification' else _find_ancestor(ancestors, classes=('PopUpEngineerNotification',))
        pn_node = pn_anc[0]
        pn_obj = obj if pn_node is node else _safe_from_display(graph, pn_node)
        pn_txts = _read_refs_or_child_texts_batch(
            graph, pn_obj, pn_node, ('heading', 'textArea'), cache, max_depth=2,
        )
        if pn_txts.get('heading'):
            popup_label = pn_txts['heading']
        if pn_txts.get('textArea') and pn_txts['textArea'] not in merged:
            extra_desc.append(pn_txts['textArea'])
        return section_label, popup_label, tuple(merged), _merge_desc(description, extra_desc)

    if short_cls == 'PopUpEngineerDialogue' or _find_ancestor(ancestors, classes=('PopUpEngineerDialogue',)) is not None:
        pd_anc = (node, short_cls) if short_cls == 'PopUpEngineerDialogue' else _find_ancestor(ancestors, classes=('PopUpEngineerDialogue',))
        pd_node = pd_anc[0]
        pd_obj = obj if pd_node is node else _safe_from_display(graph, pd_node)
        dlg = _read_ref_or_child_text(graph, pd_obj, pd_node, 'dialogue', cache, max_depth=2)
        if dlg:
            extra_desc.append(dlg)
        return section_label, popup_label, tuple(merged), _merge_desc(description, extra_desc)

    # 3. Engineers root (Content.engineers)
    eng_anc = _find_ancestor(ancestors, classes=('Engineers',), names=('engineers',))
    eng_node = eng_anc[0] if eng_anc is not None else None
    eng_obj = _safe_from_display(graph, eng_node) if eng_node is not None else None

    in_list = _find_ancestor(ancestors, classes=('KnownEngineersList',), names=('knownEngineersList',)) is not None
    in_details = _find_ancestor(ancestors, classes=('EngineerDetails',), names=('engineerDetails',)) is not None

    if in_list and section_label is None:
        section_label = _pick('알려진 엔지니어', 'Known Engineers')
    elif in_details and section_label is None:
        section_label = _pick('엔지니어 상세', 'Engineer Details')

    if in_list and not merged:
        kl_node = _find_ancestor(ancestors, classes=('KnownEngineersList',), names=('knownEngineersList',))[0]
        kl_obj = _safe_from_display(graph, kl_node)
        no_res = _read_ref_or_child_text(graph, kl_obj, kl_node, 'noResults', cache, max_depth=2)
        if no_res:
            _append_unique(merged, no_res)

    if (in_list or in_details) and (eng_obj is not None or eng_node is not None):
        det_obj, det_node = _read_ref_or_child_node(graph, eng_obj, eng_node, 'engineerDetails', cache, max_depth=2)
        if det_obj is not None or det_node is not None:
            det_txts = _read_refs_or_child_texts_batch(
                graph,
                det_obj,
                det_node,
                ('engineerName', 'specialisations', 'homeworldName', 'allegianceName', 'addInfo'),
                cache,
                max_depth=2,
            )
            eng_name = det_txts.get('engineerName')
            if in_details and eng_name and section_label in (None, 'Engineer Details', '엔지니어 상세'):
                section_label = eng_name
            focused_name = merged[0] if merged else ''
            name_matches = in_details or (
                bool(eng_name and focused_name)
                and (
                    eng_name.casefold() in focused_name.casefold()
                    or focused_name.casefold() in eng_name.casefold()
                )
            )
            if name_matches:
                for fld in ('specialisations', 'homeworldName', 'allegianceName', 'addInfo'):
                    val = det_txts.get(fld)
                    if val and not any(val.casefold() == t.casefold() for t in merged) and val not in extra_desc:
                        extra_desc.append(val)

    return section_label, popup_label, tuple(merged), _merge_desc(description, extra_desc)


def _peek_session_report_context(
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
    """Extract SessionReportApp heading, stats/rewards, claimed/rejected state, and SessionPopup."""
    node_name = node.get('name') or ''
    merged = list(texts)
    extra_desc: list[str] = []

    # 1. SessionPopup
    sp_anc = (
        (node, short_cls)
        if short_cls == 'SessionPopup' or node_name == 'popup'
        else _find_ancestor(ancestors, classes=('SessionPopup',), names=('popup',))
    )
    if sp_anc is not None:
        sp_node, _ = sp_anc
        sp_obj = obj if sp_node is node else _safe_from_display(graph, sp_node)
        heading = _read_ref_or_child_text(graph, sp_obj, sp_node, 'headingLabel', cache, max_depth=2)
        if heading:
            popup_label = heading
        elif popup_label is None or popup_label in _GENERIC_POPUP_LABELS:
            popup_label = _pick('세션 보고서 상세', 'Session Report Details')
        _dp_obj, dp_node = _read_ref_or_child_node(graph, sp_obj, sp_node, 'datapane', cache, max_depth=2)
        if dp_node is not None:
            dp_texts, _ = _collect_structured_texts(graph, dp_node, max_nodes=64)
            for dt in dp_texts[:8]:
                if dt not in merged and dt not in extra_desc:
                    extra_desc.append(dt)
        return section_label, popup_label, tuple(merged), _merge_desc(description, extra_desc)

    # 2. SessionReport main container
    sr_anc = _find_ancestor(ancestors, classes=('SessionReport',), names=('sessionReport',))
    if sr_anc is not None:
        sr_node, _ = sr_anc
        sr_obj = _safe_from_display(graph, sr_node)
        sr_nodes = _read_refs_or_child_nodes_batch(
            graph,
            sr_obj,
            sr_node,
            ('sessionHeading', 'claimedRejectedLabel', 'sessionStats', 'sessionRewards'),
            cache,
            max_depth=2,
        )
        sh_obj, sh_node = sr_nodes.get('sessionHeading', (None, None))
        if sh_node is not None:
            sh_texts, _ = _collect_structured_texts(graph, sh_node, max_nodes=16)
            if sh_texts and section_label is None:
                section_label = ' '.join(sh_texts[:2])
        elif sh_obj is not None and isinstance(sh_obj.get('text'), str) and section_label is None:
            section_label = _clean_text_token(sh_obj['text'])
        if section_label is None:
            section_label = _pick('세션 보고서', 'Session Report')

        cr_obj, cr_node = sr_nodes.get('claimedRejectedLabel', (None, None))
        if cr_node is not None:
            cr_texts, _ = _collect_structured_texts(graph, cr_node, max_nodes=8)
            for ct in cr_texts:
                if ct not in merged and ct not in extra_desc:
                    extra_desc.append(ct)
        elif cr_obj is not None and isinstance(cr_obj.get('text'), str):
            tok = _clean_text_token(cr_obj['text'])
            if tok and tok not in merged:
                extra_desc.append(tok)

        if short_cls == 'StatsItemRenderer' and not merged:
            st_texts, _ = _collect_structured_texts(graph, node, max_nodes=16)
            for st in st_texts:
                _append_unique(merged, st)
        elif _find_ancestor(ancestors, names=('buttonMenu',)) is not None:
            for pane_key in ('sessionStats', 'sessionRewards'):
                _po, pn = sr_nodes.get(pane_key, (None, None))
                if pn is not None:
                    ptxts, _ = _collect_structured_texts(graph, pn, max_nodes=48)
                    for pt in ptxts[:4]:
                        if pt not in merged and pt not in extra_desc:
                            extra_desc.append(pt)

    return section_label, popup_label, tuple(merged), _merge_desc(description, extra_desc)


def _peek_chat_window2_context(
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
) -> tuple[str | None, str | None, tuple[str, ...], str | None, bool | None]:
    """Extract ChatWindow2App active channel state, ChatMessagePopup, and unread message notice."""
    node_name = node.get('name') or ''
    merged = list(texts)
    extra_desc: list[str] = []
    extra_toggled: bool | None = None

    # 1. ChatMessagePopup (TextChatPanel.popup)
    cmp_anc = (
        (node, short_cls)
        if short_cls == 'ChatMessagePopup'
        else _find_ancestor(ancestors, classes=('ChatMessagePopup',))
    )
    if cmp_anc is None and _find_ancestor(ancestors, classes=('TextChatPanel',), names=('textChatPanel',)) is not None:
        cmp_anc = (node, short_cls) if node_name == 'popup' else _find_ancestor(ancestors, names=('popup',))
    if cmp_anc is not None:
        cp_node, _ = cmp_anc
        cp_obj = obj if cp_node is node else _safe_from_display(graph, cp_node)
        cmdr = _read_ref_or_child_text(graph, cp_obj, cp_node, 'commanderName', cache, max_depth=2)
        if cmdr:
            popup_label = cmdr
        elif popup_label is None or popup_label in _GENERIC_POPUP_LABELS:
            popup_label = _pick('메시지 옵션', 'Message Options')

    # 2. ChannelButton: labelField + active channel state
    if short_cls == 'ChannelButton':
        if not merged:
            lbl = _read_ref_or_child_text(graph, obj, node, 'labelField', cache, max_depth=2)
            _append_unique(merged, lbl)
        is_cur = _read_fields_fast(graph, obj, (('_isCurrentChannel', 'boolean'),), cache).get('_isCurrentChannel')
        if is_cur is True:
            extra_toggled = True
        notif = _read_ref_or_child_text(graph, obj, node, 'notification', cache, max_depth=2)
        if notif and notif not in merged:
            extra_desc.append(_t('새 메시지 {n}', 'Unread {n}', n=notif))

    # 3. TextChatPanel context (currentChannel & LogStack unread notices)
    tcp_anc = _find_ancestor(ancestors, classes=('TextChatPanel',), names=('textChatPanel',))
    if tcp_anc is not None:
        tcp_node, _ = tcp_anc
        tcp_obj = _safe_from_display(graph, tcp_node)
        if section_label is None:
            ch_txt = _read_ref_or_child_text(graph, tcp_obj, tcp_node, 'currentChannel', cache, max_depth=2)
            if ch_txt:
                section_label = ch_txt
            elif tcp_obj is not None:
                pname = _clean_text_token(_read_string_field_fast(graph, tcp_obj, '_panelName', cache))
                if pname:
                    section_label = pname
        cw_obj, cw_node = _read_ref_or_child_node(graph, tcp_obj, tcp_node, 'chatWindow', cache, max_depth=2)
        if cw_obj is not None or cw_node is not None:
            ls_obj, ls_node = _read_ref_or_child_node(graph, cw_obj, cw_node, 'logStack', cache, max_depth=2)
            if ls_obj is not None or ls_node is not None:
                nm_txt = _read_ref_or_child_text(graph, ls_obj, ls_node, 'newMessages', cache, max_depth=3)
                if nm_txt and nm_txt not in merged:
                    extra_desc.append(nm_txt)
                elif ls_obj is not None:
                    unread = _read_fields_fast(
                        graph, ls_obj, (('_numUnreadMessages', 'int32'),), cache,
                    ).get('_numUnreadMessages')
                    if type(unread) is int and unread > 0:
                        extra_desc.append(_t('읽지 않은 메시지 {n}개', '{n} unread messages', n=unread))

    return section_label, popup_label, tuple(merged), _merge_desc(description, extra_desc), extra_toggled
