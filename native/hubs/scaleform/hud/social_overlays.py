"""Read-only Scaleform non-interactive social/text HUD overlay readers.

Covers ``CockpitWingPanelApp``, ``VoiceChatPanelApp``, and ``TextDisplayApp`` while
keeping all three registered in ``NON_UI_HUD_APPS`` so ambient HUD overlays never
steal UI focus.
"""
from __future__ import annotations

from dataclasses import dataclass
import math

from elite_access.native_client import NativeReadError
from native.collector.packet_session import Limits, PacketAnchorChanged, identity_key, number
from native.hubs.scaleform._i18n import _pick, _t
from native.hubs.scaleform.constants import is_scaleform_build_supported
from native.hubs.scaleform.discovery_packet import DiscoveryPacket
from native.hubs.scaleform.dom import (
    _clean_hud_text,
    _collect_named_texts,
    _display_node_for_ref,
    _read_ref_or_child_node,
    _read_ref_or_child_text,
    _safe_from_display,
)
from native.hubs.scaleform.labels import _short_class_name
from native.hubs.scaleform.memory import _cached_class_name, _read_field_fast, _read_reference_fast
from native.hubs.scaleform.models import UIReadAborted, UISessionCache
from native.hubs.scaleform.resources import (
    _finish_packet,
    _read_registered_resources_fast,
    _read_resource_chain_fast,
    _sort_resources_for_classes,
    _validate_group_non_target_holders,
)
from native.hubs.scaleform.scheduler_discovery import read_ui_scheduler_components
from native.hubs.scaleform.watch_reads import ModuleWatchReads


_SOCIAL_OVERLAY_APP_CLASSES = frozenset({
    'CockpitWingPanelApp',
    'VoiceChatPanelApp',
    'TextDisplayApp',
})


@dataclass(frozen=True, slots=True)
class WingMemberSnapshot:
    slot: str
    commander_name: str | None
    target_name: str | None = None
    interdicting: bool = False
    interdicted: bool = False


@dataclass(frozen=True, slots=True)
class WingPanelSnapshot:
    visible: bool
    members: tuple[WingMemberSnapshot, ...] = ()
    leaving_timer: str | None = None
    validated: bool = True


@dataclass(frozen=True, slots=True)
class VoiceChatSnapshot:
    visible: bool
    num_players: int | None = None
    members: tuple[str, ...] = ()
    validated: bool = True


@dataclass(frozen=True, slots=True)
class TextDisplaySnapshot:
    visible: bool
    texts: tuple[str, ...] = ()
    validated: bool = True


@dataclass(frozen=True, slots=True)
class SocialOverlaysSnapshot:
    wing: WingPanelSnapshot | None = None
    voice_chat: VoiceChatSnapshot | None = None
    text_display: TextDisplaySnapshot | None = None
    validated: bool = True
    elapsed_ms: int = 0
    request_count: int = 0


