"""Offline tests for OrbitalHudApp.spectrometer Scaleform reader (PR-4B)."""
from __future__ import annotations

import math
import struct
import unittest
from unittest.mock import Mock, patch

from elite_access.native_client import NativeReadError
from native.hubs.scaleform._i18n import _is_korean
from native.hubs.scaleform.constants import (
    BUILD_ID,
    VECTOR_OBJECT_VTABLE,
    VECTOR_STORAGE_VTABLE,
    VT,
)
from native.hubs.scaleform.discovery_packet import DiscoveryPacket
from native.hubs.scaleform.hud.compass_math import _DISPLAY_GEOM_PTR_OFFSET
from native.hubs.scaleform.hud.orbital import (
    _MAX_SPECTROMETER_SIGNALS,
    _MAX_SPECTROMETER_VECTOR_LEN,
    _read_display_x_px,
    _read_spectrometer_signals,
    format_orbital_hud,
    read_orbital_hud,
)
from native.hubs.scaleform.models import (
    OrbitalHudSnapshot,
    SpectrometerSignalSnapshot,
    UISessionCache,
)
from native.hubs.scaleform.watch_reads import ModuleWatchReads
from native.collector.packet_session import Limits


class _SpectrometerBinaryMem:
    """Self-contained read-only Scaleform memory fixture for Spectrometer + Vector.<model::Signal>."""

    module_base = 0x140000000

    def __init__(self) -> None:
        self.data = bytearray(0x200000)
        self.cursor = 0x10000
        self.game = {'pid': 9191, 'creation': 133000000000000000, 'path': r'C:\Games\EliteDangerous64.exe'}
        self.build_id = BUILD_ID
        self.packet_id = 1
        self.supports_read_batch = True
        self.supports_fast_packet = True
        self.max_read_batch_items = 64
        self.max_read_batch_bytes = 32768
        self.max_read_batch_line_chars = 3960
        self.command_id = 0
        self.closed = False
        self.connection_failed = False
        self.requests: list[tuple] = []

    def begin(self, *_a, **_k) -> None:
        self.packet_id = 1

    def end_retry(self) -> dict:
        self.packet_id = None
        return {'validated': True, 'identity_and_file_verified_at_end': True, 'elapsed_ms': 1.5}

    def discard(self) -> None:
        self.packet_id = None

    def alloc(self, size: int) -> int:
        addr = self.cursor
        self.cursor += (size + 15) & ~15
        assert self.cursor < len(self.data)
        return addr

    def pack(self, addr: int, fmt: str, *values) -> None:
        struct.pack_into(fmt, self.data, addr, *values)

    def string(self, text: str) -> int:
        encoded = text.encode('utf-8')
        node = self.alloc(40)
        buf = self.alloc(max(len(encoded), 1))
        self.pack(node, '<Q', buf)
        self.pack(node + 32, '<I', len(encoded))
        self.data[buf:buf + len(encoded)] = encoded
        return node

    def make_traits(self, qualified: str, fields: list[tuple[str, int, int]]) -> int:
        traits = self.alloc(0x100)
        ns = self.alloc(0x40)
        uri, name = qualified.rsplit('::', 1) if '::' in qualified else ('', qualified)
        self.pack(traits, '<Q', self.module_base + 0x04eaa590)
        self.pack(traits + 0xd8, '<2Q', ns, self.string(name))
        self.pack(ns + 0x38, '<Q', self.string(uri))
        rows = self.alloc(max(64 * len(fields), 1))
        self.pack(traits + 0x28, '<4Q', 0, 0, rows, len(fields))
        for idx, (fname, kind, offset) in enumerate(fields):
            self.pack(rows + idx * 64, '<QqIi', self.string(fname), -1, kind << 6, offset)
        return traits

    def make_display_as3(self, traits: int, *, visible: bool = True) -> tuple[int, int, int]:
        disp = self.alloc(0x200)
        as3 = self.alloc(0x300)
        self.pack(disp, '<Q', self.module_base + VT['container'])
        self.pack(disp + 0x6a, '<H', 0x4000 if visible else 0)
        self.pack(disp + 0x6d, '<B', 0x50)
        iface = disp + 0x50 * 4
        self.pack(iface, '<4Q', self.module_base + VT['movieclip_bridge'], as3, 0, disp)
        self.pack(as3, '<Q', self.module_base + 0x04ec3fe0)
        self.pack(as3 + 0x28, '<Q', traits)
        self.pack(as3 + 0x88, '<Q', disp)
        return disp, as3, iface + 8

    def make_object_as3(self, traits: int) -> int:
        as3 = self.alloc(0x200)
        self.pack(as3, '<Q', self.module_base + 0x04ea6df0)
        self.pack(as3 + 0x28, '<Q', traits)
        return as3

    def make_vector(self, ptrs: list[int], *, flags_override: dict[int, int] | None = None,
                    reported_length: int | None = None,
                    vt_rva: int = VECTOR_OBJECT_VTABLE,
                    storage_vt_rva: int = VECTOR_STORAGE_VTABLE) -> int:
        vec = self.alloc(0x78)
        self.pack(vec, '<Q', self.module_base + vt_rva)
        self.pack(vec + 0x40, '<Q', self.module_base + storage_vt_rva)
        values = self.alloc(max(32 * len(ptrs), 32))
        length = len(ptrs) if reported_length is None else reported_length
        self.pack(vec + 0x58, '<2Q', values, length)
        for idx, ptr in enumerate(ptrs):
            fl = 0x0C if flags_override is None else flags_override.get(idx, 0x0C)
            self.pack(values + idx * 32, '<I', fl)
            self.pack(values + idx * 32 + 16, '<Q', ptr)
        return vec

    def read(self, addr: int, size: int, slot: int, owner: int, span: int) -> bytes:
        self.requests.append((addr, size))
        if slot:
            if struct.unpack_from('<Q', self.data, slot)[0] != owner:
                raise RuntimeError(f'owner_anchor_mismatch:{hex(addr)}:{hex(slot)}:{hex(owner)}')
        if addr < 0 or addr + size > len(self.data):
            raise RuntimeError(f'out_of_bounds:{hex(addr)}:{size}')
        return bytes(self.data[addr:addr + size])

    def read_batch(self, reqs) -> tuple[bytes, ...]:
        return tuple(self.read(*r) for r in reqs)


