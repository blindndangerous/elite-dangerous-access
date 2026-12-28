"""Regression tests for the pure-Python headless wx test harness (zero Win32 HWNDs)."""
from __future__ import annotations

import importlib
from pathlib import Path
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import Mock, patch

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

import wx_headless

from elite_access import i18n
from elite_access.launcher_controller import LauncherController
from elite_access.launcher_settings import LauncherSettings, save_launcher_settings


class WxHeadlessHarnessTests(unittest.TestCase):
    def setUp(self):
        self._prev_lang = i18n.get_language_setting()
        self.addCleanup(i18n.set_language, self._prev_lang)
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.project = Path(self.td.name)

    def test_headless_scope_reloads_after_prior_launcher_window_import_and_restores(self):
        # Simulate test_access_cli.py having imported launcher_window with a prior non-headless wx module
        sentinel_wx = types.ModuleType('wx')
        sentinel_wx.Frame = type('SentinelFrame', (), {})
        sentinel_wx.Dialog = type('SentinelDialog', (), {})
        sentinel_wx.Panel = type('SentinelPanel', (), {})
        sentinel_wx.Notebook = type('SentinelNotebook', (), {})
        sentinel_wx.App = type('SentinelApp', (), {})
        sentinel_wx.Window = type('SentinelWindow', (), {})
        sentinel_wx.StaticBox = type('SentinelStaticBox', (), {})
        sentinel_wx.StaticText = type('SentinelStaticText', (), {})
        sentinel_wx.Button = type('SentinelButton', (), {})
        sentinel_wx.CheckBox = type('SentinelCheckBox', (), {})
        sentinel_wx.Choice = type('SentinelChoice', (), {})
        sentinel_wx.TextCtrl = type('SentinelTextCtrl', (), {})
        sentinel_wx.Gauge = type('SentinelGauge', (), {})
        sentinel_wx.ListCtrl = type('SentinelListCtrl', (), {})
        sentinel_wx.BoxSizer = type('SentinelBoxSizer', (), {})
        sentinel_wx.StaticBoxSizer = type('SentinelStaticBoxSizer', (), {})
        for attr in (
            'CommandEvent', 'BookCtrlEvent', 'ListEvent', 'KeyEvent', 'CloseEvent', 'CallLater',
            'EVT_BUTTON', 'EVT_CHOICE', 'EVT_CHECKBOX', 'EVT_CLOSE', 'EVT_CHAR_HOOK',
            'EVT_NOTEBOOK_PAGE_CHANGED', 'EVT_LIST_ITEM_SELECTED',
            'DEFAULT_FRAME_STYLE', 'DEFAULT_DIALOG_STYLE', 'RESIZE_BORDER',
            'VERTICAL', 'HORIZONTAL', 'EXPAND', 'ALL', 'LEFT', 'RIGHT', 'BOTTOM',
            'ALIGN_RIGHT', 'ALIGN_CENTER_VERTICAL', 'TE_MULTILINE', 'TE_READONLY', 'VSCROLL',
            'LC_REPORT', 'LC_SINGLE_SEL', 'BORDER_SUNKEN', 'NOT_FOUND',
            'ID_OK', 'ID_CANCEL', 'ID_CLOSE', 'OK', 'CANCEL', 'ICON_ERROR', 'ICON_INFORMATION',
            'WXK_ESCAPE',
        ):
            setattr(sentinel_wx, attr, 0)

        saved_wx = sys.modules.get('wx')
        saved_ui = {name: sys.modules.get(name) for name in wx_headless._UI_MODULES}
        pkg = sys.modules.get('elite_access')

        try:
            sys.modules['wx'] = sentinel_wx
            for mod_name in wx_headless._UI_MODULES:
                if mod_name in sys.modules:
                    importlib.reload(sys.modules[mod_name])
                else:
                    importlib.import_module(mod_name)

            lw_before = sys.modules['elite_access.launcher_window']
            self.assertIs(lw_before.wx, sentinel_wx)
            self.assertIsNot(lw_before.LauncherFrame.__mro__[1], wx_headless.FakeFrame)

            with wx_headless.headless_wx_scope() as wx_mod:
                self.assertTrue(getattr(wx_mod, '__elite_headless_wx__', False))
                self.assertIs(sys.modules['wx'], wx_mod)
                lw = sys.modules['elite_access.launcher_window']
                lt = sys.modules['elite_access.launcher_tabs']
                lfg = sys.modules['elite_access.launcher_focus_guard']
                ud = sys.modules['elite_access.updater_dialog']
                for mod in (lw, lt, lfg, ud):
                    self.assertIs(mod.wx, wx_mod)
                self.assertTrue(issubclass(lw.LauncherFrame, wx_headless.FakeFrame))
                self.assertTrue(issubclass(lw.ShortcutHelpDialog, wx_headless.FakeDialog))
                self.assertTrue(issubclass(ud.UpdateDialog, wx_headless.FakeDialog))

            # After exiting scope, sentinel_wx and pre-existing UI modules are restored cleanly
            self.assertIs(sys.modules.get('wx'), sentinel_wx)
            self.assertIs(sys.modules['elite_access.launcher_window'].wx, sentinel_wx)

            # Also verify clean removal when wx was absent prior to headless_wx_scope
            sys.modules.pop('wx', None)
            for mod_name in wx_headless._UI_MODULES:
                sys.modules.pop(mod_name, None)
            with wx_headless.headless_wx_scope() as wx_clean:
                self.assertTrue(getattr(wx_clean, '__elite_headless_wx__', False))
                self.assertIs(sys.modules['wx'], wx_clean)
            self.assertNotIn('wx', sys.modules)
            for mod_name in wx_headless._UI_MODULES:
                self.assertNotIn(mod_name, sys.modules)
        finally:
            if saved_wx is None:
                sys.modules.pop('wx', None)
            else:
                sys.modules['wx'] = saved_wx
            for mod_name, prev_mod in saved_ui.items():
                short = mod_name.rsplit('.', 1)[-1]
                if prev_mod is None:
                    sys.modules.pop(mod_name, None)
                    if pkg is not None and hasattr(pkg, short):
                        delattr(pkg, short)
                else:
                    sys.modules[mod_name] = prev_mod
                    if pkg is not None:
                        setattr(pkg, short, prev_mod)
                    if getattr(prev_mod, 'wx', None) is not saved_wx:
                        importlib.reload(prev_mod)

    def test_launcher_frame_tabs_events_focus_and_dialog_zero_hwnds_ko_and_en(self):
        prev_wx = sys.modules.get('wx')
        for lang, expected_title, expected_toggle, expected_help_title in (
            ('ko', 'Elite Dangerous 접근성 실행기', '안내 시작(&S)', '단축키 도움말'),
            ('en', 'Elite Dangerous Accessibility Launcher', '&Start Guidance', 'Shortcut Help'),
        ):
            with self.subTest(lang=lang), wx_headless.headless_wx_scope() as wx_mod:
                self.assertTrue(hasattr(wx_mod, '__elite_headless_wx__'))
                app = wx_mod.App.Get() or wx_mod.App(False)
                self.assertIsInstance(app, wx_headless.FakeApp)

                save_launcher_settings(self.project, LauncherSettings(auto_attach=False, language=lang))
                fake_speech = Mock(available=Mock(return_value=True), name='prism')
                ctrl = LauncherController(
                    self.project,
                    process_finder=lambda _exe: [],
                    speech_factory=lambda: fake_speech,
                    preset_status_fn=lambda **_kw: {'active': False, 'ship_preset': 'KeyboardMouseOnly'},
                )
                self.addCleanup(ctrl.shutdown)

                from elite_access.launcher_window import LauncherFrame, ShortcutHelpDialog

                with i18n.use_language(lang), \
                     patch('elite_access.launcher_tabs._force_foreground_hwnd', return_value=True), \
                     patch('elite_access.launcher_tabs._lock_foreground_window', return_value=True), \
                     patch('elite_access.launcher_tabs._get_foreground_pid', return_value=None):
                    frame = LauncherFrame(ctrl, auto_start=False)
                    try:
                        # Zero real Win32 HWNDs created
                        self.assertIsInstance(frame, wx_headless.FakeFrame)
                        self.assertEqual(frame.GetHandle(), 0)
                        self.assertEqual(frame.GetTitle(), expected_title)
                        self.assertEqual(frame.btn_toggle.GetLabel(), expected_toggle)

                        # wx.CallAfter queues and drains via ProcessPendingEvents
                        calls: list[str] = []
                        wx_mod.CallAfter(calls.append, 'drained')
                        self.assertEqual(calls, [])
                        app.ProcessPendingEvents()
                        self.assertEqual(calls, ['drained'])

                        # Focus tracking + GetTopLevelParent work offline without Win32 HWNDs
                        frame.btn_reconnect.SetFocus()
                        self.assertIs(wx_mod.Window.FindFocus(), frame.btn_reconnect)
                        self.assertIs(wx_mod.GetTopLevelParent(frame.btn_reconnect), frame)
                        self.assertIs(
                            wx_mod.GetTopLevelParent(frame.launcher_tabs.btn_primary),
                            frame,
                        )

                        # ShortcutHelpDialog runs without real Win32 HWND
                        dlg = ShortcutHelpDialog(frame, ctrl.shortcut_help_text())
                        try:
                            self.assertIsInstance(dlg, wx_headless.FakeDialog)
                            self.assertEqual(dlg.GetHandle(), 0)
                            self.assertEqual(dlg.GetTitle(), expected_help_title)
                            self.assertIs(wx_mod.Window.FindFocus(), dlg.text_ctrl)
                        finally:
                            dlg.Destroy()
                            self.assertFalse(bool(dlg))

                        # Bound events dispatch through ProcessEvent cleanly
                        evt = wx_mod.CommandEvent(wx_mod.wxEVT_BUTTON, frame.btn_speech_test.GetId())
                        frame.btn_speech_test.ProcessEvent(evt)
                        fake_speech.speak.assert_called()
                    finally:
                        if not frame._closing:
                            frame.Close()
                        app.ProcessPendingEvents()
                        self.assertFalse(bool(frame))
                        with self.assertRaises(RuntimeError):
                            frame.GetTitle()

            # Scope exit restores pre-scope sys.modules['wx'] state (absent or original module)
            self.assertIs(sys.modules.get('wx'), prev_wx)
            self.assertFalse(hasattr(sys.modules.get('wx'), '__elite_headless_wx__'))

    def test_app_destroy_stops_active_timers_and_prevents_cross_app_calllater_leak(self):
        with wx_headless.headless_wx_scope() as wx_mod:
            calls: list[str] = []
            app1 = wx_mod.App(False)
            timer = wx_mod.Timer(None)
            timer.Start(100)
            later = wx_mod.CallLater(30, calls.append, 'stale_from_app1')

            app1.Destroy()
            self.assertFalse(timer.IsRunning())
            self.assertFalse(later.IsRunning())

            app2 = wx_mod.App(False)
            try:
                time.sleep(0.08)
                app2.ProcessPendingEvents()
                self.assertEqual(calls, [])
                self.assertFalse(later.HasRun())
            finally:
                app2.Destroy()

    def test_calllater_restart_resets_is_running_state(self):
        with wx_headless.headless_wx_scope() as wx_mod:
            app = wx_mod.App(False)
            try:
                calls: list[str] = []
                later = wx_mod.CallLater(10, calls.append, 'first')
                time.sleep(0.04)
                app.ProcessPendingEvents()
                self.assertEqual(calls, ['first'])
                self.assertTrue(later.HasRun())
                self.assertFalse(later.IsRunning())

                later.Start(50, 'second')
                self.assertTrue(later.IsRunning())
                time.sleep(0.08)
                app.ProcessPendingEvents()
                self.assertEqual(calls, ['first', 'second'])
                self.assertFalse(later.IsRunning())
            finally:
                app.Destroy()


if __name__ == '__main__':
    unittest.main()