def _read_wing_member(
    graph: DiscoveryPacket,
    slot_name: str,
    wing_obj: dict | None,
    wing_node: dict | None,
    cache: UISessionCache | None,
) -> WingMemberSnapshot | None:
    if wing_node is not None and wing_node.get('own_visible') is False:
        return None
    if wing_obj is not None and wing_obj.get('own_visible') is False:
        return None

    nai_obj, nai_node = _read_ref_or_child_node(graph, wing_obj, wing_node, 'nameAndIcon', cache, max_depth=2)
    cmdr_name = _read_ref_or_child_text(graph, nai_obj, nai_node, 'wingname', cache, max_depth=2)
    if not cmdr_name and nai_node is not None:
        for _fn, raw in _collect_named_texts(graph, nai_node, max_nodes=8):
            tok = _clean_hud_text(raw)
            if tok and not tok.startswith('$'):
                cmdr_name = tok
                break

    ts_obj, ts_node = _read_ref_or_child_node(graph, wing_obj, wing_node, 'targetSelection', cache, max_depth=2)
    target_name: str | None = None
    if ts_node is None or ts_node.get('own_visible') is not False:
        target_name = _read_ref_or_child_text(graph, ts_obj, ts_node, 'target', cache, max_depth=2)

    int_obj, int_node = _read_ref_or_child_node(graph, wing_obj, wing_node, 'interdiction', cache, max_depth=2)
    interdicting = False
    interdicted = False
    if (int_obj is not None or int_node is not None) and (int_node is None or int_node.get('own_visible') is not False):
        win_obj, win_node = _read_ref_or_child_node(graph, int_obj, int_node, 'win', cache, max_depth=2)
        lose_obj, lose_node = _read_ref_or_child_node(graph, int_obj, int_node, 'lose', cache, max_depth=2)
        if (win_node is not None and win_node.get('own_visible') is True) or (
            win_obj is not None and win_obj.get('own_visible') is True
        ):
            interdicting = True
        if (lose_node is not None and lose_node.get('own_visible') is True) or (
            lose_obj is not None and lose_obj.get('own_visible') is True
        ):
            interdicted = True

    if not (cmdr_name or target_name or interdicting or interdicted):
        return None
    return WingMemberSnapshot(
        slot=slot_name,
        commander_name=cmdr_name,
        target_name=target_name,
        interdicting=interdicting,
        interdicted=interdicted,
    )


def _normalize_root_node(root_node: dict) -> dict:
    """Ensure a root display node carries ``path`` for MenuPacket traversal."""
    return root_node if 'path' in root_node else {**root_node, 'path': []}


def read_wing_panel_from_graph(
    graph: DiscoveryPacket,
    root_obj: dict,
    root_node: dict,
    cache: UISessionCache | None = None,
) -> WingPanelSnapshot:
    """Read ``CockpitWingPanelApp._content.wing0..2`` wingman status read-only."""
    root_node = _normalize_root_node(root_node)
    if root_node.get('own_visible') is False or root_obj.get('own_visible') is False:
        return WingPanelSnapshot(visible=False)

    content_obj, content_node = _read_ref_or_child_node(graph, root_obj, root_node, '_content', cache, max_depth=2)
    if content_obj is None and content_node is None:
        content_obj, content_node = _read_ref_or_child_node(graph, root_obj, root_node, 'content', cache, max_depth=2)
    if content_obj is None and content_node is None:
        return WingPanelSnapshot(visible=False)
    if (content_node is not None and content_node.get('own_visible') is False) or (
        content_obj is not None and content_obj.get('own_visible') is False
    ):
        return WingPanelSnapshot(visible=False)

    members: list[WingMemberSnapshot] = []
    for slot_name in ('wing0', 'wing1', 'wing2'):
        w_obj, w_node = _read_ref_or_child_node(graph, content_obj, content_node, slot_name, cache, max_depth=2)
        if w_obj is None and w_node is None:
            continue
        member = _read_wing_member(graph, slot_name, w_obj, w_node, cache)
        if member is not None:
            members.append(member)

    leaving_timer = _read_ref_or_child_text(graph, content_obj, content_node, 'leavingTimer', cache, max_depth=2)
    return WingPanelSnapshot(
        visible=bool(members or leaving_timer),
        members=tuple(members),
        leaving_timer=leaving_timer,
        validated=True,
    )


