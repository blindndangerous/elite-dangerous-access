"""The mod does not steer while the pilot moves a stick or a controller."""
from __future__ import annotations

import ctypes
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from elite_access.compass_align_assist import CompassAlignAssist
from elite_access.i18n import use_language
from elite_access.runtime.assists import AssistsMixin
from elite_access.stick_input import (
    Axis,
    SteeringSticks,
    WindowsDevices,
    describe_watched_axes,
    device_ids,
    format_axis_label,
    steering_axes,
)

BINDS = b'''<?xml version="1.0" encoding="UTF-8" ?>
<Root PresetName="Mine" MajorVersion="4" MinorVersion="2">
 <YawAxisRaw><Binding Device="231D0201" Key="Joy_RZAxis" /><Inverted Value="1" /><Deadzone Value="0.00000000" /></YawAxisRaw>
 <YawAxis_Landing><Binding Device="{NoDevice}" Key="" /><Deadzone Value="0.0" /></YawAxis_Landing>
 <RollAxisRaw><Binding Device="231D0201" Key="Joy_XAxis" /><Deadzone Value="0.20000000" /></RollAxisRaw>
 <PitchAxisRaw><Binding Device="GamePad" Key="Pad_LStickY" /><Deadzone Value="0.0" /></PitchAxisRaw>
 <ThrottleAxis><Binding Device="231D0201" Key="Joy_ZAxis" /></ThrottleAxis>
</Root>'''
MAPPINGS = b'''<Root><T16000M><PID>B10A</PID><VID>044F</VID></T16000M>
<T-Rudder><PID>B679</PID><VID>044F</VID><Alternative><PID>b687</PID><VID>044f</VID></Alternative></T-Rudder></Root>'''
REST = (0.0, 0.0, 1.0, 0.0, 0.0, 0.0)  # the throttle lever rests at its end


class _Devices:
    def __init__(self, sticks=None, pads=None):
        self.connected, self.positions, self.thumbs, self.searches = sticks or {}, {}, pads or {}, 0

    def sticks(self):
        self.searches += 1
        return dict(self.connected)

    def pads(self):
        return list(self.thumbs)

    def stick(self, slot):
        return self.positions.get(slot, REST) if slot in self.connected else None

    def pad(self, slot):
        return self.thumbs.get(slot)


