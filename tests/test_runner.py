import ctypes
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import queue
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from elite_access.environment import read_bindings, bindings_unchanged
from elite_access import windows
from elite_access import runtime_manager
from elite_access.i18n import use_language


class AtomicStateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / 'active.json'
        runtime_manager.atomic_json(self.path, {'version': 'old'})

    def assert_original_intact(self):
        self.assertEqual(json.loads(self.path.read_text(encoding='utf-8')), {'version': 'old'})
        self.assertEqual(list(self.root.glob('*.tmp')), [])

    @unittest.skipUnless(os.name == 'nt', 'requires Windows file sharing semantics')
    def test_actual_reader_without_delete_sharing_is_retried_after_release(self):
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32,
                                      ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
        kernel.CreateFileW.restype = ctypes.c_void_p
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel.CloseHandle.restype = ctypes.c_int
        # A read handle permits other readers/writers but deliberately excludes
        # FILE_SHARE_DELETE, just like the failure boundary in the live session.
        handle = kernel.CreateFileW(str(self.path), 0x80000000, 3, None, 3, 0x80, None)
        self.assertNotEqual(handle, ctypes.c_void_p(-1).value)
        self.assertIsNotNone(handle)
        real_replace = os.replace
        failures = []

        def replace_after_reader(source, destination):
            nonlocal handle
            try:
                return real_replace(source, destination)
            except OSError as error:
                failures.append(error.winerror)
                self.assertEqual(json.loads(self.path.read_text(encoding='utf-8')), {'version': 'old'})
                self.assertTrue(kernel.CloseHandle(handle))
                handle = None
                raise

        try:
            with patch.object(runtime_manager.os, 'replace', side_effect=replace_after_reader) as replace:
                runtime_manager.atomic_json(self.path, {'version': 'new', '문구': '기록'})
            self.assertEqual(replace.call_count, 2)
            self.assertEqual(len(failures), 1)
            self.assertIn(failures[0], {5, 32, 33})
            self.assertEqual(json.loads(self.path.read_text(encoding='utf-8')), {'version': 'new', '문구': '기록'})
            self.assertEqual(list(self.root.glob('*.tmp')), [])
        finally:
            if handle is not None:
                kernel.CloseHandle(handle)

    def test_persistent_sharing_failure_is_bounded_and_preserves_old_file(self):
        error = PermissionError('reader never releases delete sharing')
        error.winerror = 5
        with patch.object(runtime_manager.os, 'replace', side_effect=error) as replace, \
                patch.object(runtime_manager, 'ATOMIC_REPLACE_TIMEOUT', .025):
            with self.assertRaises(PermissionError):
                runtime_manager.atomic_json(self.path, {'version': 'new'})
        self.assertGreater(replace.call_count, 1)
        self.assertLessEqual(replace.call_count, runtime_manager.ATOMIC_REPLACE_MAX_ATTEMPTS)
        self.assert_original_intact()

    def test_unrelated_io_error_is_not_retried(self):
        for error in (PermissionError('not a Windows sharing failure'), OSError('disk full')):
            if not isinstance(error, PermissionError):
                error.winerror = 112
            with self.subTest(error=error), patch.object(runtime_manager.os, 'replace', side_effect=error) as replace, \
                    patch.object(runtime_manager.time, 'sleep') as sleep:
                with self.assertRaises(OSError):
                    runtime_manager.atomic_json(self.path, {'version': 'new'})
                replace.assert_called_once()
                sleep.assert_not_called()
                self.assert_original_intact()

    def test_serialization_or_flush_failure_never_publishes_partial_json(self):
        with self.assertRaises(ValueError):
            runtime_manager.atomic_json(self.path, {'invalid': float('nan')})
        self.assert_original_intact()
        with patch.object(runtime_manager.os, 'fsync', side_effect=OSError('flush failed')):
            with self.assertRaises(OSError):
                runtime_manager.atomic_json(self.path, {'version': 'new'})
        self.assert_original_intact()

    def test_existing_temporary_file_is_neither_overwritten_nor_removed(self):
        other = self.root / 'active.json.fixed.tmp'
        other.write_text('belongs to another writer', encoding='utf-8')
        with patch.object(runtime_manager.uuid, 'uuid4', return_value=SimpleNamespace(hex='fixed')):
            with self.assertRaises(FileExistsError):
                runtime_manager.atomic_json(self.path, {'version': 'new'})
        self.assertEqual(other.read_text(encoding='utf-8'), 'belongs to another writer')
        self.assertEqual(json.loads(self.path.read_text(encoding='utf-8')), {'version': 'old'})

    def test_exclusive_receipt_publication_preserves_a_writer_between_prepare_and_publish(self):
        path = self.root / 'receipt.json'
        prepared, release = threading.Event(), threading.Event()
        original_link = os.link
        errors = []
        def delayed_link(source, destination):
            prepared.set()
            if not release.wait(2): raise TimeoutError('fixture publication wait')
            return original_link(source, destination)
        def writer():
            try:
                runtime_manager.atomic_json(path, {'success': True}, replace_existing=False)
            except Exception as error:
                errors.append(error)
        with patch.object(runtime_manager.os, 'link', side_effect=delayed_link):
            thread = threading.Thread(target=writer)
            thread.start()
            try:
                self.assertTrue(prepared.wait(2))
                self.assertFalse(path.exists())  # No partial receipt is public.
                runtime_manager.atomic_json(path, {'success': False, 'error': 'first writer'})
                original = path.read_bytes()
            finally:
                release.set(); thread.join(3)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(list(self.root.glob('*.tmp')), [])

    def test_exclusive_receipt_publication_contains_complete_json_after_temporary_unlink(self):
        path = self.root / 'receipt.json'
        runtime_manager.atomic_json(path, {'success': True, 'text': 'complete'}, replace_existing=False)
        self.assertEqual(json.loads(path.read_text(encoding='utf-8')), {'success': True, 'text': 'complete'})
        self.assertEqual(list(self.root.glob('*.tmp')), [])



class StateReadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.project = Path(self.temp.name)
        self.path = self.project / 'runtime' / 'active.json'
        self.session = self.project / 'runtime' / 'sessions' / 'product-read-test'
        self.state = {'mode': 'product', 'phase': 'product_observing', 'generation': 7,
                      'session_id': 'product-read-test', 'session_directory': str(self.session),
                      'runner': {'pid': 9, 'path': 'fixture.exe', 'creation': 42},
                      'product_running': True, 'updated_at': '2020-01-01T00:00:00+00:00'}
        runtime_manager.atomic_json(self.path, self.state)
        runtime_manager.atomic_json(self.session / 'state.json', self.state)

    @staticmethod
    def denied(code=None):
        error = PermissionError(13, 'temporary read sharing collision', 'fixture-active.json')
        if code is not None:
            error.winerror = code
        return error

    def test_allowed_errors_retry_without_changing_state_timestamp_or_file(self):
        before = self.path.read_bytes(), self.path.stat().st_mtime_ns
        for code in (5, 32, 33, None):
            error = self.denied(code)
            with self.subTest(code=code), patch.object(Path, 'read_text',
                    side_effect=[error, before[0].decode('utf-8')]) as read, \
                    patch.object(runtime_manager, 'same_process', return_value=True), \
                    patch.object(runtime_manager.time, 'sleep') as sleep, \
                    patch.object(runtime_manager, 'now', side_effect=AssertionError('read cannot renew time')):
                state = runtime_manager.read_state(self.project)
            self.assertEqual(state, {**self.state, 'running': True})
            self.assertEqual(read.call_count, 2)
            sleep.assert_called_once_with(.01)
        self.assertEqual((self.path.read_bytes(), self.path.stat().st_mtime_ns), before)

    def test_retry_keeps_stale_product_status_stale(self):
        from elite_access.access_cli import product_status
        raw = self.path.read_text(encoding='utf-8')
        with patch.object(Path, 'read_text', side_effect=[self.denied(), raw]), \
                patch.object(runtime_manager, 'same_process', return_value=True), \
                patch.object(runtime_manager.time, 'sleep'):
            state = product_status(self.project)
        self.assertEqual(state['observed_at'], self.state['updated_at'])
        self.assertFalse(state['state_current'])
        self.assertIsNone(state['running'])

    def test_persistent_failure_preserves_first_exception_and_is_attempt_bounded(self):
        first, later = self.denied(32), self.denied(5)
        with patch.object(Path, 'read_text', side_effect=[first, later, later]) as read, \
                patch.object(runtime_manager, 'STATE_READ_MAX_ATTEMPTS', 3), \
                patch.object(runtime_manager.time, 'monotonic', return_value=0), \
                patch.object(runtime_manager.time, 'sleep') as sleep, \
                patch.object(runtime_manager, 'same_process') as identity:
            with self.assertRaises(PermissionError) as caught:
                runtime_manager.read_state(self.project)
        self.assertIs(caught.exception, first)
        self.assertEqual(caught.exception.winerror, 32)
        self.assertEqual(caught.exception.filename, 'fixture-active.json')
        self.assertEqual(read.call_count, 3)
        self.assertEqual(sleep.call_count, 2)
        identity.assert_not_called()

    def test_persistent_failure_is_deadline_bounded_even_before_attempt_limit(self):
        error, clock, waits = self.denied(), [0.0], []
        def advance(delay):
            waits.append(delay)
            clock[0] += delay
        with patch.object(Path, 'read_text', side_effect=error) as read, \
                patch.object(runtime_manager, 'STATE_READ_TIMEOUT', .025), \
                patch.object(runtime_manager.time, 'monotonic', side_effect=lambda: clock[0]), \
                patch.object(runtime_manager.time, 'sleep', side_effect=advance):
            with self.assertRaises(PermissionError) as caught:
                runtime_manager.read_state(self.project)
        self.assertIs(caught.exception, error)
        self.assertEqual(read.call_count, 3)
        self.assertAlmostEqual(sum(waits), .025)

    def test_initial_missing_file_is_idle_but_disappearance_after_denial_is_not(self):
        with patch.object(Path, 'read_text', side_effect=FileNotFoundError('initially absent')):
            self.assertEqual(runtime_manager.read_state(self.project), {'phase': 'idle', 'running': False})
        first = self.denied()
        with patch.object(Path, 'read_text', side_effect=[first, FileNotFoundError('disappeared')]), \
                patch.object(runtime_manager.time, 'sleep'):
            with self.assertRaises(PermissionError) as caught:
                runtime_manager.read_state(self.project)
        self.assertIs(caught.exception, first)

    def test_unrelated_io_or_decode_errors_are_not_retried_or_replaced_with_idle(self):
        denied_other = self.denied(112)
        for error in (OSError(28, 'disk failure'), denied_other, UnicodeDecodeError('utf-8', b'\xff', 0, 1, 'invalid')):
            with self.subTest(error=type(error).__name__), \
                    patch.object(Path, 'read_text', side_effect=error) as read, \
                    patch.object(runtime_manager.time, 'sleep') as sleep:
                with self.assertRaises(type(error)) as caught:
                    runtime_manager.read_state(self.project)
                self.assertIs(caught.exception, error)
                read.assert_called_once()
                sleep.assert_not_called()

    def test_partial_json_is_not_retried_until_it_looks_successful(self):
        with patch.object(Path, 'read_text', side_effect=['{"phase":', json.dumps(self.state)]) as read, \
                patch.object(runtime_manager.time, 'sleep') as sleep:
            with self.assertRaises(json.JSONDecodeError):
                runtime_manager.read_state(self.project)
        read.assert_called_once()
        sleep.assert_not_called()

    def test_product_stop_retries_active_and_session_reads_but_only_acknowledges_queue(self):
        original = Path.read_text
        counts = {}
        def collide(path, *args, **kwargs):
            counts[path] = counts.get(path, 0) + 1
            if counts[path] == 1:
                raise self.denied()
            return original(path, *args, **kwargs)
        with patch.object(Path, 'read_text', autospec=True, side_effect=collide), \
                patch.object(runtime_manager, 'same_process', return_value=True), \
                patch.object(runtime_manager.time, 'sleep'):
            result = runtime_manager.send_command(self.project, {'kind': 'stop'}, mode='product')
        self.assertEqual(counts, {self.path: 2, self.session / 'state.json': 2})
        self.assertEqual(result['acknowledgement'], 'queued_only')
        self.assertFalse(result['game_response_verified'])
        marker = json.loads((self.session / 'stop.json').read_text(encoding='utf-8'))
        self.assertEqual(marker['generation'], 7)
        self.assertEqual(marker['id'], result['queued'])

    def test_failed_active_or_session_read_cannot_queue_or_report_stop_success(self):
        original = Path.read_text
        for failing_path in (self.path, self.session / 'state.json'):
            error = self.denied()
            def fail(path, *args, **kwargs):
                if path == failing_path:
                    raise error
                return original(path, *args, **kwargs)
            with self.subTest(path=failing_path), patch.object(Path, 'read_text', autospec=True, side_effect=fail), \
                    patch.object(runtime_manager, 'same_process', return_value=True), \
                    patch.object(runtime_manager, 'STATE_READ_MAX_ATTEMPTS', 2), \
                    patch.object(runtime_manager.time, 'sleep'):
                with self.assertRaises(PermissionError) as caught:
                    runtime_manager.send_command(self.project, {'kind': 'stop'}, mode='product')
            self.assertIs(caught.exception, error)
            self.assertFalse((self.session / 'commands').exists())
            self.assertFalse((self.session / 'stop.json').exists())

    def test_session_generation_changed_during_retry_is_still_rejected(self):
        original = Path.read_text
        # The saved session is replaced during the read collision. The helper
        # must return the actual new content; send_command must revalidate it.
        calls = [0]
        def race(path, *args, **kwargs):
            if path == self.session / 'state.json':
                calls[0] += 1
                if calls[0] == 1:
                    path.write_text(json.dumps({**self.state, 'generation': 8}), encoding='utf-8')
                    raise self.denied(32)
            return original(path, *args, **kwargs)
        with patch.object(Path, 'read_text', autospec=True, side_effect=race), \
                patch.object(runtime_manager, 'same_process', return_value=True), \
                patch.object(runtime_manager.time, 'sleep'):
            with self.assertRaisesRegex(RuntimeError, '관측 세대'):
                runtime_manager.send_command(self.project, {'kind': 'stop'}, mode='product')
        self.assertEqual(calls[0], 2)
        self.assertFalse((self.session / 'commands').exists())
        self.assertFalse((self.session / 'stop.json').exists())

    @unittest.skipUnless(os.name == 'nt', 'requires Windows file sharing semantics')
    def test_actual_denied_read_then_release_uses_new_file_contents(self):
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32,
                                      ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
        kernel.CreateFileW.restype = ctypes.c_void_p
        kernel.CloseHandle.argtypes, kernel.CloseHandle.restype = [ctypes.c_void_p], ctypes.c_int
        handle = kernel.CreateFileW(str(self.path), 0x80000000, 0, None, 3, 0x80, None)
        self.assertIsNotNone(handle)
        self.assertNotEqual(handle, ctypes.c_void_p(-1).value)
        original, failures = Path.read_text, []
        replacement = {**self.state, 'generation': 8, 'updated_at': '2021-01-01T00:00:00+00:00'}
        def read_then_release(path, *args, **kwargs):
            nonlocal handle
            try:
                return original(path, *args, **kwargs)
            except PermissionError as error:
                failures.append(error)
                self.assertTrue(kernel.CloseHandle(handle))
                handle = None
                self.path.write_text(json.dumps(replacement), encoding='utf-8')
                raise
        try:
            with patch.object(Path, 'read_text', autospec=True, side_effect=read_then_release) as read, \
                    patch.object(runtime_manager, 'same_process', return_value=True):
                state = runtime_manager.read_state(self.project)
            self.assertEqual(read.call_count, 2)
            self.assertEqual(len(failures), 1)
            self.assertEqual(state, {**replacement, 'running': True})
        finally:
            if handle is not None:
                kernel.CloseHandle(handle)



class BindingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def preset(self, name, key, *, version="4.0", modifier=""):
        path = self.root / f"{name}.{version}.binds"
        path.write_text(f'<Root PresetName="{name}" MajorVersion="{version.split(".")[0]}">'
                        f'<PitchUpButton><Primary Device="Keyboard" Key="{key}">{modifier}</Primary></PitchUpButton>'
                        '</Root>', encoding="utf-8")
        return path

    def test_four_contexts_use_their_own_presets(self):
        (self.root / "StartPreset.4.start").write_text("General\nShip\nSurface\nFoot\n", encoding="utf-8")
        for name, key in (("General", "Key_A"), ("Ship", "Key_B"), ("Surface", "Key_C"), ("Foot", "Key_D")):
            self.preset(name, key)
        result = read_bindings(self.root)
        self.assertTrue(result["confirmed"])
        keys = [result["actions_by_context"][context]["PitchUpButton"][0]["key"]
                for context in ("general", "ship", "srv", "on_foot")]
        self.assertEqual(keys, ["Key_A", "Key_B", "Key_C", "Key_D"])
        self.assertEqual(result["actions"]["PitchUpButton"][0]["key"], "Key_A")

    def test_generation_four_selector_does_not_read_legacy_preset(self):
        (self.root / "StartPreset.start").write_text("Legacy", encoding="utf-8")
        (self.root / "StartPreset.4.start").write_text("Current", encoding="utf-8")
        self.preset("Legacy", "Key_A", version="3.0")
        self.preset("Current", "Key_B", version="3.0")
        self.preset("Current", "Key_C", version="4.0")
        result = read_bindings(self.root)
        self.assertTrue(result["confirmed"])
        self.assertEqual(result["actions"]["PitchUpButton"][0]["key"], "Key_C")

    def test_empty_middle_slot_does_not_shift_contexts(self):
        (self.root / "StartPreset.4.start").write_text("General\n\nSurface\nFoot\n", encoding="utf-8")
        self.preset("General", "Key_A")
        result = read_bindings(self.root)
        self.assertFalse(result["confirmed"])
        self.assertEqual(result["actions"], {})

    def test_missing_context_is_explicit_and_not_substituted(self):
        (self.root / "StartPreset.4.start").write_text("General\nShip\nSurface\nFoot\n", encoding="utf-8")
        self.preset("General", "Key_A")
        result = read_bindings(self.root)
        self.assertFalse(result["confirmed"])
        self.assertEqual(result["actions_by_context"]["ship"], {})
        self.assertIn("Ship", result["unresolved_presets"])

    def test_default_preset_match_is_exact_not_prefix(self):
        (self.root / "StartPreset.4.start").write_text("KeyboardMouseOnly", encoding="utf-8")
        install = self.root / "game"
        schemes = install / "Products" / "elite-dangerous-odyssey-64" / "ControlSchemes"
        schemes.mkdir(parents=True)
        for name, key in (("KeyboardMouseOnly", "Key_A"), ("KeyboardMouseOnlyYaw", "Key_B")):
            (schemes / f"{name}.binds").write_text(f'<Root PresetName="{name}" MajorVersion="4"><UIUp><Primary Device="Keyboard" Key="{key}"/></UIUp></Root>', encoding="utf-8")
        result = read_bindings(self.root, install)
        self.assertTrue(result["confirmed"])
        self.assertEqual(result["actions"]["UIUp"][0]["key"], "Key_A")

    def test_nonkeyboard_modifier_is_not_silently_removed(self):
        (self.root / "StartPreset.4.start").write_text("Custom", encoding="utf-8")
        self.preset("Custom", "Key_A", modifier='<Modifier Device="Joystick" Key="Joy_1"/>')
        self.assertNotIn("PitchUpButton", read_bindings(self.root)["actions"])

    def test_selector_and_binding_changes_invalidate_confirmed_result(self):
        selector = self.root / "StartPreset.4.start"
        selector.write_text("Custom", encoding="utf-8")
        file = self.preset("Custom", "Key_A")
        result = read_bindings(self.root)
        self.assertTrue(bindings_unchanged(result))
        file.write_text(file.read_text(encoding="utf-8").replace("Key_A", "Key_B"), encoding="utf-8")
        self.assertFalse(bindings_unchanged(result))
        result = read_bindings(self.root)
        selector.write_text("Another", encoding="utf-8")
        self.assertFalse(bindings_unchanged(result))

    def test_ambiguous_legacy_generation_is_not_guessed(self):
        (self.root / "StartPreset.start").write_text("Custom", encoding="utf-8")
        self.preset("Custom", "Key_A", version="3.0")
        self.preset("Custom", "Key_B", version="4.0")
        self.assertFalse(read_bindings(self.root)["confirmed"])