def read_voice_chat_from_graph(
    graph: DiscoveryPacket,
    root_obj: dict,
    root_node: dict,
    cache: UISessionCache | None = None,
) -> VoiceChatSnapshot:
    """Read ``VoiceChatPanelApp._content.chatPanel`` active voice speakers read-only."""
    root_node = _normalize_root_node(root_node)
    if root_node.get('own_visible') is False or root_obj.get('own_visible') is False:
        return VoiceChatSnapshot(visible=False, num_players=0)

    content_obj, content_node = _read_ref_or_child_node(graph, root_obj, root_node, '_content', cache, max_depth=2)
    if content_obj is None and content_node is None:
        content_obj, content_node = _read_ref_or_child_node(graph, root_obj, root_node, 'content', cache, max_depth=2)
    if content_obj is None and content_node is None:
        return VoiceChatSnapshot(visible=False, num_players=0)
    if (content_node is not None and content_node.get('own_visible') is False) or (
        content_obj is not None and content_obj.get('own_visible') is False
    ):
        return VoiceChatSnapshot(visible=False, num_players=0)

    cp_obj, cp_node = _read_ref_or_child_node(graph, content_obj, content_node, 'chatPanel', cache, max_depth=2)
    if cp_obj is None and cp_node is None:
        return VoiceChatSnapshot(visible=False, num_players=0)
    if (cp_node is not None and cp_node.get('own_visible') is False) or (
        cp_obj is not None and cp_obj.get('own_visible') is False
    ):
        return VoiceChatSnapshot(visible=False, num_players=0)

    num_players = _read_field_fast(graph, cp_obj, '_numPlayers', 'int32', cache) if cp_obj is not None else None
    list_obj, list_node = _read_ref_or_child_node(graph, cp_obj, cp_node, 'listContainer', cache, max_depth=2)
    if list_node is None and list_obj is None:
        list_obj, list_node = _read_ref_or_child_node(graph, cp_obj, cp_node, 'container', cache, max_depth=2)
    scan_node = list_node or cp_node

    members: list[str] = []
    seen: set[str] = set()
    if scan_node is not None:
        queue = [scan_node]
        visited: set[int] = set()
        while queue and len(visited) < 48:
            cur = queue.pop(0)
            addr = cur['address']
            if addr in visited or cur.get('own_visible') is False:
                continue
            visited.add(addr)
            if addr != scan_node['address']:
                cur_obj = _safe_from_display(graph, cur)
                cur_cls = _short_class_name(_cached_class_name(graph, cur_obj, cache)) if cur_obj is not None else ''
                if cur_cls == 'ChatMemberItemRenderer' or cur.get('name') == 'commanderNameLabel':
                    name_txt = _read_ref_or_child_text(
                        graph, cur_obj, cur, 'commanderNameLabel', cache, max_depth=2,
                    )
                    if not name_txt:
                        for _fn, raw in _collect_named_texts(graph, cur, max_nodes=8):
                            tok = _clean_hud_text(raw)
                            if tok and not tok.startswith('$'):
                                name_txt = tok
                                break
                    if name_txt and name_txt.casefold() not in seen:
                        seen.add(name_txt.casefold())
                        members.append(name_txt)
                    continue
            if cur.get('kind') == 'container':
                try:
                    for ch in graph.menu.children(cur)[:24]:
                        if ch['address'] not in visited:
                            queue.append(ch)
                except (NativeReadError, UIReadAborted, PacketAnchorChanged):
                    raise
                except Exception:
                    pass

    eff_num = num_players if type(num_players) is int and num_players >= 0 else len(members)
    return VoiceChatSnapshot(
        visible=bool(members or (type(num_players) is int and num_players > 0)),
        num_players=eff_num,
        members=tuple(members),
        validated=True,
    )


