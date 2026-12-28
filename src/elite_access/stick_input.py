"""Notices when the pilot steers with a stick or a controller, so that the mod does not steer against them.

The game's key bindings name the axes for pitch, yaw and roll, and the game's own list of devices says which
hardware a name stands for. Only those axes are read, so a throttle lever that rests anywhere counts for nothing.
Sticks are read through Windows' joystick functions and Xbox controllers through XInput. Both only read.
Tried with a VKB stick (2026-12-24). Every other device rests on the documentation alone.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
import threading
import time
from typing import Any, Callable, Iterable
import xml.etree.ElementTree as ET

from .i18n import pick, t

STEERING_AXES = tuple(
    f'{turn}{kind}' for turn in ('YawAxis', 'PitchAxis', 'RollAxis') for kind in ('Raw', '_Landing', 'Alternate'))
STICK_REST = 0.08  # our own choice, as part of the way from the middle to the end
PAD_REST = 0.27  # just above what Microsoft names for the looser right thumb stick
SEARCH_AGAIN_S = 10.0
# Windows winmm exposes axes X, Y, Z, R, U and V (indices 0..5); Elite bindings name 5th/6th axes RX/RY or U/V.
_WINDOWS_AXIS = {
    'Joy_XAxis': 0, 'Joy_YAxis': 1, 'Joy_ZAxis': 2, 'Joy_RZAxis': 3,
    'Joy_RXAxis': 4, 'Joy_RYAxis': 5, 'Joy_UAxis': 4, 'Joy_VAxis': 5,
}
_STICK_INDEX_KEYS = ('Joy_XAxis', 'Joy_YAxis', 'Joy_ZAxis', 'Joy_RZAxis', 'Joy_UAxis', 'Joy_VAxis')
_PAD_AXIS = {'LStickX': 0, 'LStickY': 1, 'RStickX': 2, 'RStickY': 3}
_PAD_INDEX_KEYS = ('Pad_LStickX', 'Pad_LStickY', 'Pad_RStickX', 'Pad_RStickY')
_PAD_NAMES = ('GamePad', 'XB360 Pad')


@dataclass(frozen=True)
class Axis:
    device: str  # the name in the bindings, such as "231D0201" or "T16000M"
    key: str
    rest: float = 0.0  # the dead zone that the player set in the game


def steering_axes(binds: bytes) -> tuple[Axis, ...]:
    """The axes that turn the ship, from the game's bindings file."""
    found = []
    root = ET.fromstring(binds)
    for name in STEERING_AXES:
        for entry in root.findall(name):
            bound = entry.find('Binding')
            device, key = (bound.get('Device'), bound.get('Key')) if bound is not None else (None, None)
            if not device or device in ('{NoDevice}', 'Keyboard', 'Mouse') or not key:
                continue
            zone = entry.find('Deadzone')
            try:
                rest = min(0.9, max(0.0, float(zone.get('Value')))) if zone is not None else 0.0
            except (TypeError, ValueError):
                rest = 0.0
            axis = Axis(device, key, rest)
            if axis not in found:
                found.append(axis)
    return tuple(found)


def device_ids(name: str, mappings: bytes | None) -> frozenset[tuple[int, int]]:
    """Maker and product numbers behind a device name. An unlisted device is named by the numbers themselves."""
    if len(name) == 8:
        try:
            return frozenset({(int(name[:4], 16), int(name[4:], 16))})
        except ValueError:
            pass
    found = set()
    if mappings:
        for entry in (child for child in ET.fromstring(mappings) if child.tag == name):
            for place in (entry, *entry.findall('Alternative')):
                try:
                    found.add((int(place.findtext('VID') or '', 16), int(place.findtext('PID') or '', 16)))
                except ValueError:
                    continue
    return frozenset(found)


class _JoyCaps(ctypes.Structure):
    _fields_ = [('maker', wintypes.WORD), ('product', wintypes.WORD), ('name', wintypes.WCHAR * 32)] + [
        (name, wintypes.UINT) for name in (
            'x0', 'x1', 'y0', 'y1', 'z0', 'z1', 'buttons', 'period0', 'period1', 'r0', 'r1', 'u0', 'u1', 'v0', 'v1',
            'caps', 'max_axes', 'axes', 'max_buttons')
    ] + [('registry', wintypes.WCHAR * 32), ('driver', wintypes.WCHAR * 260)]