class StickInputTests(unittest.TestCase):
    def setUp(self):
        self.now = 1_000_000_000
        self.devices = _Devices({2: (0x231D, 0x0201), 0: (0x1111, 0x2222)})

    def _sticks(self, axes=None):
        return SteeringSticks(
            steering_axes(BINDS) if axes is None else axes, MAPPINGS, devices=self.devices, clock_ns=lambda: self.now)

    def test_only_the_axes_that_turn_the_ship_are_taken(self):
        self.assertEqual(steering_axes(BINDS), (
            Axis('231D0201', 'Joy_RZAxis'), Axis('GamePad', 'Pad_LStickY'), Axis('231D0201', 'Joy_XAxis', 0.2)))

    def test_names_become_devices(self):
        self.assertEqual(device_ids('231D0201', None), {(0x231D, 0x0201)})
        self.assertEqual(device_ids('T16000M', MAPPINGS), {(0x044F, 0xB10A)})
        self.assertEqual(device_ids('T-Rudder', MAPPINGS), {(0x044F, 0xB679), (0x044F, 0xB687)})
        self.assertEqual(device_ids('Unheard Of', MAPPINGS), frozenset())

    def test_steering_counts_and_the_throttle_or_another_stick_do_not(self):
        sticks = self._sticks()
        self.assertEqual(sticks.state(), (False, 0))
        self.devices.positions[0] = (1.0, 1.0, 1.0, 1.0, 0.0, 0.0)  # a stick that the game does not use to steer
        self.assertFalse(sticks.state()[0])
        self.devices.positions[2] = (0.15, 0.0, -1.0, 0.05, 0.0, 0.0)  # within the dead zones
        self.assertFalse(sticks.state()[0])
        self.devices.positions[2] = (0.0, 0.0, 1.0, -0.3, 0.0, 0.0)  # the twist
        self.assertEqual(sticks.state(), (True, self.now))
        let_go = self.now
        self.now += 50_000_000
        self.devices.positions[2] = REST
        self.assertEqual(sticks.state(), (False, let_go))

    def test_a_controller_is_noticed(self):
        self.devices.thumbs[1] = (0.0, 0.9, 0.0, 0.0)
        self.assertTrue(self._sticks().state()[0])
        self.devices.thumbs[1] = (0.9, 0.2, 0.9, 0.9)  # up and down is the only bound direction, and it rests
        self.assertFalse(self._sticks().state()[0])

    def test_a_stick_plugged_in_later_is_found(self):
        self.devices.connected.clear()
        sticks = self._sticks([Axis('T16000M', 'Joy_YAxis')])
        self.assertFalse(sticks.state()[0])
        self.devices.connected[3], self.devices.positions[3] = (0x044F, 0xB10A), (0.0, -1.0, 0, 0, 0, 0)
        self.now += 5_000_000_000
        self.assertFalse(sticks.state()[0])
        self.assertEqual(self.devices.searches, 1)
        self.now += 6_000_000_000
        self.assertTrue(sticks.state()[0])
        del self.devices.connected[3]  # pulled out again
        self.assertFalse(sticks.state()[0])

    def test_trouble_with_the_devices_leaves_the_keyboard(self):
        def broken():
            raise OSError('no joystick functions')
        sticks = SteeringSticks(steering_axes(BINDS), open_devices=broken, clock_ns=lambda: self.now)
        self.assertEqual(sticks.state(), (False, 0))
        for bindings in (None, {}, {'presets': ['Gone'], 'files': []}):
            self.assertEqual(SteeringSticks.from_bindings(bindings, None).state(), (False, 0))

    def test_the_help_waits_for_the_stick(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'Mine.4.2.binds'
            path.write_bytes(BINDS)
            worker = AssistsMixin()
            worker.bindings = {'presets': ['Other', 'Mine', 'Other', 'Other'], 'files': [{'path': str(path), 'preset': 'Mine'}]}
            worker.install = {'executable': str(Path(folder) / 'game.exe')}
            worker.input_observer = SimpleNamespace(gate=SimpleNamespace(
                clock_ns=lambda: self.now, human_input_state=lambda: (False, 0)))
            keys = []
            assist = CompassAlignAssist(key_sender=lambda key, *_a: keys.append(key) or True,
                                        human_input_probe=worker._steering_probe, clock_ns=lambda: self.now)
            assist._ensure_thread_locked = lambda: None
            assist.set_escape_vector_mode(True)
            snap = SimpleNamespace(active=True, in_front=True, off_axis_deg=40.0, azimuth_deg=40.0, elevation_deg=0.0)
            with patch('elite_access.stick_input.WindowsDevices', lambda: self.devices), \
                    patch.object(SteeringSticks.__init__, '__kwdefaults__',
                                 {**SteeringSticks.__init__.__kwdefaults__, 'open_devices': lambda: self.devices}):
                for position, pressed in ((-0.5, 0), (0.0, 0), (0.0, 1)):
                    self.devices.positions[2] = (0.0, 0.0, 1.0, position, 0.0, 0.0)
                    assist.update_compass(snap)
                    assist.step_once()
                    self.assertEqual(len(keys), pressed, position)
                    self.now += 150_000_000  # the help waits 0.22 seconds after the last movement
            self.assertIsInstance(worker._steering_sticks[1]._lock, type(threading.Lock()))

    def test_joy_u_and_v_axes_are_watched_on_fifth_and_sixth_slots(self):
        sticks = self._sticks([Axis('231D0201', 'Joy_UAxis'), Axis('231D0201', 'Joy_VAxis')])
        self.devices.positions[2] = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
        self.assertFalse(sticks.state()[0])
        self.assertEqual(sticks.watched_axes(), (('stick', 2, 4, 0.08), ('stick', 2, 5, 0.08)))
        self.devices.positions[2] = (0.0, 0.0, 0.0, 0.0, 0.5, 0.0)
        self.assertTrue(sticks.state()[0])
        self.devices.positions[2] = (0.0, 0.0, 0.0, 0.0, 0.0, -0.5)
        self.assertTrue(sticks.state()[0])

    def test_single_slot_stick_normalization_queries_ranges_and_clamps(self):
        class _FakeJoy:
            def __init__(self):
                self.caps_calls = []

            def joyGetPosEx(self, slot, info_ptr):
                if slot != 2:
                    return 1
                struct = info_ptr._obj
                struct.x = 0
                struct.y = 65535
                struct.z = 32767
                struct.r = 70000  # slightly over max -> clamped to 1.0
                struct.u = 100    # high == low -> 0.0
                struct.v = 16384
                return 0

            def joyGetDevCapsW(self, slot, caps_ptr, _size):
                self.caps_calls.append(slot)
                if slot != 2:
                    return 1
                caps = caps_ptr._obj
                caps.x0, caps.x1 = 0, 65535
                caps.y0, caps.y1 = 0, 65535
                caps.z0, caps.z1 = 0, 65534
                caps.r0, caps.r1 = 0, 65535
                caps.u0, caps.u1 = 0, 0
                caps.v0, caps.v1 = 0, 65535
                return 0

        fake_joy = _FakeJoy()
        with patch('elite_access.stick_input.ctypes.WinDLL', return_value=fake_joy):
            dev = WindowsDevices()
        self.assertIsNone(dev.stick(0))
        pos = dev.stick(2)
        self.assertIsNotNone(pos)
        self.assertEqual(fake_joy.caps_calls, [2])
        self.assertAlmostEqual(pos[0], -1.0)
        self.assertAlmostEqual(pos[1], 1.0)
        self.assertAlmostEqual(pos[2], 0.0)
        self.assertAlmostEqual(pos[3], 1.0)
        self.assertEqual(pos[4], 0.0)
        self.assertAlmostEqual(pos[5], -0.5, places=3)
        # Second single-slot read reuses cached axis ranges
        dev.stick(2)
        self.assertEqual(fake_joy.caps_calls, [2])

    def test_format_axis_label_bilingual_ko_and_en(self):
        cases = (
            ('Joy_XAxis', 'X축', 'X axis'),
            ('Joy_YAxis', 'Y축', 'Y axis'),
            ('Joy_ZAxis', 'Z축', 'Z axis'),
            ('Joy_RZAxis', 'RZ 회전축', 'RZ rotation axis'),
            ('Joy_RXAxis', 'RX 회전축', 'RX rotation axis'),
            ('Joy_RYAxis', 'RY 회전축', 'RY rotation axis'),
            ('Joy_UAxis', 'U축', 'U axis'),
            ('Joy_VAxis', 'V축', 'V axis'),
            ('Pad_LStickX', '왼쪽 스틱 X축', 'Left stick X axis'),
            ('Pad_LStickY', '왼쪽 스틱 Y축', 'Left stick Y axis'),
            ('Pad_RStickX', '오른쪽 스틱 X축', 'Right stick X axis'),
            ('Pad_RStickY', '오른쪽 스틱 Y축', 'Right stick Y axis'),
            ('LStickX', '왼쪽 스틱 X축', 'Left stick X axis'),
            ('Joy_Slider1', 'Slider1 축', 'Slider1 axis'),
            ('Pad_LT', '패드 LT', 'Pad LT'),
        )
        for key, expected_ko, expected_en in cases:
            with use_language('ko'):
                self.assertEqual(format_axis_label(key), expected_ko)
            with use_language('en'):
                self.assertEqual(format_axis_label(key), expected_en)
            self.assertEqual(format_axis_label(key, lang='ko'), expected_ko)
            self.assertEqual(format_axis_label(key, lang='en'), expected_en)

        self.assertEqual(format_axis_label(Axis('231D0201', 'Joy_RZAxis', 0.1), slot=2, lang='ko'), '스틱 슬롯 2 RZ 회전축')
        self.assertEqual(format_axis_label(Axis('231D0201', 'Joy_RZAxis', 0.1), slot=2, lang='en'), 'Stick slot 2 RZ rotation axis')
        self.assertEqual(format_axis_label(Axis('GamePad', 'Pad_LStickY'), slot=1, lang='ko'), '패드 슬롯 1 왼쪽 스틱 Y축')
        self.assertEqual(format_axis_label(Axis('GamePad', 'Pad_LStickY'), slot=1, lang='en'), 'Pad slot 1 Left stick Y axis')
        self.assertEqual(format_axis_label(4, kind='stick', slot=0, lang='ko'), '스틱 슬롯 0 U축')
        self.assertEqual(format_axis_label(2, kind='pad', slot=1, lang='en'), 'Pad slot 1 Right stick X axis')
        self.assertEqual(format_axis_label('   ', lang='ko'), '')
        with self.assertRaises(ValueError):
            format_axis_label('Joy_XAxis', slot=-1)
        with self.assertRaises(ValueError):
            format_axis_label('Joy_XAxis', slot=True)
        with self.assertRaises(TypeError):
            format_axis_label(None)  # type: ignore[arg-type]

    def test_describe_watched_axes_tracks_single_slot_and_deduplicates(self):
        self.devices.thumbs[1] = (0.0, 0.0, 0.0, 0.0)
        axes = steering_axes(BINDS) + (
            Axis('231D0201', 'Joy_RZAxis', 0.15),  # duplicate slot+axis with different rest
            Axis('231D0201', 'Joy_RXAxis', 0.0),
            Axis('231D0201', 'Joy_UAxis', 0.0),
        )
        sticks = self._sticks(axes)
        self.assertEqual(sticks.describe_watched_axes(lang='ko'), ())
        self.assertEqual(describe_watched_axes(sticks, lang='en'), ())

        sticks.state()
        self.assertEqual(
            sticks.describe_watched_axes(lang='ko'),
            (
                '스틱 슬롯 2 RZ 회전축',
                '패드 슬롯 1 왼쪽 스틱 Y축',
                '스틱 슬롯 2 X축',
                '스틱 슬롯 2 RX 회전축',
                '스틱 슬롯 2 U축',
            ),
        )
        self.assertEqual(
            describe_watched_axes(sticks, lang='en'),
            (
                'Stick slot 2 RZ rotation axis',
                'Pad slot 1 Left stick Y axis',
                'Stick slot 2 X axis',
                'Stick slot 2 RX rotation axis',
                'Stick slot 2 U axis',
            ),
        )
        self.assertEqual(
            describe_watched_axes([('stick', 2, 0, 0.1), ('stick', 2, 0, 0.2), ('pad', 1, 3, 0.27)], lang='en'),
            ('Stick slot 2 X axis', 'Pad slot 1 Right stick Y axis'),
        )
        with self.assertRaises(ValueError):
            describe_watched_axes([('stick', True, 0, 0.08)], lang='en')

        # Device read failure clears watched axes cleanly
        with patch.object(self.devices, 'stick', side_effect=OSError('read error')):
            self.assertEqual(sticks.state(), (False, 0))
        self.assertEqual(sticks.watched_axes(), ())
        self.assertEqual(describe_watched_axes(sticks, lang='ko'), ())


if __name__ == '__main__':
    unittest.main()