def read_text_display_from_graph(
    graph: DiscoveryPacket,
    root_obj: dict,
    root_node: dict,
    cache: UISessionCache | None = None,
) -> TextDisplaySnapshot:
    """Read ``TextDisplayApp`` directly from root display children / ``_textAreaTable`` (no ``_content``)."""
    root_node = _normalize_root_node(root_node)
    if root_node.get('own_visible') is False or root_obj.get('own_visible') is False:
        return TextDisplaySnapshot(visible=False)

    texts: list[str] = []
    seen: set[str] = set()
    for _fn, raw in _collect_named_texts(graph, root_node, max_nodes=48):
        tok = _clean_hud_text(raw)
        if tok and not tok.startswith('$') and tok.casefold() not in seen:
            seen.add(tok.casefold())
            texts.append(tok)

    if not texts:
        ta_ref = _read_reference_fast(graph, root_obj, '_textAreaTable', cache)
        if ta_ref is not None and ta_ref.get('own_visible') is not False:
            ta_node = _display_node_for_ref(graph, ta_ref)
            if ta_node is not None and ta_node.get('own_visible') is not False:
                for _fn, raw in _collect_named_texts(graph, ta_node, max_nodes=48):
                    tok = _clean_hud_text(raw)
                    if tok and not tok.startswith('$') and tok.casefold() not in seen:
                        seen.add(tok.casefold())
                        texts.append(tok)

    return TextDisplaySnapshot(
        visible=bool(texts),
        texts=tuple(texts),
        validated=True,
    )


def format_wing_panel_summary(snap: WingPanelSnapshot | None, *, lang: str | None = None) -> str | None:
    if snap is None or not snap.visible:
        return None
    leaving_timer = snap.leaving_timer.strip() if isinstance(snap.leaving_timer, str) else ''
    if not snap.members:
        if leaving_timer:
            return _t('윙 이탈 {timer}', 'Wing leaving {timer}', timer=leaving_timer, lang=lang)
        return None
    parts: list[str] = []
    for member in snap.members:
        desc = member.commander_name or member.slot
        if member.target_name:
            desc = _t('{cmdr} (대상: {target})', '{cmdr} (target: {target})', cmdr=desc, target=member.target_name, lang=lang)
        if member.interdicting:
            desc = f'{desc}, ' + _pick('차단 시도 중', 'interdicting', lang=lang)
        elif member.interdicted:
            desc = f'{desc}, ' + _pick('차단당하는 중', 'being interdicted', lang=lang)
        parts.append(desc)
    text = ', '.join(parts)
    if leaving_timer:
        text = _t('{members}, 이탈 {timer}', '{members}, leaving {timer}', members=text, timer=leaving_timer, lang=lang)
    return text


def format_voice_chat_summary(snap: VoiceChatSnapshot | None, *, lang: str | None = None) -> str | None:
    if snap is None or not snap.visible:
        return None
    if snap.members:
        return _t('음성 채팅: {names}', 'Voice chat: {names}', names=', '.join(snap.members), lang=lang)
    if type(snap.num_players) is int and snap.num_players > 0:
        return _t('음성 채팅 참여자 {count}명', 'Voice chat: {count} active', count=snap.num_players, lang=lang)
    return None


def format_text_display_summary(snap: TextDisplaySnapshot | None) -> str | None:
    if snap is None or not snap.visible or not snap.texts:
        return None
    return ', '.join(snap.texts)