class InputGuardTests(unittest.TestCase):
    def setUp(self):
        self.target = {"pid": 42, "creation": 1234, "path": r"C:\Game\EliteDangerous64.exe"}
        self.stop = threading.Event()
        self.guard = windows.InputGuard(self.target, self.stop)
        self.same_process_impl = windows.same_process
        self.identity = patch.object(windows, "same_process", return_value=True).start()
        self.foreground = patch.object(windows, "foreground_pid", return_value=42).start()
        self.send = patch.object(self.guard, "_send").start()
        self.addCleanup(patch.stopall)

    def test_wrong_foreground_or_identity_sends_nothing(self):
        self.foreground.return_value = 7
        with self.assertRaises(RuntimeError):
            self.guard.press("Key_A")
        self.send.assert_not_called()
        self.foreground.return_value = 42
        self.identity.return_value = False
        with self.assertRaises(RuntimeError):
            self.guard.press("Key_A")
        self.send.assert_not_called()

    def test_stop_before_input_sends_nothing(self):
        self.stop.set()
        with self.assertRaises(RuntimeError):
            self.guard.press("Key_A")
        self.send.assert_not_called()

    def test_modifiers_and_primary_are_released_in_reverse_order(self):
        self.guard.press("Key_A", ["Key_LeftControl", "Key_LeftShift"], seconds=.001)
        self.assertEqual([(call.args[0], call.kwargs.get("up", False)) for call in self.send.call_args_list],
                         [("Key_LeftControl", False), ("Key_LeftShift", False), ("Key_A", False),
                          ("Key_A", True), ("Key_LeftShift", True), ("Key_LeftControl", True)])
        self.assertEqual(self.guard.held, [])

    def test_primary_failure_releases_already_delivered_modifier(self):
        def simulate(key, up=False):
            if key == "Key_A" and not up:
                raise OSError("injected failure")
        self.send.side_effect = simulate
        with self.assertRaises(OSError):
            self.guard.press("Key_A", ["Key_LeftControl"])
        self.assertEqual(self.send.call_args_list[-1].args, ("Key_LeftControl",))
        self.assertTrue(self.send.call_args_list[-1].kwargs["up"])
        self.assertEqual(self.guard.held, [])

    def test_key_up_failure_remains_recoverable_and_sets_stop(self):
        self.guard.held = ["Key_LeftControl", "Key_A"]
        def simulate(key, up=False):
            if key == "Key_LeftControl":
                raise OSError("injected key-up failure")
        self.send.side_effect = simulate
        with self.assertRaises(OSError):
            self.guard.release_all()
        self.assertEqual(self.guard.held, ["Key_LeftControl"])
        self.assertTrue(self.stop.is_set())
        self.send.side_effect = None
        self.guard.release_all()
        self.assertEqual(self.guard.held, [])

    def test_stop_mid_hold_releases_key_and_reports_interruption(self):
        with patch.object(self.stop, "wait", return_value=True):
            with self.assertRaises(RuntimeError):
                self.guard.press("Key_A", seconds=.1)
        self.assertEqual(self.guard.held, [])
        self.assertTrue(self.send.call_args_list[-1].kwargs["up"])

    def test_foreground_change_mid_hold_is_not_success(self):
        self.foreground.side_effect = [42, 7]
        with self.assertRaises(RuntimeError):
            self.guard.press("Key_A", seconds=.1)
        self.assertEqual(self.guard.held, [])

    def test_unknown_keys_or_invalid_hold_do_not_send_input(self):
        for key, duration in (("Key_Unsupported", .1), ("Key_A", 0), ("Key_A", 3), ("Key_A", float("nan"))):
            with self.assertRaises(ValueError):
                self.guard.press(key, seconds=duration)
        self.send.assert_not_called()

    def test_pid_reuse_is_not_the_same_process(self):
        with patch.object(windows, "process_identity", return_value={**self.target, "creation": 9999}):
            self.assertFalse(self.same_process_impl(self.target))

    def test_hotkey_conflict_prevents_runner_ready(self):
        if windows.os.name != "nt":
            self.skipTest("Windows hotkey registration")
        fake_user = SimpleNamespace(RegisterHotKey=Mock(return_value=0), UnregisterHotKey=Mock(return_value=1))
        with patch.object(windows, "user", fake_user):
            with self.assertRaisesRegex(windows.HotkeyConflictError, r"Ctrl\+Alt\+F12"):
                with windows.StopHotkey(self.stop):
                    self.fail("Conflicting stop key must not enter the live section")

    def test_stop_key_conflict_names_every_taken_key_and_releases_the_rest(self):
        if windows.os.name != "nt":
            self.skipTest("Windows hotkey registration")
        # F12 taken, F9 free, F10 taken, F11 free: all keys are probed in one pass.
        fake_user = SimpleNamespace(
            RegisterHotKey=Mock(side_effect=[0, 1, 0, 1]),
            UnregisterHotKey=Mock(return_value=1),
        )
        with patch.object(windows, "user", fake_user), use_language("en"):
            with self.assertRaises(windows.HotkeyConflictError) as raised:
                with windows.StopHotkey(self.stop, queue.SimpleQueue()):
                    self.fail("Conflicting stop key must not enter the live section")
        self.assertIn("hotkeys Ctrl+Alt+F10, Ctrl+Alt+F12,", str(raised.exception))
        self.assertNotIn("F9", str(raised.exception))
        self.assertEqual([call.args[1] for call in fake_user.UnregisterHotKey.call_args_list], [2, 4])

    def test_assistive_key_conflict_keeps_free_keys_and_warns(self):
        if windows.os.name != "nt":
            self.skipTest("Windows hotkey registration")
        # F12 and F9 free, F10 taken, F11 free.
        fake_user = SimpleNamespace(
            RegisterHotKey=Mock(side_effect=[1, 1, 0, 1]),
            UnregisterHotKey=Mock(return_value=1),
            PeekMessageW=Mock(return_value=0),
        )
        with patch.object(windows, "user", fake_user), use_language("en"):
            with windows.StopHotkey(self.stop, queue.SimpleQueue()) as hotkeys:
                self.assertIsNone(hotkeys.error)
                self.assertIn("hotkey Ctrl+Alt+F10, so that key is not working", hotkeys.warning)
                fake_user.UnregisterHotKey.assert_not_called()
        self.assertEqual(sorted(call.args[1] for call in fake_user.UnregisterHotKey.call_args_list), [1, 2, 4])

    def test_no_conflict_has_no_warning(self):
        if windows.os.name != "nt":
            self.skipTest("Windows hotkey registration")
        fake_user = SimpleNamespace(
            RegisterHotKey=Mock(return_value=1),
            UnregisterHotKey=Mock(return_value=1),
            PeekMessageW=Mock(return_value=0),
        )
        with patch.object(windows, "user", fake_user):
            with windows.StopHotkey(self.stop, queue.SimpleQueue()) as hotkeys:
                self.assertIsNone(hotkeys.warning)
                self.assertIsNone(hotkeys.error)

    def test_hotkey_messages_name_every_taken_key_in_both_languages(self):
        for lang, expected in (("en", "Intel graphics"), ("ko", "인텔 그래픽")):
            with self.subTest(lang=lang), use_language(lang):
                for message in (windows.hotkey_conflict_message(["F9", "F12"]),
                                windows.hotkey_unbound_message(["F9", "F11"])):
                    self.assertIn(expected, message)
                self.assertIn("Ctrl+Alt+F9, Ctrl+Alt+F12", windows.hotkey_conflict_message(["F9", "F12"]))
                self.assertIn("Ctrl+Alt+F9, Ctrl+Alt+F11", windows.hotkey_unbound_message(["F9", "F11"]))

    def test_hotkey_messages_use_singular_for_one_key(self):
        with use_language("en"):
            self.assertIn("accessibility hotkey Ctrl+Alt+F12,", windows.hotkey_conflict_message(["F12"]))
            one = windows.hotkey_unbound_message(["F11"])
            self.assertIn("so that key is not working", one)
            self.assertIn("To get it back", one)
            two = windows.hotkey_unbound_message(["F9", "F11"])
            self.assertIn("hotkeys Ctrl+Alt+F9, Ctrl+Alt+F11, so those keys are not working", two)
            self.assertIn("To get them back", two)

    @unittest.skipUnless(ctypes.sizeof(ctypes.c_void_p) == 8, "x64 layout")
    def test_x64_input_layout_matches_windows_abi(self):
        self.assertEqual(ctypes.sizeof(windows.INPUT), 40)
        self.assertEqual(ctypes.sizeof(windows.KEYBDINPUT), 24)



