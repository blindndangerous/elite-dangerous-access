"""Tests for bounded read_batch / module_batch collector commands and fast pin stat gate."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import struct
import subprocess
import tempfile
import threading
import time
import unittest

from elite_access.native_client import NativeReadError
from native.hubs.scaleform.watch_reads import ModuleWatchReads
from native.collector.module_watch import ModuleWatchSession
from native.collector.packet_session import Limits


ROOT = Path(__file__).resolve().parents[2]
COLLECTOR = ROOT / 'native' / 'build' / 'elite-native-collector.exe'


@unittest.skipUnless(COLLECTOR.is_file(), 'collector binary not built')
class CollectorBatchProtocolTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.build_id = hashlib.sha256(COLLECTOR.read_bytes()).hexdigest()
        self.fixture = subprocess.Popen(
            [str(COLLECTOR), '--fixture'],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding='utf-8',
        )
        self.ready = json.loads(self.fixture.stdout.readline())['payload']
        self.game = {
            'pid': self.ready['pid'],
            'creation': int(self.ready['creation_filetime']),
            'path': str(COLLECTOR),
        }

    def tearDown(self):
        try:
            if self.fixture.poll() is None:
                self.fixture.stdin.write('exit\n')
                self.fixture.stdin.flush()
                self.fixture.wait(timeout=5)
        finally:
            self._tmp.cleanup()

    def test_read_batch_and_module_batch_validate_within_packet(self):
        addr = int(self.ready['address'], 0)
        owner_slot = int(self.ready['owner_address'], 0)
        vtable_rva = int(self.ready['vtable_rva'], 0)
        out = self.tmp / 'batch-ok.jsonl'
        with ModuleWatchSession(COLLECTOR, self.game, self.build_id, output=out) as sess:
            self.assertTrue(sess.supports_read_batch)
            sess.begin(20, 5000)
            io = ModuleWatchReads(sess, Limits(max_requests=20, max_seconds=5))
            io.phase = 'home_roster'
            keys = tuple((addr + i, 4, owner_slot, addr, 64) for i in range(0, 24, 4))
            vals = io.read_heap_values(keys, guard=lambda: None)
            self.assertEqual(b''.join(vals), b'EliteAccessOwnProcessFix')
            # All 6 heap reads executed in a single read_batch command.
            self.assertEqual(io.count, 1)

            mod_keys = ((0, 2), (vtable_rva, 16))
            mod_seen = []
            io.batch_module_recheck(mod_keys, lambda k: mod_seen.append(io.module_read(*k)),
                                    lambda: 10, lambda: None)
            self.assertEqual(mod_seen[0], b'MZ')
            self.assertEqual(struct.unpack('<2Q', mod_seen[1]), (0x1122334455667788, 0x8877665544332211))
            self.assertEqual(io.count, 2)

            end = sess.end()
            self.assertTrue(end['validated'])
            self.assertEqual(end['commands'], 2)

    def test_read_batch_rejects_invalidated_owner_anchor(self):
        addr = int(self.ready['address'], 0)
        owner_slot = int(self.ready['owner_address'], 0)
        out = self.tmp / 'batch-bad-owner.jsonl'
        self.fixture.stdin.write('invalidate\n')
        self.fixture.stdin.flush()
        self.fixture.stdout.readline()
        with ModuleWatchSession(COLLECTOR, self.game, self.build_id, output=out) as sess:
            sess.begin(10, 5000)
            with self.assertRaisesRegex(NativeReadError, 'owner_anchor_mismatch'):
                sess.read_batch(((addr, 4, owner_slot, addr, 64), (addr + 4, 4, owner_slot, addr, 64)))

    def test_read_batch_rejects_end_anchor_change(self):
        addr = int(self.ready['address'], 0)
        owner_slot = int(self.ready['owner_address'], 0)
        out = self.tmp / 'batch-end-anchor.jsonl'
        with ModuleWatchSession(COLLECTOR, self.game, self.build_id, output=out) as sess:
            sess.begin(10, 5000)
            vals = sess.read_batch(((addr, 4, owner_slot, addr, 64), (addr + 4, 4, owner_slot, addr, 64)))
            self.assertEqual(vals, (b'Elit', b'eAcc'))
            self.fixture.stdin.write('invalidate\n')
            self.fixture.stdin.flush()
            self.fixture.stdout.readline()
            with self.assertRaisesRegex(NativeReadError, 'packet_anchor_changed_at_end'):
                sess.end()


class ModuleWatchReadsBatchRegressionTests(unittest.TestCase):
    def test_read_heap_values_and_recheck_preserve_batch_order(self):
        k1 = (0x20000, 8, 0x19000, 0x20000, 64)
        k2 = (0x20008, 8, 0x19000, 0x20000, 64)
        heap = {k1: b'\x11' * 8, k2: b'\x22' * 8}

        class FakeBatchSession:
            packet_id = 7
            module_base = 0x10000
            module_size = 0x100000
            connection_failed = False
            closed = False
            supports_read_batch = True
            max_read_batch_items = 64
            max_read_batch_bytes = 32768
            command_id = 7

            def read(self, *key):
                return heap[key]

            def read_batch(self, keys):
                return tuple(heap[k] for k in keys)

        session = FakeBatchSession()
        io = ModuleWatchReads(session, Limits(max_requests=64, max_seconds=5))
        io.phase = 'home_roster'
        self.assertEqual(io.read_heap_values((k1, k2), guard=lambda: None), (heap[k1], heap[k2]))
        self.assertEqual(io.count, 1)
        io.recheck()
        self.assertEqual(io.count, 2)


if __name__ == '__main__':
    unittest.main()