def read_social_overlays_hud(
    session,
    *,
    game: dict,
    cache: UISessionCache | None = None,
    limits: Limits | None = None,
) -> SocialOverlaysSnapshot | None:
    """Read live ``CockpitWingPanelApp``, ``VoiceChatPanelApp``, and ``TextDisplayApp`` read-only."""
    if (hasattr(session, 'game') and identity_key(session.game) != identity_key(game)) or not is_scaleform_build_supported(
        getattr(session, 'build_id', None)
    ):
        return None

    if cache is not None and cache.module_base != session.module_base:
        cache.clear(session.module_base)

    limits = limits or Limits(max_requests=2500, max_seconds=1.0, max_nodes=256, max_depth=16, max_children=64)
    io = ModuleWatchReads(session, limits, emit=None)
    io.pending_late_texts = []
    io.pending_text_validators = []

    if getattr(session, 'supports_fast_packet', False) is True:
        session.begin(limits.max_requests, math.ceil(limits.max_seconds * 1000), fast=True)
    else:
        session.begin(limits.max_requests, math.ceil(limits.max_seconds * 1000))

    wing_snap: WingPanelSnapshot | None = None
    voice_snap: VoiceChatSnapshot | None = None
    text_snap: TextDisplaySnapshot | None = None
    found_any = False
    packet_end = None
    failed = False

    try:
        registry = read_ui_scheduler_components(
            io.read,
            io.module_read,
            build_id=session.build_id,
            module_base=session.module_base,
            recheck=False,
        )
        seen_res: set[int] = set()
        for comp in registry['components']:
            group = _read_registered_resources_fast(io, session.module_base, comp)
            if not group.get('settled', True):
                continue
            mgr = number(group['manager'])
            verified_holders = _validate_group_non_target_holders(
                io, cache, group['resources'], _SOCIAL_OVERLAY_APP_CLASSES, seen_res,
            )
            for row in _sort_resources_for_classes(group['resources'], cache, _SOCIAL_OVERLAY_APP_CLASSES):
                res = number(row['resource'])
                if res in seen_res:
                    continue
                seen_res.add(res)
                if cache is not None and verified_holders and res in verified_holders:
                    pre_cls = cache.get_resource_class(res)
                    if pre_cls is not None and pre_cls not in _SOCIAL_OVERLAY_APP_CLASSES:
                        continue
                graph = DiscoveryPacket(io, session.module_base)
                try:
                    chain = _read_resource_chain_fast(
                        io, session.module_base, res, number(row['node']) + 16, mgr,
                    )
                    root_addr = number(chain['root'])
                    holder_addr = number(chain['holder']) if 'holder' in chain else None
                    if cache is not None:
                        prev_root = cache.resource_roots.get(res)
                        prev_holder = cache.resource_holders.get(res)
                        if (
                            (prev_root is not None and prev_root != root_addr)
                            or (prev_holder is not None and holder_addr is not None and prev_holder != holder_addr)
                        ):
                            cache.invalidate_resource(res, clear_traits=True)
                        cached_cls = cache.get_resource_class(res, root_addr, holder_addr=holder_addr)
                        if cached_cls is not None and cached_cls not in _SOCIAL_OVERLAY_APP_CLASSES:
                            continue
                    root_obj = graph.from_display(root_addr, number(chain['root_owner_slot']))
                    cls = _cached_class_name(graph, root_obj, cache)
                    if cache is not None and cls:
                        cache.set_resource_class(res, cls, root_addr, holder_addr=holder_addr)
                except (NativeReadError, UIReadAborted, PacketAnchorChanged):
                    raise
                except Exception:
                    continue

                if cls not in _SOCIAL_OVERLAY_APP_CLASSES:
                    continue

                found_any = True
                existing_node = graph.nodes.get(root_addr)
                if existing_node is not None:
                    root_node = _normalize_root_node(existing_node)
                else:
                    root_node = {
                        'address': root_addr,
                        'owner_slot': number(chain['root_owner_slot']),
                        'kind': 'container',
                        'path': [],
                    }
                if cls == 'CockpitWingPanelApp' and wing_snap is None:
                    wing_snap = read_wing_panel_from_graph(graph, root_obj, root_node, cache)
                elif cls == 'VoiceChatPanelApp' and voice_snap is None:
                    voice_snap = read_voice_chat_from_graph(graph, root_obj, root_node, cache)
                elif cls == 'TextDisplayApp' and text_snap is None:
                    text_snap = read_text_display_from_graph(graph, root_obj, root_node, cache)
    except BaseException:
        failed = True
        raise
    finally:
        packet_end = _finish_packet(session, discard_only=failed)

    if (
        not isinstance(packet_end, dict)
        or packet_end.get('validated') is not True
        or packet_end.get('identity_and_file_verified_at_end') is not True
        or not found_any
    ):
        return None

    return SocialOverlaysSnapshot(
        wing=wing_snap,
        voice_chat=voice_snap,
        text_display=text_snap,
        validated=True,
        elapsed_ms=packet_end.get('elapsed_ms', 0),
        request_count=io.count,
    )