def _build_orbital_spectrometer_graph(
    mem: _SpectrometerBinaryMem,
    *,
    shown: bool = True,
    sweep_x_px: float | None = 142.5,
    signals: list[tuple[int, float, int, bool]] | None = None,
    spec_visible: bool = True,
    sweep_visible: bool = True,
) -> tuple[DiscoveryPacket, dict, int]:
    root_traits = mem.make_traits('OrbitalHudApp', [('isOpen', 5, 0x100), ('spectrometer', 3, 0x110)])
    spec_traits = mem.make_traits(
        'components::Spectrometer',
        [('_shown', 5, 0x100), ('sweepLine', 3, 0x110), ('signalsInThisSlice', 3, 0x120)],
    )
    sweep_traits = mem.make_traits('flash.display::MovieClip', [])
    sig_traits = mem.make_traits(
        'model::Signal',
        [('bitData', 6, 0x100), ('strength', 8, 0x108), ('descriptor', 6, 0x110), ('isNoise', 5, 0x114)],
    )

    root_disp, root_as3, _ = mem.make_display_as3(root_traits, visible=True)
    root_slot = mem.alloc(8)
    mem.pack(root_slot, '<Q', root_disp)
    mem.pack(root_as3 + 0x100, '<B', 1)

    spec_disp, spec_as3, _ = mem.make_display_as3(spec_traits, visible=spec_visible)
    mem.pack(root_as3 + 0x110, '<Q', spec_as3)
    mem.pack(spec_as3 + 0x100, '<B', 1 if shown else 0)

    sweep_disp, sweep_as3, _ = mem.make_display_as3(sweep_traits, visible=sweep_visible)
    mem.pack(spec_as3 + 0x110, '<Q', sweep_as3)
    if sweep_x_px is not None:
        geom = mem.alloc(0x30)
        mem.pack(sweep_disp + _DISPLAY_GEOM_PTR_OFFSET, '<Q', geom)
        mem.pack(geom, '<2i', int(round(sweep_x_px * 20.0)), 0)

    sig_ptrs: list[int] = []
    for bd, strength, desc, is_noise in (signals or []):
        sig_as3 = mem.make_object_as3(sig_traits)
        mem.pack(sig_as3 + 0x100, '<i', bd)
        mem.pack(sig_as3 + 0x108, '<d', strength)
        mem.pack(sig_as3 + 0x110, '<i', desc)
        mem.pack(sig_as3 + 0x114, '<B', 1 if is_noise else 0)
        sig_ptrs.append(sig_as3)

    vec_ptr = mem.make_vector(sig_ptrs)
    mem.pack(spec_as3 + 0x120, '<Q', vec_ptr)

    io = ModuleWatchReads(mem, Limits(max_requests=2500, max_seconds=5.0), emit=None)
    graph = DiscoveryPacket(io, mem.module_base)
    root_obj = graph.from_display(root_disp, root_slot)
    spec_obj = graph.reference(root_obj, 'spectrometer')
    return graph, spec_obj, sig_traits


