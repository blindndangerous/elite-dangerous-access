"""Offline unit tests for native.collector.packet_session primitives."""
from __future__ import annotations

import struct
import unittest
from unittest.mock import Mock

from elite_access.native_client import NativeReadError
from native.collector.packet_session import (
    BatchWatchSession,
    Limits,
    PacketAnchorChanged,
    PacketReads,
    WatchReads,
    _is_noop_emit,
    _noop_emit,
    identity_key,
    number,
)


class _FakeSession:
    def __init__(self, *, supports_read_batch: bool = False):
        self.command_id = 0
        self.supports_read_batch = supports_read_batch
        self.max_read_batch_items = 64
        self.max_read_batch_bytes = 32768
        self.max_read_batch_line_chars = 3960
        self.calls: list[tuple] = []
        self.data: dict[tuple[int, int, int, int, int], bytes] = {}

    def read(self, *key):
        self.command_id += 1
        self.calls.append(('read', key))
        return self.data[key]

    def read_batch(self, keys):
        self.command_id += 1
        self.calls.append(('read_batch', tuple(keys)))
        return tuple(self.data[k] for k in keys)


class PacketSessionPrimitiveTests(unittest.TestCase):
    def test_number_and_identity_key_validation(self):
        self.assertEqual(number('0x20'), 32)
        self.assertEqual(number(17), 17)
        for bad in (True, False, None, 1.5, []):
            with self.assertRaises(ValueError):
                number(bad)
        ident = {'pid': 42, 'creation': 99, 'path': r'C:\Game\EliteDangerous64.exe'}
        pid, creation, path_norm = identity_key(ident)
        self.assertEqual((pid, creation), (42, 99))
        self.assertTrue(path_norm.endswith('elitedangerous64.exe'))
        with self.assertRaises(ValueError):
            identity_key({'pid': 0, 'creation': 99, 'path': r'C:\Game\Elite.exe'})

    def test_limits_validation_and_noop_emit(self):
        Limits().validate()
        with self.assertRaises(ValueError):
            Limits(max_requests=1).validate()
        self.assertTrue(_is_noop_emit(None))
        self.assertTrue(_is_noop_emit(_noop_emit))
        self.assertTrue(_is_noop_emit(lambda _r: None))
        events = []
        self.assertFalse(_is_noop_emit(events.append))

    def test_watch_reads_dedupes_discovery_and_rechecks_all_keys(self):
        sess = _FakeSession(supports_read_batch=False)
        k1 = (0x1000, 4, 0x900, 0x1000, 64)
        k2 = (0x1004, 4, 0x900, 0x1000, 64)
        sess.data = {k1: b'abcd', k2: b'efgh'}
        io = WatchReads(sess, Limits(max_requests=64, max_seconds=5))
        self.assertEqual(io.read(*k1), b'abcd')
        self.assertEqual(io.read(*k1), b'abcd')  # cached in discovery
        self.assertEqual(io.read(*k2), b'efgh')
        self.assertEqual(len(sess.calls), 2)
        io.recheck()
        self.assertEqual(len(sess.calls), 4)
        # Mutating during recheck fails closed.
        sess.data[k1] = b'XXXX'
        with self.assertRaisesRegex(ValueError, 'packet_value_changed'):
            io.recheck()

    def test_packet_reads_read_many_batches_and_enforces_budget(self):
        sess = _FakeSession(supports_read_batch=True)
        keys = [(0x2000 + i * 8, 8, 0x1900, 0x2000, 128) for i in range(4)]
        for i, k in enumerate(keys):
            sess.data[k] = struct.pack('<Q', i + 1)
        io = PacketReads(sess, Limits(max_requests=64, max_seconds=5))
        out = io.read_many(keys)
        self.assertEqual([struct.unpack('<Q', v)[0] for v in out], [1, 2, 3, 4])
        self.assertEqual([c[0] for c in sess.calls], ['read_batch'])

        tiny = PacketReads(sess, Limits(max_requests=0, max_seconds=5))
        with self.assertRaisesRegex(ValueError, 'request_budget_exceeded'):
            tiny.read(*keys[0])

    def test_packet_anchor_changed_is_native_read_error(self):
        err = PacketAnchorChanged(7, 'owner_anchor_mismatch')
        self.assertIsInstance(err, NativeReadError)
        self.assertEqual(err.packet_id, 7)
        self.assertEqual(err.reason, 'owner_anchor_mismatch')

    def test_batch_watch_session_capabilities_and_line_bounds(self):
        sess = object.__new__(BatchWatchSession)
        sess.packet_id = 3
        sess.module_greeting = {
            'read_batch_protocol': 1,
            'packet_discard': True,
            'packet_fast_mode': True,
            'vtable_scan_protocol': 1,
            'vtable_scan_resume': True,
            'max_read_size': 65536,
            'max_owner_span': 4194304,
            'max_batch_bytes': 131072,
        }
        self.assertTrue(sess.supports_read_batch)
        self.assertTrue(sess.supports_packet_discard)
        self.assertTrue(sess.supports_fast_packet)
        self.assertTrue(sess.supports_vtable_scan_resume)
        self.assertEqual(sess.effective_max_read_size, 65536)
        self.assertEqual(sess.effective_max_owner_span, 4194304)
        self.assertEqual(sess.effective_max_batch_bytes, 131072)
        self.assertEqual(sess._read_line(0x1000, 8, 0x900, 0x1000, 64), 'read 4096 8 2304 4096 64')
        with self.assertRaisesRegex(ValueError, 'watch_read_invalid'):
            sess._read_line(0x1000, 0, 0x900, 0x1000, 64)


if __name__ == '__main__':
    unittest.main()