class ProcessIdentityTests(unittest.TestCase):
    def test_exited_process_is_not_alive_and_handle_is_closed(self):
        def exit_code(handle, output):
            output._obj.value = 0
            return 1

        fake_kernel = SimpleNamespace(
            OpenProcess=Mock(return_value=0x123456789),
            GetExitCodeProcess=Mock(side_effect=exit_code),
            QueryFullProcessImageNameW=Mock(),
            CloseHandle=Mock(),
        )
        with patch.object(windows, "kernel", fake_kernel):
            self.assertIsNone(windows.process_identity(42))
        fake_kernel.QueryFullProcessImageNameW.assert_not_called()
        fake_kernel.CloseHandle.assert_called_once_with(0x123456789)

    def test_exit_code_query_failure_is_not_treated_as_active(self):
        fake_kernel = SimpleNamespace(
            OpenProcess=Mock(return_value=0x123456789),
            GetExitCodeProcess=Mock(return_value=0),
            QueryFullProcessImageNameW=Mock(),
            CloseHandle=Mock(),
        )
        with patch.object(windows, "kernel", fake_kernel):
            self.assertIsNone(windows.process_identity(42))
        fake_kernel.QueryFullProcessImageNameW.assert_not_called()
        fake_kernel.CloseHandle.assert_called_once_with(0x123456789)