class _JoyInfo(ctypes.Structure):
    _fields_ = [(name, wintypes.DWORD) for name in (
        'size', 'flags', 'x', 'y', 'z', 'r', 'u', 'v', 'buttons', 'button', 'pov', 'reserved1', 'reserved2')]


class _PadState(ctypes.Structure):
    _fields_ = [('packet', wintypes.DWORD), ('buttons', wintypes.WORD), ('left', ctypes.c_ubyte),
                ('right', ctypes.c_ubyte)] + [(name, ctypes.c_short) for name in ('lx', 'ly', 'rx', 'ry')]


class WindowsDevices:
    """Reads the devices. A position runs from -1 to 1 with 0 in the middle."""

    def __init__(self) -> None:
        self._joy = ctypes.WinDLL('winmm')
        self._pad = None
        for name in ('xinput1_4', 'xinput9_1_0'):
            try:
                self._pad = ctypes.WinDLL(name)
                break
            except OSError:
                continue
        self._ranges: dict[int, tuple[tuple[int, int], ...]] = {}

    def sticks(self) -> dict[int, tuple[int, int]]:
        """Maker and product of every connected stick, by its Windows number."""
        found = {}
        for slot in range(min(16, self._joy.joyGetNumDevs())):
            caps = _JoyCaps()
            if self._joy.joyGetDevCapsW(slot, ctypes.byref(caps), ctypes.sizeof(caps)):
                continue
            self._ranges[slot] = tuple((getattr(caps, a + '0'), getattr(caps, a + '1')) for a in 'xyzruv')
            if self.stick(slot) is not None:
                found[slot] = (caps.maker, caps.product)
        return found

    def stick(self, slot: int) -> tuple[float, ...] | None:
        info = _JoyInfo(size=ctypes.sizeof(_JoyInfo), flags=0xFF)
        if self._joy.joyGetPosEx(slot, ctypes.byref(info)):
            return None
        ranges = self._ranges.get(slot)
        if ranges is None:
            caps = _JoyCaps()
            if self._joy.joyGetDevCapsW(slot, ctypes.byref(caps), ctypes.sizeof(caps)):
                return None
            ranges = tuple((getattr(caps, a + '0'), getattr(caps, a + '1')) for a in 'xyzruv')
            self._ranges[slot] = ranges
        return tuple(
            max(-1.0, min(1.0, 2.0 * (getattr(info, a) - low) / (high - low) - 1.0)) if high > low else 0.0
            for a, (low, high) in zip('xyzruv', ranges))

    def pads(self) -> list[int]:
        return [slot for slot in range(4) if self.pad(slot) is not None] if self._pad is not None else []

    def pad(self, slot: int) -> tuple[float, ...] | None:
        state = _PadState()
        if self._pad is None or self._pad.XInputGetState(slot, ctypes.byref(state)):
            return None
        return tuple(max(-1.0, min(1.0, value / 32768.0)) for value in (state.lx, state.ly, state.rx, state.ry))