class OrbitalSpectrometerTests(unittest.TestCase):
    def test_snapshot_models_defaults_and_to_record(self) -> None:
        sig = SpectrometerSignalSnapshot(bit_data=0b10110, strength=0.875, descriptor=3, is_noise=False)
        self.assertEqual(
            sig.to_record(),
            {'bit_data': 0b10110, 'strength': 0.875, 'descriptor': 3, 'is_noise': False},
        )

        default_orb = OrbitalHudSnapshot(active=False)
        self.assertFalse(default_orb.spectrometer_shown)
        self.assertIsNone(default_orb.spectrometer_sweep_x)
        self.assertEqual(default_orb.spectrometer_signals, ())
        rec = default_orb.to_record()
        self.assertFalse(rec['spectrometer_shown'])
        self.assertIsNone(rec['spectrometer_sweep_x'])
        self.assertEqual(rec['spectrometer_signals'], [])

        active_orb = OrbitalHudSnapshot(
            active=True,
            spectrometer_shown=True,
            spectrometer_sweep_x=88.25,
            spectrometer_signals=(sig,),
        )
        active_rec = active_orb.to_record()
        self.assertTrue(active_rec['spectrometer_shown'])
        self.assertEqual(active_rec['spectrometer_sweep_x'], 88.25)
        self.assertEqual(
            active_rec['spectrometer_signals'],
            [{'bit_data': 22, 'strength': 0.875, 'descriptor': 3, 'is_noise': False}],
        )

    def test_binary_spectrometer_sweep_line_and_signals_read_and_cache(self) -> None:
        mem = _SpectrometerBinaryMem()
        graph, spec_obj, _ = _build_orbital_spectrometer_graph(
            mem,
            shown=True,
            sweep_x_px=142.5,
            signals=[
                (0x15, 0.9125, 4, False),
                (0x02, 0.125, 1, True),
                (-3, 0.5, 7, False),
            ],
        )
        cache = UISessionCache(mem.module_base)

        sweep_ref = graph.reference(spec_obj, 'sweepLine')
        sweep_x = _read_display_x_px(graph.io, sweep_ref['display'], sweep_ref['as3'])
        self.assertEqual(sweep_x, 142.5)

        sigs_cold = _read_spectrometer_signals(graph, spec_obj, cache)
        self.assertEqual(
            sigs_cold,
            (
                SpectrometerSignalSnapshot(bit_data=0x15, strength=0.9125, descriptor=4, is_noise=False),
                SpectrometerSignalSnapshot(bit_data=0x02, strength=0.125, descriptor=1, is_noise=True),
                SpectrometerSignalSnapshot(bit_data=-3, strength=0.5, descriptor=7, is_noise=False),
            ),
        )

        # Warm packet reuses cached slot offsets and class name with bounded IPCs.
        mem.requests.clear()
        io_warm = ModuleWatchReads(mem, Limits(max_requests=2500, max_seconds=5.0), emit=None)
        graph_warm = DiscoveryPacket(io_warm, mem.module_base)
        spec_warm = {
            'as3': spec_obj['as3'],
            'owner_slot': spec_obj['owner_slot'],
            'traits': spec_obj['traits'],
        }
        sigs_warm = _read_spectrometer_signals(graph_warm, spec_warm, cache)
        self.assertEqual(sigs_warm, sigs_cold)
        self.assertLessEqual(io_warm.count, 10)

    def test_binary_empty_vector_and_bounded_cap(self) -> None:
        mem_empty = _SpectrometerBinaryMem()
        graph_empty, spec_empty, _ = _build_orbital_spectrometer_graph(mem_empty, signals=[])
        self.assertEqual(_read_spectrometer_signals(graph_empty, spec_empty, None), ())

        mem_cap = _SpectrometerBinaryMem()
        many_signals = [(i, 0.25 + i * 0.01, i % 5, bool(i % 2)) for i in range(_MAX_SPECTROMETER_SIGNALS + 8)]
        graph_cap, spec_cap, _ = _build_orbital_spectrometer_graph(mem_cap, signals=many_signals)
        capped = _read_spectrometer_signals(graph_cap, spec_cap, UISessionCache(mem_cap.module_base))
        self.assertEqual(len(capped), _MAX_SPECTROMETER_SIGNALS)
        self.assertEqual(capped[0].bit_data, 0)
        self.assertEqual(capped[-1].bit_data, _MAX_SPECTROMETER_SIGNALS - 1)

    def test_binary_fail_closed_guards(self) -> None:
        # 1. Wrong Vector vtable -> empty
        mem = _SpectrometerBinaryMem()
        graph, spec_obj, sig_traits = _build_orbital_spectrometer_graph(mem, signals=[(1, 0.5, 2, False)])
        bad_vec = mem.make_vector([], vt_rva=0x04dead00)
        mem.pack(spec_obj['as3'] + 0x120, '<Q', bad_vec)
        self.assertEqual(_read_spectrometer_signals(graph, spec_obj, None), ())

        # 2. Excessive vector length (> _MAX_SPECTROMETER_VECTOR_LEN) -> empty
        mem2 = _SpectrometerBinaryMem()
        graph2, spec2, _ = _build_orbital_spectrometer_graph(mem2, signals=[(1, 0.5, 2, False)])
        huge_vec = mem2.make_vector([], reported_length=_MAX_SPECTROMETER_VECTOR_LEN + 1)
        mem2.pack(spec2['as3'] + 0x120, '<Q', huge_vec)
        self.assertEqual(_read_spectrometer_signals(graph2, spec2, None), ())

        # 3. Weak element, wrong class element, NaN strength, non-canonical bool -> skipped; valid kept
        mem3 = _SpectrometerBinaryMem()
        graph3, spec3, sig_traits3 = _build_orbital_spectrometer_graph(mem3, signals=[])
        other_traits = mem3.make_traits(
            'model::OtherItem',
            [('bitData', 6, 0x100), ('strength', 8, 0x108), ('descriptor', 6, 0x110), ('isNoise', 5, 0x114)],
        )
        p_weak = mem3.make_object_as3(sig_traits3)
        p_wrong_cls = mem3.make_object_as3(other_traits)
        p_nan = mem3.make_object_as3(sig_traits3)
        mem3.pack(p_nan + 0x108, '<d', math.nan)
        p_bad_bool = mem3.make_object_as3(sig_traits3)
        mem3.pack(p_bad_bool + 0x108, '<d', 0.4)
        mem3.pack(p_bad_bool + 0x114, '<B', 2)
        p_good = mem3.make_object_as3(sig_traits3)
        mem3.pack(p_good + 0x100, '<i', 99)
        mem3.pack(p_good + 0x108, '<d', 0.75)
        mem3.pack(p_good + 0x110, '<i', 6)
        mem3.pack(p_good + 0x114, '<B', 1)

        mixed_vec = mem3.make_vector(
            [p_weak, p_wrong_cls, p_nan, p_bad_bool, p_good],
            flags_override={0: 0x20C},
        )
        mem3.pack(spec3['as3'] + 0x120, '<Q', mixed_vec)
        res = _read_spectrometer_signals(graph3, spec3, UISessionCache(mem3.module_base))
        self.assertEqual(
            res,
            (SpectrometerSignalSnapshot(bit_data=99, strength=0.75, descriptor=6, is_noise=True),),
        )

    def test_read_orbital_hud_spectrometer_and_fast_attitude_gating(self) -> None:
        class _FakeSession:
            game = {'pid': 1234, 'creation': 133000000000000000, 'path': r'C:\Games\EliteDangerous64.exe'}
            build_id = BUILD_ID
            module_base = 0x1000

            def begin(self, *_a, **_k) -> None:
                pass

        def _run_orb(*, fast_attitude=False, spec_shown=True, spec_vis=True, sweep_vis=True):
            refs = {
                (1, 'spectrometer'): {
                    'as3': 20,
                    'own_visible': spec_vis,
                    'values': {
                        'signalsInThisSlice': [
                            {'bitData': 12, 'strength': 0.65, 'descriptor': 2, 'isNoise': False},
                            {'bitData': 3, 'strength': 0.15, 'descriptor': 0, 'isNoise': True},
                        ],
                    },
                },
                (20, 'sweepLine'): {
                    'as3': 21,
                    'own_visible': sweep_vis,
                    'values': {'x': 210.75},
                },
            }
            fields = {
                (1, 'isOpen'): True,
                (20, '_shown'): spec_shown,
                (21, 'x'): 210.75,
            }
            fake_graph = Mock(spec=['nodes', 'menu', 'from_display', 'value'])
            fake_graph.nodes = {0x300: {'own_visible': True}}
            fake_graph.menu = Mock()
            fake_graph.from_display.return_value = {'as3': 1}
            fake_graph.value.side_effect = lambda obj, fld, _k: fields.get((obj['as3'], fld))

            with patch('native.hubs.scaleform.hud.orbital.read_ui_scheduler_components', return_value={'components': [0]}), \
                 patch('native.hubs.scaleform.hud.orbital._read_registered_resources_fast',
                       return_value={'settled': True, 'manager': '0x10', 'resources': [{'resource': '0x100', 'node': '0x200'}]}), \
                 patch('native.hubs.scaleform.hud.orbital._read_resource_chain_fast',
                       return_value={'root': '0x300', 'root_owner_slot': '0x301'}), \
                 patch('native.hubs.scaleform.hud.orbital.DiscoveryPacket', return_value=fake_graph), \
                 patch('native.hubs.scaleform.hud.orbital._cached_class_name', return_value='OrbitalHudApp'), \
                 patch('native.hubs.scaleform.hud.orbital._read_reference_fast',
                       side_effect=lambda _g, obj, fld, _c: refs.get((obj['as3'], fld))), \
                 patch('native.hubs.scaleform.hud.orbital._read_field_fast',
                       side_effect=lambda _g, obj, fld, _k, _c: fields.get((obj['as3'], fld))), \
                 patch('native.hubs.scaleform.hud.orbital._finish_packet',
                       return_value={'validated': True, 'identity_and_file_verified_at_end': True}):
                return read_orbital_hud(_FakeSession(), game=_FakeSession.game, fast_attitude=fast_attitude)

        snap = _run_orb(spec_shown=True, spec_vis=True, sweep_vis=True)
        self.assertIsNotNone(snap)
        # Spectrometer alone must NOT mark planetary flight gauges active.
        self.assertFalse(snap.active)
        self.assertTrue(snap.spectrometer_shown)
        self.assertEqual(snap.spectrometer_sweep_x, 210.75)
        self.assertEqual(
            snap.spectrometer_signals,
            (
                SpectrometerSignalSnapshot(bit_data=12, strength=0.65, descriptor=2, is_noise=False),
                SpectrometerSignalSnapshot(bit_data=3, strength=0.15, descriptor=0, is_noise=True),
            ),
        )
        formatted = format_orbital_hud(snap)
        if _is_korean():
            self.assertIn('활성화되어 있지 않습니다', formatted)
        else:
            self.assertIn('not active', formatted)

        # Hidden sweepLine leaves sweep_x None while keeping signals
        snap_no_sweep = _run_orb(spec_shown=True, spec_vis=True, sweep_vis=False)
        self.assertFalse(snap_no_sweep.active)
        self.assertTrue(snap_no_sweep.spectrometer_shown)
        self.assertIsNone(snap_no_sweep.spectrometer_sweep_x)
        self.assertEqual(len(snap_no_sweep.spectrometer_signals), 2)

        # _shown=False -> spectrometer_shown=False and empty signals
        snap_unshown = _run_orb(spec_shown=False)
        self.assertFalse(snap_unshown.active)
        self.assertFalse(snap_unshown.spectrometer_shown)
        self.assertIsNone(snap_unshown.spectrometer_sweep_x)
        self.assertEqual(snap_unshown.spectrometer_signals, ())

        # own_visible=False -> spectrometer_shown=False
        snap_hidden = _run_orb(spec_shown=True, spec_vis=False)
        self.assertFalse(snap_hidden.active)
        self.assertFalse(snap_hidden.spectrometer_shown)
        self.assertEqual(snap_hidden.spectrometer_signals, ())

        # fast_attitude=True -> skips spectrometer completely
        snap_fast = _run_orb(fast_attitude=True, spec_shown=True)
        self.assertFalse(snap_fast.active)
        self.assertFalse(snap_fast.spectrometer_shown)
        self.assertIsNone(snap_fast.spectrometer_sweep_x)
        self.assertEqual(snap_fast.spectrometer_signals, ())

    def test_read_display_x_px_pointer_bounds_and_twips_validation(self) -> None:
        disp_addr = 0x20000
        as3_addr = 0x30000

        # 1. Kernel / low / unaligned geom_ptr must fail closed BEFORE reading geom_ptr target.
        for bad_ptr in (0xFFFF800000000000, 0x1000, 0x20004, 0):
            with self.subTest(bad_ptr=hex(bad_ptr)):
                calls: list[int] = []

                def _read_bad_ptr(addr, size, *_a, _ptr=bad_ptr, _calls=calls):
                    calls.append(addr)
                    if addr == disp_addr + _DISPLAY_GEOM_PTR_OFFSET:
                        return struct.pack('<Q', _ptr)
                    raise AssertionError(f'should not dereference invalid geom_ptr {hex(addr)}')

                io = Mock()
                io.read.side_effect = _read_bad_ptr
                self.assertIsNone(_read_display_x_px(io, disp_addr, as3_addr))
                self.assertEqual(calls, [disp_addr + _DISPLAY_GEOM_PTR_OFFSET])

        # 2. Garbage int32 twips (INT32_MIN, INT32_MAX) -> fail closed to None.
        valid_geom_ptr = 0x40000
        for bad_twips in (-0x80000000, 0x7FFFFFFF):
            with self.subTest(bad_twips=bad_twips):
                def _read_bad_twips(addr, size, *_a, _tw=bad_twips):
                    if addr == disp_addr + _DISPLAY_GEOM_PTR_OFFSET:
                        return struct.pack('<Q', valid_geom_ptr)
                    if addr == valid_geom_ptr:
                        return struct.pack('<i', _tw)
                    raise AssertionError(f'unexpected read {hex(addr)}')

                io = Mock()
                io.read.side_effect = _read_bad_twips
                self.assertIsNone(_read_display_x_px(io, disp_addr, as3_addr))

        # 3. NativeReadError or short read -> fail closed to None.
        io_err = Mock()
        io_err.read.side_effect = NativeReadError('rpm failed')
        self.assertIsNone(_read_display_x_px(io_err, disp_addr, as3_addr))

        io_short = Mock()
        io_short.read.side_effect = [struct.pack('<Q', valid_geom_ptr), b'\x01\x02']
        self.assertIsNone(_read_display_x_px(io_short, disp_addr, as3_addr))


if __name__ == '__main__':
    unittest.main()
