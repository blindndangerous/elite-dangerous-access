"""Native wxPython view builders and render helpers for EliteLauncherTabs.

Separated from ``launcher_tabs.py`` so widget construction, bilingual label
application, and primary-action gate formatting stay cohesive and below the
repository module size ceiling.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

import wx

from . import i18n
from .launcher_uia_proxy import (
    ALLOWLISTED_OPTION_IDS,
    LauncherLanguageItem,
    LauncherNewsArticle,
    LauncherOptionItem,
    LauncherUiState,
    format_launcher_state_summary,
    is_allowlisted_primary_action_label,
    match_selected_version_index,
    normalize_install_source,
    option_display_label,
)

if TYPE_CHECKING:
    from .launcher_tabs import EliteLauncherTabs


_DEFAULT_FEEDBACK_LABELS = frozenset({
    '',
    '이벤트 기반 동기화 활성',
    'Event-driven sync active',
})
_DEFAULT_SETTINGS_FEEDBACK_LABELS = frozenset({
    '',
    '런처가 실행 중이면 탭 이동 시 설정이 자동 로드됩니다.',
    'Settings load automatically when the launcher is running.',
})


def build_controls_tab(tabs: EliteLauncherTabs, parent: wx.Panel) -> None:
    """Build the Elite Launcher primary controls & status tab."""
    sizer = wx.BoxSizer(wx.VERTICAL)

    tabs.status_box = wx.StaticBox(parent, label='')
    status_sizer = wx.StaticBoxSizer(tabs.status_box, wx.VERTICAL)
    tabs.txt_status = wx.TextCtrl(
        tabs.status_box,
        value='',
        style=wx.TE_MULTILINE | wx.TE_READONLY | wx.VSCROLL,
        size=(-1, 155),
    )
    status_sizer.Add(tabs.txt_status, 1, wx.EXPAND | wx.ALL, 6)
    sizer.Add(status_sizer, 0, wx.EXPAND | wx.ALL, 8)

    tabs.act_box = wx.StaticBox(parent, label='')
    act_sizer = wx.StaticBoxSizer(tabs.act_box, wx.VERTICAL)
    primary_row = wx.BoxSizer(wx.HORIZONTAL)
    tabs.btn_primary = wx.Button(tabs.act_box, label='')
    tabs.choice_version = wx.Choice(tabs.act_box, choices=[])
    tabs.btn_refresh_versions = wx.Button(tabs.act_box, label='')
    primary_row.Add(tabs.btn_primary, 1, wx.EXPAND | wx.RIGHT, 6)
    primary_row.Add(tabs.choice_version, 2, wx.EXPAND | wx.RIGHT, 6)
    primary_row.Add(tabs.btn_refresh_versions, 0, wx.EXPAND)
    act_sizer.Add(primary_row, 0, wx.EXPAND | wx.ALL, 6)

    row2 = wx.BoxSizer(wx.HORIZONTAL)
    tabs.btn_check_updates = wx.Button(tabs.act_box, label='')
    tabs.btn_validate = wx.Button(tabs.act_box, label='')
    tabs.btn_focus_login = wx.Button(tabs.act_box, label='')
    row2.Add(tabs.btn_check_updates, 1, wx.EXPAND | wx.RIGHT, 6)
    row2.Add(tabs.btn_validate, 1, wx.EXPAND | wx.RIGHT, 6)
    row2.Add(tabs.btn_focus_login, 1, wx.EXPAND)
    act_sizer.Add(row2, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)
    sizer.Add(act_sizer, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

    tabs.lbl_feedback = wx.StaticText(parent, label='')
    sizer.Add(tabs.lbl_feedback, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
    parent.SetSizer(sizer)

    tabs.btn_primary.Bind(wx.EVT_BUTTON, tabs._on_primary_gate)
    tabs.btn_refresh_versions.Bind(wx.EVT_BUTTON, tabs._on_refresh_versions)
    tabs.btn_check_updates.Bind(wx.EVT_BUTTON, tabs._on_check_updates)
    tabs.btn_validate.Bind(wx.EVT_BUTTON, tabs._on_validate_files)
    tabs.btn_focus_login.Bind(wx.EVT_BUTTON, tabs._on_focus_login)
    tabs.choice_version.Bind(wx.EVT_CHOICE, tabs._on_version_choice_changed)


def build_settings_tab(tabs: EliteLauncherTabs, parent: wx.Panel) -> None:
    """Build the global Launcher Settings (options & display language) tab."""
    sizer = wx.BoxSizer(wx.VERTICAL)

    tabs.opt_box = wx.StaticBox(parent, label='')
    opt_sizer = wx.StaticBoxSizer(tabs.opt_box, wx.VERTICAL)
    for part_id in ALLOWLISTED_OPTION_IDS:
        cb = wx.CheckBox(tabs.opt_box, label='')
        cb.Enable(False)
        cb.Bind(wx.EVT_CHECKBOX, lambda evt, pid=part_id: tabs._on_toggle_option(pid, evt))
        tabs._option_checkboxes[part_id] = cb
        opt_sizer.Add(cb, 0, wx.ALL, 6)
    sizer.Add(opt_sizer, 0, wx.EXPAND | wx.ALL, 8)

    tabs.lang_box = wx.StaticBox(parent, label='')
    lang_sizer = wx.StaticBoxSizer(tabs.lang_box, wx.HORIZONTAL)
    tabs.choice_launcher_lang = wx.Choice(tabs.lang_box, choices=[])
    tabs.btn_apply_lang = wx.Button(tabs.lang_box, label='')
    tabs.btn_apply_lang.Enable(False)
    lang_sizer.Add(tabs.choice_launcher_lang, 2, wx.EXPAND | wx.ALL, 6)
    lang_sizer.Add(tabs.btn_apply_lang, 1, wx.EXPAND | wx.ALL, 6)
    sizer.Add(lang_sizer, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

    tabs.lbl_settings_feedback = wx.StaticText(parent, label='')
    sizer.Add(tabs.lbl_settings_feedback, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
    parent.SetSizer(sizer)
    tabs.btn_apply_lang.Bind(wx.EVT_BUTTON, tabs._on_apply_language)


def build_news_tab(tabs: EliteLauncherTabs, parent: wx.Panel) -> None:
    """Build the GalNet & Community News list/article tab."""
    sizer = wx.BoxSizer(wx.VERTICAL)
    tabs.list_news = wx.ListCtrl(parent, style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN)
    for col_idx, width in ((0, 120), (1, 400), (2, 120)):
        tabs.list_news.InsertColumn(col_idx, '', width=width)
    tabs.list_news.Bind(wx.EVT_LIST_ITEM_SELECTED, tabs._on_news_selected)
    sizer.Add(tabs.list_news, 1, wx.EXPAND | wx.ALL, 8)

    tabs.txt_news_body = wx.TextCtrl(
        parent,
        value='',
        style=wx.TE_MULTILINE | wx.TE_READONLY | wx.VSCROLL,
        size=(-1, 165),
    )
    sizer.Add(tabs.txt_news_body, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
    parent.SetSizer(sizer)


def initial_launcher_guidance(install_source: str | None = None) -> str:
    """Return pre-sync guidance text tailored to confirmed Steam/Epic/Standalone installs."""
    source = normalize_install_source(install_source)
    if source == 'epic':
        return i18n.pick(
            '엘리트 런처가 실행 중이 아니면 아래 버튼으로 Epic Games 설치 경로의 런처를 바로 열 수 있습니다.',
            'If Elite Launcher is not running yet, use the button below to open it from your Epic Games install.',
        )
    if source == 'standalone':
        return i18n.pick(
            '엘리트 런처가 실행 중이 아니면 아래 버튼으로 Standalone 설치 경로의 런처를 바로 열 수 있습니다.',
            'If Elite Launcher is not running yet, use the button below to open it from your Standalone install.',
        )
    return i18n.pick(
        '엘리트 런처가 실행 중이 아니면 아래 버튼으로 Steam 런처를 바로 열 수 있습니다.',
        'If Elite Launcher is not running yet, use the button below to open it via Steam.',
    )


def open_launcher_feedback(install_source: str | None = None) -> str:
    """Return status feedback shown after clicking the primary open-launcher button."""
    source = normalize_install_source(install_source)
    if source == 'epic':
        return i18n.pick(
            'Epic Games 설치 경로에서 런처를 여는 중입니다. 준비되면 포커스가 플레이 버튼으로 이동합니다.',
            'Opening launcher from Epic Games install. Focus will move to Play once ready.',
        )
    if source == 'standalone':
        return i18n.pick(
            'Standalone 설치 경로에서 런처를 여는 중입니다. 준비되면 포커스가 플레이 버튼으로 이동합니다.',
            'Opening launcher from Standalone install. Focus will move to Play once ready.',
        )
    return i18n.pick(
        'Steam으로 런처를 여는 중입니다. 준비되면 포커스가 플레이 버튼으로 이동합니다.',
        'Opening launcher via Steam. Focus will move to Play once ready.',
    )


def can_refresh_versions(tabs: EliteLauncherTabs) -> bool:
    """Return True when EDLaunch.exe is running, signed in, idle, and game is not running."""
    if tabs._busy:
        return False
    if tabs._controller_game_running or tabs.proxy.is_game_running():
        return False
    if tabs._state.login_required:
        return False
    return tabs._state.page not in ('not_running', 'initializing', 'steam_confirm')


def apply_tabs_language(tabs: EliteLauncherTabs) -> None:
    """Apply localized KO/EN labels, mnemonics, column headers, and accessible names."""
    tabs.notebook.SetPageText(tabs.controls_page_index, i18n.pick('엘리트 런처', 'Elite Launcher'))
    tabs.notebook.SetPageText(tabs.settings_page_index, i18n.pick('런처 설정', 'Launcher Settings'))
    tabs.notebook.SetPageText(tabs.news_page_index, i18n.pick('GalNet / 뉴스', 'GalNet & News'))

    tabs.status_box.SetLabel(i18n.pick('런처 현재 상태', 'Current Launcher Status'))
    tabs.txt_status.SetName(i18n.pick('런처 현재 상태', 'Current Launcher Status'))
    tabs._last_summary = ''
    tabs._last_primary_label = ''
    if tabs._has_refreshed:
        tabs._render_status_and_primary()
    else:
        tabs.txt_status.ChangeValue(initial_launcher_guidance(tabs._install_source))
        tabs._render_primary_gate()

    tabs.act_box.SetLabel(i18n.pick('실행 및 관리', 'Launch & Maintenance'))
    tabs.choice_version.SetName(
        i18n.pick('게임 버전 선택 (실행·검사 시 자동 적용)', 'Game Version (Applied on Launch / Maintenance)'),
    )
    tabs.btn_refresh_versions.SetLabel(i18n.pick('버전 새로고침(&R)', '&Refresh Versions'))
    tabs.btn_check_updates.SetLabel(i18n.pick('업데이트 확인(&U)', 'Check for &Updates'))
    tabs.btn_validate.SetLabel(i18n.pick('게임 파일 무결성 검사(&V)', '&Validate Game Files'))
    tabs.btn_focus_login.SetLabel(i18n.pick('런처 창 직접 열기 - 로그인용(&O)', '&Open Launcher Window (Login)'))

    tabs.lbl_feedback.SetName(i18n.pick('작업 결과', 'Action Status'))
    if tabs.lbl_feedback.GetLabel() in _DEFAULT_FEEDBACK_LABELS:
        tabs.lbl_feedback.SetLabel(i18n.pick('이벤트 기반 동기화 활성', 'Event-driven sync active'))

    tabs.opt_box.SetLabel(i18n.pick('다운로드 및 입력 옵션', 'Download & Input Options'))
    for part_id, cb in tabs._option_checkboxes.items():
        cb.SetLabel(option_display_label(part_id, tabs._option_raw_labels.get(part_id, '')))
    tabs.lang_box.SetLabel(i18n.pick('런처 표시 언어', 'Launcher Display Language'))
    tabs.choice_launcher_lang.SetName(i18n.pick('런처 언어 목록', 'Launcher Languages'))
    tabs.btn_apply_lang.SetLabel(i18n.pick('언어 적용(&A)', '&Apply Language'))
    tabs.lbl_settings_feedback.SetName(i18n.pick('설정 작업 결과', 'Settings Action Status'))
    if tabs.lbl_settings_feedback.GetLabel() in _DEFAULT_SETTINGS_FEEDBACK_LABELS:
        tabs.lbl_settings_feedback.SetLabel(
            i18n.pick(
                '런처가 실행 중이면 탭 이동 시 설정이 자동 로드됩니다.',
                'Settings load automatically when the launcher is running.',
            ),
        )

    tabs.list_news.SetName(i18n.pick('GalNet 및 커뮤니티 기사 목록', 'GalNet & Community News List'))
    for col_idx, heading in enumerate(
        (i18n.pick('분류', 'Section'), i18n.pick('제목', 'Title'), i18n.pick('날짜', 'Date')),
    ):
        item = wx.ListItem()
        item.SetText(heading)
        tabs.list_news.SetColumn(col_idx, item)
    tabs.txt_news_body.SetName(i18n.pick('선택한 기사 본문', 'Selected Article Body'))

    tabs.tab_controls.Layout()
    tabs.tab_settings.Layout()
    tabs.tab_news.Layout()


def compute_primary_gate(
    state: LauncherUiState,
    *,
    busy: bool,
    game_running: bool,
    controller_launching: bool,
    install_source: str = 'unknown',
) -> tuple[str, str, bool]:
    """Compute ``(mode, label, enabled)`` for the unified primary launch/play button."""
    if game_running:
        return ('game_running', i18n.pick('게임 실행 중(&P)', 'Game Running (&P)'), False)
    if controller_launching or state.page in ('initializing', 'steam_confirm'):
        return ('preparing', i18n.pick('런처 준비 중...(&P)', 'Preparing Launcher... (&P)'), False)
    if state.page == 'not_running':
        source = normalize_install_source(install_source)
        if source == 'epic':
            return (
                'open_launcher',
                i18n.pick('엘리트 런처 열기 - Epic Games(&P)', 'Open Elite Launcher - Epic Games (&P)'),
                not busy,
            )
        if source == 'standalone':
            return (
                'open_launcher',
                i18n.pick('엘리트 런처 열기 - Standalone(&P)', 'Open Elite Launcher - Standalone (&P)'),
                not busy,
            )
        return (
            'open_steam',
            i18n.pick('엘리트 런처 열기 - Steam(&P)', 'Open Elite Launcher - Steam (&P)'),
            not busy,
        )
    if state.login_required:
        return ('login', i18n.pick('런처 창에서 로그인(&P)', 'Sign In in Launcher (&P)'), not busy)
    if state.page == 'manage' and not state.primary_button.visible:
        if state.download_text.strip():
            return ('preparing', i18n.pick('런처 작업 진행 중...(&P)', 'Launcher Busy... (&P)'), False)
        raw_label = state.primary_button.label.strip()
        if raw_label and not is_allowlisted_primary_action_label(raw_label):
            return (
                'unsupported_action',
                i18n.t(
                    '{action} (런처 창에서 직접 진행)(&P)',
                    '{action} (Use Launcher Window) (&P)',
                    action=raw_label.title(),
                ),
                False,
            )
        action = raw_label.title() if raw_label else 'Play'
        return (
            'play',
            i18n.t('{action} 실행(&P)', '{action} Now (&P)', action=action),
            not busy,
        )
    if state.primary_button.label:
        raw_label = state.primary_button.label.strip()
        if is_allowlisted_primary_action_label(raw_label):
            return (
                'play',
                i18n.t('{action} 실행(&P)', '{action} Now (&P)', action=raw_label.title()),
                not busy and state.primary_button.enabled,
            )
        return (
            'unsupported_action',
            i18n.t(
                '{action} (런처 창에서 직접 진행)(&P)',
                '{action} (Use Launcher Window) (&P)',
                action=raw_label.title(),
            ),
            False,
        )
    return ('preparing', i18n.pick('런처 준비 중...(&P)', 'Preparing Launcher... (&P)'), False)


def render_primary_gate(tabs: EliteLauncherTabs) -> None:
    game_running = tabs._controller_game_running or tabs.proxy.is_game_running()
    mode, desired, enabled = compute_primary_gate(
        tabs._state,
        busy=tabs._busy,
        game_running=game_running,
        controller_launching=tabs._controller_launching,
        install_source=tabs._install_source,
    )
    tabs._primary_gate_mode = mode
    if desired != tabs._last_primary_label:
        tabs._last_primary_label = desired
        tabs.btn_primary.SetLabel(desired)
    tabs.btn_primary.Enable(enabled)
    tabs.btn_refresh_versions.Enable(can_refresh_versions(tabs))


def render_status_and_primary(tabs: EliteLauncherTabs) -> None:
    game_running = tabs._controller_game_running or tabs.proxy.is_game_running()
    summary = format_launcher_state_summary(
        tabs._state,
        game_running=game_running,
        install_source=tabs._install_source,
    )
    if summary != tabs._last_summary:
        tabs._last_summary = summary
        tabs.txt_status.ChangeValue(summary)
    render_primary_gate(tabs)


def set_busy_controls(tabs: EliteLauncherTabs, busy: bool, status_msg: str = '') -> None:
    tabs._busy = busy
    for btn in (
        tabs.btn_primary,
        tabs.btn_refresh_versions,
        tabs.btn_check_updates,
        tabs.btn_validate,
        tabs.btn_focus_login,
    ):
        btn.Enable(not busy)
    if not busy:
        render_status_and_primary(tabs)
        tabs.btn_apply_lang.Enable(bool(tabs._languages))
    else:
        tabs.btn_apply_lang.Enable(False)
    if status_msg:
        tabs._set_feedback(status_msg)


def guard_action_available(tabs: EliteLauncherTabs) -> bool:
    """Return True when a launcher action may start; surface localized busy feedback otherwise."""
    if tabs._closing:
        return False
    if tabs._busy:
        tabs._set_feedback(
            i18n.pick(
                '런처 동기화가 진행 중입니다. 잠시 후 다시 시도해 주세요.',
                'Launcher sync is in progress. Please try again in a moment.',
            ),
        )
        return False
    return True


def show_selected_news_article(tabs: EliteLauncherTabs, idx: int) -> None:
    if 0 <= idx < len(tabs._news):
        art = tabs._news[idx]
        tabs.txt_news_body.ChangeValue(f'{art.title}\r\n{art.date}\r\n\r\n{art.body}')


def apply_state_to_views(
    tabs: EliteLauncherTabs,
    state: LauncherUiState,
    *,
    versions: tuple[str, ...] | None = None,
    update_feedback: bool = True,
) -> None:
    tabs._has_refreshed = True
    tabs._state = state
    if state.page == 'settings':
        tabs._edlaunch_on_settings = True
        tabs._edlaunch_on_manage = False
    elif state.page == 'manage':
        tabs._edlaunch_on_manage = True
        tabs._edlaunch_on_settings = False
    elif state.page == 'front':
        tabs._edlaunch_on_settings = False
        tabs._edlaunch_on_manage = False
    render_status_and_primary(tabs)
    if state.page == 'not_running':
        populate_versions_choice(tabs, ())
        clear_settings_controls(tabs)
    elif not tabs._busy:
        desired_sel = tabs._selected_version_override or state.selected_product
        if versions is not None:
            populate_versions_choice(tabs, versions, desired_sel)
        elif state.page in ('versions', 'front') and state.versions:
            populate_versions_choice(tabs, state.versions, desired_sel)
        elif tabs._versions and desired_sel:
            populate_versions_choice(tabs, tabs._versions, desired_sel)
    if state.news:
        populate_news_list(tabs, state.news)
    if state.options:
        populate_options_controls(tabs, state.options)
    if state.languages:
        populate_languages_controls(tabs, state.languages)
    if update_feedback:
        tabs._set_feedback(i18n.pick('런처 동기화 완료', 'Launcher synced'))
    tabs._maybe_focus_primary_when_ready()


def populate_news_list(tabs: EliteLauncherTabs, articles: tuple[LauncherNewsArticle, ...]) -> None:
    if articles == tabs._news:
        return
    tabs._news = articles
    tabs.list_news.DeleteAllItems()
    for idx, art in enumerate(articles):
        tabs.list_news.InsertItem(idx, art.section)
        tabs.list_news.SetItem(idx, 1, art.title)
        tabs.list_news.SetItem(idx, 2, art.date)
    if articles:
        tabs.list_news.Select(0)
        tabs.txt_news_body.ChangeValue(f'{articles[0].title}\r\n{articles[0].date}\r\n\r\n{articles[0].body}')


def populate_options_controls(tabs: EliteLauncherTabs, options: tuple[LauncherOptionItem, ...]) -> None:
    tabs._suppress_option_events = True
    try:
        by_id = {o.id: o for o in options}
        for part_id, cb in tabs._option_checkboxes.items():
            item = by_id.get(part_id)
            if item is not None:
                tabs._option_raw_labels[part_id] = item.label
                cb.SetLabel(option_display_label(part_id, item.label))
                cb.SetValue(item.checked)
                cb.Enable(item.enabled)
            else:
                cb.Enable(False)
    finally:
        tabs._suppress_option_events = False


def populate_versions_choice(
    tabs: EliteLauncherTabs,
    versions: tuple[str, ...],
    selected_product: str = '',
) -> None:
    tabs._suppress_version_events = True
    try:
        if versions != tabs._versions:
            tabs._versions = versions
            tabs.choice_version.Set(list(versions))
        if versions:
            idx = match_selected_version_index(selected_product, versions)
            if idx != wx.NOT_FOUND and tabs.choice_version.GetSelection() != idx:
                tabs.choice_version.SetSelection(idx)
    finally:
        tabs._suppress_version_events = False


def clear_settings_controls(tabs: EliteLauncherTabs) -> None:
    tabs._suppress_option_events = True
    try:
        for cb in tabs._option_checkboxes.values():
            cb.Enable(False)
    finally:
        tabs._suppress_option_events = False
    tabs._languages = ()
    tabs.choice_launcher_lang.Set([])
    tabs.btn_apply_lang.Enable(False)


def populate_languages_controls(tabs: EliteLauncherTabs, langs: tuple[LauncherLanguageItem, ...]) -> None:
    tabs._languages = langs
    labels = [item.label for item in langs]
    tabs.choice_launcher_lang.Set(labels)
    selected_idx = next((i for i, item in enumerate(langs) if item.selected), 0)
    if labels:
        tabs.choice_launcher_lang.SetSelection(selected_idx)
    tabs.btn_apply_lang.Enable(not tabs._busy and bool(labels))


def resolve_tabs_install_source(
    explicit_source: str | None,
    on_open_via_steam: object,
) -> str:
    """Resolve initial install source from explicit override or bound controller."""
    if explicit_source is not None:
        return normalize_install_source(explicit_source)
    owner = getattr(on_open_via_steam, '__self__', None)
    owner_src = getattr(owner, 'install_source', None)
    return normalize_install_source(owner_src if isinstance(owner_src, str) else None)


def sync_controller_state(
    tabs: EliteLauncherTabs,
    *,
    phase: str,
    game_detected: bool,
    install_source: str | None = None,
) -> None:
    """Synchronize primary gate, refresh button, and install source with LauncherController."""
    launching = phase == 'launching_game'
    next_source = (
        normalize_install_source(install_source)
        if install_source is not None
        else resolve_tabs_install_source(tabs._install_source_explicit, tabs._on_open_via_steam)
    )
    source_changed = next_source != tabs._install_source
    tabs._install_source = next_source
    changed = (
        launching != tabs._controller_launching
        or game_detected != tabs._controller_game_running
        or source_changed
    )
    tabs._controller_launching = launching
    tabs._controller_game_running = game_detected
    if game_detected:
        tabs.disarm_focus_guard(allow_launcher_focus=True)
    if changed:
        if source_changed and not tabs._has_refreshed:
            tabs.txt_status.ChangeValue(initial_launcher_guidance(tabs._install_source))
        tabs._render_primary_gate()
        if tabs._has_refreshed:
            tabs._render_status_and_primary()


_UNSET = object()


def handle_refresh_versions(tabs: EliteLauncherTabs) -> None:
    """Validate launcher state and trigger async UIA version-list refresh."""
    if not guard_action_available(tabs):
        return
    if tabs._controller_game_running or tabs.proxy.is_game_running():
        tabs._set_feedback(
            i18n.pick(
                '게임이 실행 중일 때는 런처 버전을 새로고칠 수 없습니다.',
                'Cannot refresh launcher versions while the game is running.',
            ),
        )
        return
    if tabs._state.login_required or tabs._state.page in ('not_running', 'initializing', 'steam_confirm'):
        tabs._set_feedback(
            i18n.pick(
                '엘리트 런처가 실행 중이고 로그인이 완료된 뒤 버전을 새로고칠 수 있습니다.',
                'Versions can be refreshed after Elite Launcher is running and signed in.',
            ),
        )
        return
    expected_identity = tabs._launcher_identity
    last_snap = getattr(tabs._monitor, '_last_log_snap', None)
    log_count = int(getattr(last_snap, 'available_projects_count', 0) or 0)
    log_skus = tuple(getattr(last_snap, 'available_skus', ()) or ())
    tabs._run_async(
        i18n.pick('게임 버전 목록 새로고침 중...', 'Refreshing game versions...'),
        tabs.proxy.fetch_versions,
        lambda vers: apply_refreshed_versions(
            tabs,
            vers,
            expected_identity=expected_identity,
            log_count=log_count,
            log_skus=log_skus,
        ),
        restore_focus_to=tabs.btn_refresh_versions,
        guard_focus=True,
        disable_controls=True,
    )


def apply_refreshed_versions(
    tabs: EliteLauncherTabs,
    vers: object,
    *,
    expected_identity: object = _UNSET,
    log_count: int = 0,
    log_skus: tuple[str, ...] = (),
) -> None:
    """Apply manually refreshed version choices while preserving valid local overrides."""
    if tabs._closing:
        return
    if expected_identity is not _UNSET and (
        tabs._launcher_identity is None or tabs._launcher_identity != expected_identity
    ):
        return
    if tabs._controller_game_running or tabs.proxy.is_game_running():
        return
    if tabs._state.login_required or tabs._state.page in ('not_running', 'initializing', 'steam_confirm'):
        return
    vtuple = (
        tuple(str(v) for v in vers if v is not None and str(v).strip())
        if isinstance(vers, (list, tuple))
        else ()
    )
    if not vtuple:
        tabs._set_feedback(
            i18n.pick(
                '사용 가능한 게임 버전을 찾지 못했습니다.',
                'No available game versions were found.',
            ),
        )
        return
    tabs._manual_versions_for = tabs._launcher_identity
    tabs._manual_refresh_log_count = log_count
    tabs._manual_refresh_log_skus = tuple(log_skus)
    override = tabs._selected_version_override
    if override and match_selected_version_index(override, vtuple, default_index=wx.NOT_FOUND) == wx.NOT_FOUND:
        tabs._selected_version_override = None
        override = None
    desired_sel = override or tabs._state.selected_product
    populate_versions_choice(tabs, vtuple, desired_sel)
    tabs._maybe_focus_primary_when_ready()
    tabs._set_feedback(
        i18n.t(
            '게임 버전 {count}개를 새로고쳤습니다.',
            'Refreshed {count} game version(s).',
            count=len(vtuple),
        ),
    )