class SteeringSticks:
    """Answers whether the pilot steers with a stick right now, and when that was last seen."""

    def __init__(
        self, axes: Iterable[Axis] = (), mappings: bytes | None = None, *, devices: Any = None,
        open_devices: Callable[[], Any] = WindowsDevices, clock_ns: Callable[[], int] = time.perf_counter_ns,
    ) -> None:
        self._axes = tuple(axes)
        self._ids = {axis.device: device_ids(axis.device, mappings) for axis in self._axes}
        self._devices, self._open, self._clock_ns = devices, open_devices, clock_ns
        self._lock = threading.Lock()
        self._searched_ns: int | None = None
        self._watched: list[tuple[str, int, int, float]] = []
        self._watched_details: list[tuple[str, int, int, float, Axis]] = []
        self._complete = False
        self._last_ns = 0

    @classmethod
    def from_bindings(cls, bindings: Any, game_folder: Path | None, **kwargs: Any) -> SteeringSticks:
        """Read the bindings that the game uses in the ship. Whatever cannot be read leaves only the keyboard."""
        axes: tuple[Axis, ...] = ()
        mappings = None
        try:
            presets = bindings.get('presets') or []
            preset = presets[1] if len(presets) == 4 else presets[0]
            path = next(entry['path'] for entry in bindings['files'] if entry['preset'] == preset)
            axes = steering_axes(Path(path).read_bytes())
        except (AttributeError, KeyError, IndexError, StopIteration, TypeError, OSError, ET.ParseError):
            pass
        if axes and game_folder is not None:
            try:
                mappings = (Path(game_folder) / 'ControlSchemes' / 'DeviceMappings.xml').read_bytes()
                ET.fromstring(mappings)
            except (OSError, ET.ParseError):
                mappings = None
        return cls(axes, mappings, **kwargs)

    def _search(self) -> None:
        if self._devices is None:
            self._devices = self._open()
        sticks, pads = self._devices.sticks(), self._devices.pads()
        self._watched, self._watched_details, found = [], [], 0
        for axis in self._axes:
            part = axis.key.rsplit('_', 1)[-1]
            if part in _PAD_AXIS and axis.device in _PAD_NAMES:
                details = [('pad', slot, _PAD_AXIS[part], max(PAD_REST, axis.rest), axis) for slot in pads]
            elif axis.key in _WINDOWS_AXIS:
                details = [('stick', slot, _WINDOWS_AXIS[axis.key], max(STICK_REST, axis.rest), axis)
                           for slot, ids in sticks.items() if ids in self._ids[axis.device]]
            else:
                details = []
            found += bool(details)
            self._watched_details += details
            self._watched += [entry[:4] for entry in details]
        self._complete = found == len(self._axes)

    def watched_axes(self) -> tuple[tuple[str, int, int, float], ...]:
        """Return a snapshot of currently watched ``(kind, slot, axis_index, rest)`` entries."""
        with self._lock:
            return tuple(self._watched)

    def describe_watched_axes(self, *, lang: str | None = None) -> tuple[str, ...]:
        """Return localized single-slot analog axis labels for all currently watched axes."""
        with self._lock:
            details = list(self._watched_details)
            raw_watched = list(self._watched)
        entries = details if details or not raw_watched else raw_watched
        return describe_watched_axes(entries, lang=lang)

    def state(self) -> tuple[bool, int]:
        if not self._axes:
            return False, 0
        with self._lock:
            now = self._clock_ns()
            try:
                if self._searched_ns is None or (
                        not self._complete and now - self._searched_ns > SEARCH_AGAIN_S * 1_000_000_000):
                    self._searched_ns = now
                    self._search()
                read = {place: getattr(self._devices, place[0])(place[1]) for place in {w[:2] for w in self._watched}}
            except (OSError, AttributeError, ValueError, KeyError):
                self._watched, self._watched_details, self._complete = [], [], False
                return False, self._last_ns
            if any(position is None for position in read.values()):
                self._complete = False  # unplugged, so look for it again
            steering = any(
                read[kind, slot] is not None and abs(read[kind, slot][axis]) > rest
                for kind, slot, axis, rest in self._watched)
            if steering:
                self._last_ns = now
            return steering, self._last_ns