class StartIdleClosedGuiTests(unittest.TestCase):
    """Regression tests for idle closed access-gui shells not blocking new product start() calls."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.project = Path(self.temp.name)
        self.active_path = self.project / 'runtime' / 'active.json'
        self.runner_id = {'pid': os.getpid(), 'creation': 12345, 'path': 'access-gui.exe'}

    def _write_active(self, **overrides):
        state = {
            'mode': 'product',
            'phase': 'closed',
            'session_id': 'prev-gui-session',
            'session_directory': str(self.project / 'runtime' / 'sessions' / 'prev-gui-session'),
            'runner': self.runner_id,
            'product_running': False,
            'owned_game_handle_retained': False,
            'updated_at': runtime_manager.now(),
            **overrides,
        }
        runtime_manager.atomic_json(self.active_path, state)

    def test_idle_closed_or_failed_gui_shell_unblocks_product_start(self):
        for prev_phase in ('closed', 'failed'):
            with self.subTest(prev_phase=prev_phase):
                self._write_active(phase=prev_phase)
                started_configs = []
                with patch.object(runtime_manager, 'same_process', return_value=True), \
                        patch.object(runtime_manager, 'run_worker', side_effect=started_configs.append):
                    runtime_manager.start(self.project, foreground=True, mode='product')
                self.assertEqual(len(started_configs), 1)
                self.assertEqual(started_configs[0]['mode'], 'product')

    def test_live_active_or_retained_worker_still_blocks_start(self):
        blocking_cases = [
            ('retained_handle_even_if_closed_blocks_product', {'phase': 'closed', 'owned_game_handle_retained': True}, 'product'),
            ('recovery_required_blocks_product', {'phase': 'product_recovery_required'}, 'product'),
        ]
        for name, overrides, start_mode in blocking_cases:
            with self.subTest(case=name):
                self._write_active(**overrides)
                with patch.object(runtime_manager, 'same_process', return_value=True), \
                        patch.object(runtime_manager, 'run_worker') as worker:
                    with self.assertRaises(RuntimeError):
                        runtime_manager.start(self.project, foreground=True, mode=start_mode)
                    worker.assert_not_called()

    def test_held_coordinator_lock_still_blocks_even_when_active_json_is_closed(self):
        self._write_active(phase='closed')
        lock_path = self.project / 'runtime' / 'coordinator.lock'
        with runtime_manager.FileLease(lock_path):
            with patch.object(runtime_manager, 'same_process', return_value=True), \
                    patch.object(runtime_manager, 'run_worker') as worker:
                with self.assertRaises(RuntimeError):
                    runtime_manager.start(self.project, foreground=True, mode='product')
                worker.assert_not_called()


if __name__ == "__main__":
    unittest.main()