def _axis_base_label(key: str, *, lang: str | None = None) -> str:
    if key == 'Joy_XAxis':
        return pick('X축', 'X axis', lang=lang)
    if key == 'Joy_YAxis':
        return pick('Y축', 'Y axis', lang=lang)
    if key == 'Joy_ZAxis':
        return pick('Z축', 'Z axis', lang=lang)
    if key == 'Joy_RZAxis':
        return pick('RZ 회전축', 'RZ rotation axis', lang=lang)
    if key == 'Joy_RXAxis':
        return pick('RX 회전축', 'RX rotation axis', lang=lang)
    if key == 'Joy_RYAxis':
        return pick('RY 회전축', 'RY rotation axis', lang=lang)
    if key == 'Joy_UAxis':
        return pick('U축', 'U axis', lang=lang)
    if key == 'Joy_VAxis':
        return pick('V축', 'V axis', lang=lang)
    part = key.rsplit('_', 1)[-1]
    if part == 'LStickX':
        return pick('왼쪽 스틱 X축', 'Left stick X axis', lang=lang)
    if part == 'LStickY':
        return pick('왼쪽 스틱 Y축', 'Left stick Y axis', lang=lang)
    if part == 'RStickX':
        return pick('오른쪽 스틱 X축', 'Right stick X axis', lang=lang)
    if part == 'RStickY':
        return pick('오른쪽 스틱 Y축', 'Right stick Y axis', lang=lang)
    if key.startswith('Joy_'):
        suffix = key[4:]
        name = suffix[:-4] if suffix.endswith('Axis') and len(suffix) > 4 else suffix
        return t('{name} 축', '{name} axis', name=name, lang=lang) if name else ''
    if key.startswith('Pad_'):
        suffix = key[4:]
        return t('패드 {name}', 'Pad {name}', name=suffix, lang=lang) if suffix else ''
    return key


def format_axis_label(
    axis: Axis | str | int,
    *,
    kind: str | None = None,
    slot: int | None = None,
    lang: str | None = None,
) -> str:
    """Format a KO/EN bilingual label for a single analog joystick or gamepad axis."""
    if slot is not None and (isinstance(slot, bool) or not isinstance(slot, int) or slot < 0):
        raise ValueError(f'Invalid device slot: {slot!r}')

    effective_kind = kind
    if isinstance(axis, Axis):
        key = axis.key.strip()
        if effective_kind is None:
            part = key.rsplit('_', 1)[-1]
            effective_kind = 'pad' if (axis.device in _PAD_NAMES or part in _PAD_AXIS or key.startswith('Pad_')) else 'stick'
        base = _axis_base_label(key, lang=lang)
    elif isinstance(axis, int) and not isinstance(axis, bool):
        effective_kind = effective_kind or 'stick'
        if effective_kind == 'pad':
            if 0 <= axis < len(_PAD_INDEX_KEYS):
                base = _axis_base_label(_PAD_INDEX_KEYS[axis], lang=lang)
            else:
                base = t('패드 축 {index}', 'Pad axis {index}', index=axis, lang=lang)
        elif 0 <= axis < len(_STICK_INDEX_KEYS):
            base = _axis_base_label(_STICK_INDEX_KEYS[axis], lang=lang)
        else:
            base = t('축 {index}', 'Axis {index}', index=axis, lang=lang)
    elif isinstance(axis, str):
        key = axis.strip()
        if not key:
            return ''
        if effective_kind is None:
            part = key.rsplit('_', 1)[-1]
            effective_kind = 'pad' if (part in _PAD_AXIS or key.startswith('Pad_')) else 'stick'
        base = _axis_base_label(key, lang=lang)
    else:
        raise TypeError(f'Unsupported axis descriptor: {axis!r}')

    if not base:
        return ''
    if slot is None:
        return base
    if effective_kind == 'pad':
        return t('패드 슬롯 {slot} {label}', 'Pad slot {slot} {label}', slot=slot, label=base, lang=lang)
    return t('스틱 슬롯 {slot} {label}', 'Stick slot {slot} {label}', slot=slot, label=base, lang=lang)


def describe_watched_axes(
    source: SteeringSticks | Iterable[Axis | tuple[Any, ...] | str],
    *,
    lang: str | None = None,
) -> tuple[str, ...]:
    """Describe watched single-slot analog axes in KO/EN without duplicates."""
    if isinstance(source, SteeringSticks):
        return source.describe_watched_axes(lang=lang)
    labels: list[str] = []
    seen: set[str] = set()
    for item in source:
        if isinstance(item, tuple):
            if len(item) >= 5 and isinstance(item[4], Axis):
                label = format_axis_label(item[4], kind=str(item[0]), slot=item[1], lang=lang)
            elif len(item) >= 3:
                label = format_axis_label(item[2], kind=str(item[0]), slot=item[1], lang=lang)
            else:
                continue
        else:
            label = format_axis_label(item, lang=lang)
        if label and label not in seen:
            seen.add(label)
            labels.append(label)
    return tuple(labels)
