"""Bounded read-only collector packet session and request-tracking primitives.

All reads are pure read-only inspections through ``elite_access.native_client``.
Pending bytes remain provisional until the matching packet end validates
mappings and owner anchors.
"""
from __future__ import annotations

from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
import time
import types

from elite_access.native_client import NativeReadError, NativeReadSession


def number(value):
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError('invalid_integer')
    return int(value, 0) if isinstance(value, str) else value


def utc():
    return datetime.now(timezone.utc).isoformat()


def identity_key(identity):
    if (not isinstance(identity, dict) or type(identity.get('pid')) is not int or identity['pid'] <= 0 or
            type(identity.get('creation')) is not int or identity['creation'] <= 0 or
            not isinstance(identity.get('path'), str) or not Path(identity['path']).is_absolute()):
        raise ValueError('coordinator_identity_invalid')
    return identity['pid'], identity['creation'], str(Path(identity['path']).resolve()).casefold()



@dataclass(frozen=True)
class Limits:
    max_requests: int = 3200
    max_seconds: float = 90
    max_nodes: int = 192
    max_depth: int = 24
    max_children: int = 64
    max_string_bytes: int = 256
    max_paragraphs: int = 32
    max_text_units: int = 2048
    max_trait_depth: int = 16

    def validate(self):
        if (not 64 <= self.max_requests <= 12000 or not 1 <= self.max_seconds <= 300 or
                not 8 <= self.max_nodes <= 512 or not 1 <= self.max_depth <= 64 or
                not 1 <= self.max_children <= 256 or not 1 <= self.max_string_bytes <= 4096 or
                not 1 <= self.max_paragraphs <= 256 or not 1 <= self.max_text_units <= 2048 or
                not 1 <= self.max_trait_depth <= 16):
            raise ValueError('probe_limits_invalid')


def _noop_emit(_record):
    return None


_NOOP_LAMBDA = lambda _record: None
# Compare semantic code flags (reject *args, **kwargs, generators, coroutines) while
# ignoring CO_NESTED (0x10), CO_NOFREE (0x40), and module __future__ compiler flags.
_NOOP_FLAGS_MASK = 0x3FF & ~0x10 & ~0x40


def _is_noop_emit(fn) -> bool:
    if fn is None or fn is _noop_emit:
        return True
    if not isinstance(fn, types.FunctionType):
        return False
    code = getattr(fn, '__code__', None)
    if code is None or getattr(fn, '__closure__', None):
        return False
    ref = _NOOP_LAMBDA.__code__
    return (
        code.co_code == ref.co_code
        and code.co_consts == ref.co_consts
        and code.co_names == ()
        and code.co_argcount == 1
        and code.co_kwonlyargcount == 0
        and (code.co_flags & _NOOP_FLAGS_MASK) == (ref.co_flags & _NOOP_FLAGS_MASK)
    )


class PacketReads:
    """Log every attempted request before delivery, retaining exact comparison data."""

    def __init__(self, session, limits, emit=None):
        self.session, self.limits = session, limits
        self.emit = _noop_emit if _is_noop_emit(emit) else emit
        self.started = time.monotonic()
        self.count, self.phase = 0, 'discovery'
        self.saved, self.objects = {}, {}

    def call(self, kind, args, action):
        self.count += 1
        emit = self.emit
        if emit is None or emit is _noop_emit:
            if self.count > self.limits.max_requests:
                raise ValueError('request_budget_exceeded')
            if time.monotonic() - self.started > self.limits.max_seconds:
                raise ValueError('time_budget_exceeded')
            value = action()
            if time.monotonic() - self.started > self.limits.max_seconds:
                raise ValueError('time_budget_exceeded_after_request')
            return value
        logged_args = list(args) if kind == 'read' and isinstance(args, tuple) else args
        request = {'request_id': self.count, 'at': utc(), 'phase': self.phase,
                   'kind': kind, 'request': logged_args,
                   'collector_command_id_expected': getattr(self.session, 'command_id', 0) + 1}
        emit({**request, 'event': 'attempt'})
        try:
            if self.count > self.limits.max_requests:
                raise ValueError('request_budget_exceeded')
            if time.monotonic() - self.started > self.limits.max_seconds:
                raise ValueError('time_budget_exceeded')
            value = action()
            if time.monotonic() - self.started > self.limits.max_seconds:
                raise ValueError('time_budget_exceeded_after_request')
        except Exception as error:
            emit({**request, 'event': 'failed', 'error': str(error), 'error_type': type(error).__name__})
            raise
        emit({**request, 'event': 'completed'})
        return value

    def read(self, address, size, owner_slot, expected_owner, span):
        key = (address, size, owner_slot, expected_owner, span)
        batch_queue = getattr(self, '_batch_read_queue', None)
        if batch_queue:
            queued_key, value = batch_queue.pop(0)
            if queued_key != key:
                raise ValueError('batch_read_queue_key_mismatch')
            if len(value) != size:
                raise ValueError('short_read')
            if key in self.saved and self.saved[key] != value:
                raise ValueError(f'packet_value_changed:{hex(address)}:{size}')
            self.saved[key] = value
            return value
        def checked():
            value = self.session.read(*key)
            if len(value) != size:
                raise ValueError('short_read')
            if key in self.saved and self.saved[key] != value:
                raise ValueError(f'packet_value_changed:{hex(address)}:{size}')
            self.saved[key] = value
            return value
        return self.call('read', key, checked)

    def read_many(self, keys):
        """Read bounded owned ranges using session.read_batch when supported, else sequential."""
        keys = tuple(keys)
        if not keys:
            return ()
        if len(keys) == 1:
            return (self.read(*keys[0]),)
        check_abort = getattr(self, '_check_abort', None)
        if callable(check_abort):
            check_abort()
        session = self.session
        use_batch = (
            getattr(session, 'supports_read_batch', False) is True
            and callable(getattr(session, 'read_batch', None))
            and not getattr(self, '_batch_read_queue', None)
            and not getattr(self, '_abc_namespace_minimum', None)
        )
        if not use_batch:
            return tuple(self.read(*key) for key in keys)

        can_reuse = self.phase == 'discovery' and type(self).read is not PacketReads.read
        if can_reuse:
            missing = []
            missing_seen = set()
            for key in keys:
                if key not in self.saved and key not in missing_seen:
                    missing_seen.add(key)
                    missing.append(key)
            if not missing:
                return tuple(self.saved[key] for key in keys)
            if len(missing) == 1:
                self.read(*missing[0])
                return tuple(self.saved[key] for key in keys)
            to_fetch = missing
        else:
            to_fetch = list(keys)

        max_items = min(getattr(session, 'max_read_batch_items', 64), 64)
        max_bytes = min(getattr(session, 'max_read_batch_bytes', 32768), 32768)
        max_chars = getattr(session, 'max_read_batch_line_chars', 3960)
        fetched = []
        offset = 0
        total = len(to_fetch)
        while offset < total:
            if callable(check_abort):
                check_abort()
            group = []
            total_bytes = 0
            line_chars = 10  # len('read_batch')
            idx = offset
            while idx < total and len(group) < max_items:
                key = to_fetch[idx]
                item_bytes = key[1]
                token_len = 1 + len(f'{key[0]:#x}:{item_bytes}:{key[2]:#x}:{key[3]:#x}:{key[4]:#x}')
                if group and (total_bytes + item_bytes > max_bytes or line_chars + token_len > max_chars):
                    break
                group.append(key)
                total_bytes += item_bytes
                line_chars += token_len
                idx += 1
            if len(group) == 1:
                fetched.append(self.read(*group[0]))
            else:
                group_tuple = tuple(group)

                def checked_batch(g=group_tuple):
                    raws = session.read_batch(g)
                    if len(raws) != len(g):
                        raise ValueError('batch_read_count_mismatch')
                    for k, val in zip(g, raws):
                        if len(val) != k[1]:
                            raise ValueError('short_read')
                        if k in self.saved and self.saved[k] != val:
                            raise ValueError(f'packet_value_changed:{hex(k[0])}:{k[1]}')
                        self.saved[k] = val
                    return raws

                fetched.extend(self.call('read_batch', [len(group_tuple)], checked_batch))
            offset += len(group)

        if can_reuse:
            return tuple(self.saved[key] for key in keys)
        return tuple(fetched)

    def object_fields(self, address, vtable_rva, fields):
        fields = tuple(fields)
        key = (address, vtable_rva, fields)
        def checked():
            value = self.session.object_fields(address, vtable_rva, fields)
            if key in self.objects and self.objects[key] != value:
                raise ValueError(f'packet_object_changed:{hex(address)}')
            self.objects[key] = value
            return value
        return self.call('object', {'address': address, 'vtable_rva': vtable_rva, 'fields': fields}, checked)

    def recheck(self):
        self.phase = 'end_recheck'
        self._recheck_group('read', tuple(self.saved), self.read)
        self._recheck_group('object', tuple(self.objects), self.object_fields)

    def _recheck_group(self, kind, keys, read):
        """Only an already-discovered, ordered group may be sent ahead."""
        pipeline = getattr(self.session, 'pipeline_reads', None)
        window = getattr(self.session, 'max_pipeline_reads', 0)
        if not callable(pipeline) or type(window) is not int or window < 2:
            for key in keys:
                read(*key)
            return

        offset = 0
        while offset < len(keys):
            size = min(window, len(keys) - offset, self.limits.max_requests - self.count)
            if size < 2 or time.monotonic() - self.started >= self.limits.max_seconds:
                # Preserve per-request attempt/failure logging at the budget
                # boundary without sending any excess commands to the collector.
                read(*keys[offset])
                offset += 1
                continue
            group = keys[offset:offset + size]
            with pipeline(tuple((kind, key) for key in group)) as dispatched:
                if dispatched and self.emit is not None and self.emit is not _noop_emit:
                    self.emit({'event': 'dispatched', 'kind': 'pipeline', 'phase': self.phase,
                               'first_command_id_expected': self.session.command_id + 1,
                               'request_count': size})
                for key in group:
                    read(*key)
            offset += size


class PacketAnchorChanged(NativeReadError):
    """The collector discarded this packet and stayed ready for a new one."""

    def __init__(self, packet_id, reason='packet_anchor_changed_at_end'):
        super().__init__(reason)
        self.packet_id = packet_id
        self.reason = reason


class BatchWatchSession(NativeReadSession):
    """Private adapter: pending records never pass through the normal reader."""

    packet_id = None
    max_pipeline_reads = 16
    max_pipeline_bytes = 4096
    max_read_batch_items = 64
    max_read_batch_bytes = 32768
    max_read_batch_line_chars = 3960

    def __init__(self, *args, metrics: bool = True, **kwargs):
        super().__init__(*args, metrics=metrics, **kwargs)
        self.lock = RLock()
        self._pipelined = None
        self._game_creation_str = str(self.game['creation'])

    def _greeting(self):
        greeting = getattr(self, 'module_greeting', None)
        if type(greeting) is dict:
            return greeting
        greeting = getattr(self, 'server_greeting', None)
        return greeting if type(greeting) is dict else None

    @property
    def supports_read_batch(self):
        greeting = self._greeting()
        return greeting is not None and greeting.get('read_batch_protocol') == 1

    @property
    def supports_packet_discard(self):
        greeting = self._greeting()
        return greeting is not None and greeting.get('packet_discard') is True

    @property
    def supports_fast_packet(self):
        greeting = self._greeting()
        return greeting is not None and greeting.get('packet_fast_mode') is True

    @property
    def supports_vtable_scan(self):
        greeting = self._greeting()
        return greeting is not None and greeting.get('vtable_scan_protocol') == 1

    @property
    def effective_max_read_size(self) -> int:
        greeting = self._greeting()
        val = greeting.get('max_read_size') if greeting is not None else None
        return int(val) if type(val) is int and 4096 <= val <= 65536 else 4096

    @property
    def effective_max_owner_span(self) -> int:
        greeting = self._greeting()
        val = greeting.get('max_owner_span') if greeting is not None else None
        return int(val) if type(val) is int and 1048576 <= val <= 67108864 else 1048576

    @property
    def effective_max_batch_bytes(self) -> int:
        greeting = self._greeting()
        val = greeting.get('max_batch_bytes') if greeting is not None else None
        if type(val) is int and 32768 <= val <= 262144:
            return int(val)
        return int(self.max_read_batch_bytes)

    def _identity_matches(self, value):
        creation = getattr(self, '_game_creation_str', None)
        if creation is None:
            creation = str(self.game['creation'])
        return (value.get('pid') == self.game['pid'] and
                str(value.get('creation_filetime')) == creation and
                value.get('build_id') == self.build_id)

    def _exchange(self, line, kind):
        with self.lock:
            if self.closed or self.child is None or self.child.poll() is not None:
                raise NativeReadError('collector_not_running')
            if self.connection_failed:
                raise NativeReadError('collector_connection_failed')
            self.command_id += 1
            try:
                pipelined = getattr(self, '_pipelined', None)
                if pipelined is None:
                    self.child.stdin.write(line + '\n')
                    self.child.stdin.flush()
                elif not pipelined or pipelined.popleft() != line:
                    raise NativeReadError('collector_pipeline_command_mismatch')
                item = self._next()  # Logs the original pending kind, unchanged.
                payload = item['payload']
                if payload.get('command_id') != self.command_id:
                    raise NativeReadError('collector_response_out_of_order')
                if (item.get('kind') == 'native_packet_discarded'
                        and getattr(self, '_packet_fast_mode', False)
                        and self.packet_id is not None
                        and pipelined is None
                        and payload.get('reason') in (
                            'owner_anchor_mismatch', 'object_vtable_mismatch',
                            'unstable_double_read', 'packet_anchor_changed',
                            'read_failed_or_partial', 'packet_time_limit_exceeded',
                        )):
                    false_fields = ('pending', 'validated', 'product_eligible', 'atomic_snapshot', 'aba_excluded')
                    if (not self._identity_matches(payload) or type(payload.get('packet_id')) is not int
                            or payload['packet_id'] != self.packet_id
                            or payload.get('packet_invalidated') is not True
                            or payload.get('runtime_semantics') is not None
                            or any(payload.get(field) is not False for field in false_fields)):
                        raise NativeReadError('collector_discarded_fast_packet_mismatch')
                    packet, self.packet_id = self.packet_id, None
                    self._packet_fast_mode = False
                    raise PacketAnchorChanged(packet, payload['reason'])
                if item.get('kind') == 'native_packet_discarded' and line == f'end_retry {self.packet_id}':
                    mismatch = payload.get('anchor_mismatch')
                    false_fields = ('pending', 'validated', 'product_eligible', 'atomic_snapshot', 'aba_excluded')
                    if (self.packet_id is None or pipelined is not None or kind != 'native_packet_finished' or
                            not self._identity_matches(payload) or type(payload.get('packet_id')) is not int or
                            payload['packet_id'] != self.packet_id or type(payload.get('commands')) is not int or
                            payload['commands'] != self.pending_commands or
                            self.command_id != self.packet_id + self.pending_commands + 1 or
                            payload.get('reason') != 'packet_anchor_changed_at_end' or
                            payload.get('packet_invalidated') is not True or payload.get('runtime_semantics') is not None or
                            any(payload.get(field) is not False for field in false_fields) or
                            not isinstance(mismatch, dict) or mismatch.get('phase') != 'packet_end'):
                        raise NativeReadError('collector_discarded_packet_mismatch')
                    try:
                        slot, expected, observed = (number(mismatch[key])
                            for key in ('owner_slot', 'expected_owner', 'observed_owner'))
                    except (KeyError, ValueError) as error:
                        raise NativeReadError('collector_discarded_anchor_invalid') from error
                    if not (0 < slot < 2**64 and 0 < expected < 2**64 and 0 <= observed < 2**64
                            and expected != observed):
                        raise NativeReadError('collector_discarded_anchor_invalid')
                    packet, self.packet_id = self.packet_id, None
                    self._packet_fast_mode = False
                    raise PacketAnchorChanged(packet)
                if item.get('kind') == 'native_error':
                    raise NativeReadError(payload.get('reason', 'native_error'))
                if item.get('kind') != kind:
                    raise NativeReadError('collector_packet_record_kind_mismatch')
                return payload
            except PacketAnchorChanged:
                raise
            except Exception:
                self.connection_failed = True
                raise

    @contextmanager
    def _pipeline(self, lines):
        """Send bounded ordinary packet reads; consume each via its usual decoder."""
        with self.lock:
            if (self.packet_id is None or self._pipelined is not None or
                    not 1 <= len(lines) <= self.max_pipeline_reads or
                    self.pending_commands + len(lines) > self._packet_command_limit or
                    self.closed or self.connection_failed or self.child is None or
                    self.child.poll() is not None):
                raise NativeReadError('collector_pipeline_unavailable')
            # Count CRLF even if the local text pipe uses LF. Keep the write within
            # one native input chunk; unusually large groups use the serial path.
            if sum(len(line) + 2 for line in lines) > self.max_pipeline_bytes:
                yield False
                return
            self._pipelined = deque(lines)
            write_ok = False
            try:
                self.child.stdin.write('\n'.join(lines) + '\n')
                self.child.stdin.flush()
                write_ok = True
                yield True
                if self._pipelined:
                    raise NativeReadError('collector_pipeline_incomplete')
            except BaseException:
                # Only poison the connection when the wire can be out of sync
                # (write/flush failed or unread pipelined responses remain in flight).
                if not write_ok or self._pipelined:
                    self.connection_failed = True
                raise
            finally:
                self._pipelined = None

    def begin(self, max_commands, max_elapsed_ms, *, fast: bool = False):
        if (self.packet_id is not None or type(max_commands) is not int or
                type(max_elapsed_ms) is not int or not 1 <= max_commands <= 12000 or
                not 1 <= max_elapsed_ms <= 300000 or type(fast) is not bool):
            raise ValueError('packet_begin_invalid')
        use_fast = fast and self.supports_fast_packet
        verb = 'begin_fast' if use_fast else 'begin'
        expected_mapping = 'packet_rpm_anchors_fast_v1' if use_fast else 'packet_observed_pages_ranges_end_pending_v3'
        value = self._exchange(f'{verb} {max_commands} {max_elapsed_ms}', 'native_packet_started')
        if (not self._identity_matches(value) or value.get('packet_id') != self.command_id or value.get('pending') is not True or
                value.get('validated') is not False or value.get('max_commands') != max_commands or
                value.get('max_elapsed_ms') != max_elapsed_ms or
                value.get('mapping_validation') != expected_mapping):
            self.connection_failed = True
            raise NativeReadError('collector_packet_begin_mismatch')
        self.packet_id, self.pending_commands = self.command_id, 0
        self._packet_command_limit = max_commands
        self._packet_fast_mode = use_fast
        return value

    def _pending(self, payload):
        expected_mapping = (
            'packet_rpm_anchors_fast_v1'
            if getattr(self, '_packet_fast_mode', False)
            else 'packet_observed_pages_ranges_end_pending_v3'
        )
        if (not self._identity_matches(payload) or self.packet_id is None or payload.get('packet_id') != self.packet_id or
                payload.get('pending') is not True or payload.get('validated') is not False or
                payload.get('mapping_validation') != expected_mapping):
            self.connection_failed = True
            raise NativeReadError('collector_pending_identity_mismatch')
        self.pending_commands += 1

    def _read_line(self, address, size, owner_slot, expected_owner, span):
        values = (address, size, owner_slot, expected_owner, span)
        if (self.packet_id is None or any(type(value) is not int for value in values) or
                min(address, owner_slot, expected_owner) <= 0 or
                not 1 <= size <= self.effective_max_read_size or
                not 1 <= span <= self.effective_max_owner_span or
                address < expected_owner or address + size > expected_owner + span or
                max(address + size, owner_slot + 8, expected_owner + span) >= 2**64):
            raise ValueError('watch_read_invalid')
        return 'read ' + ' '.join(map(str, values))

    def read(self, address, size, owner_slot, expected_owner, span):
        p = self._exchange(self._read_line(address, size, owner_slot, expected_owner, span),
                           'native_pending_sample')
        try:
            self._pending(p)
            if (number(p['address']) != address or p.get('size') != size or
                    number(p['owner_address']) != owner_slot or
                    number(p['expected_owner']) != expected_owner or
                    p.get('double_read_equal') is not True or p.get('owner_anchor_checked') is not True):
                raise ValueError('sample_shape')
            raw = bytes.fromhex(p['bytes_hex'])
            if len(raw) != size:
                raise ValueError('sample_size')
            return raw
        except Exception as error:
            self.connection_failed = True
            raise NativeReadError('collector_pending_sample_mismatch') from error

    def _read_batch_token(self, address, size, owner_slot, expected_owner, span):
        values = (address, size, owner_slot, expected_owner, span)
        if (self.packet_id is None or any(type(value) is not int for value in values) or
                min(address, owner_slot, expected_owner) <= 0 or
                not 1 <= size <= self.effective_max_read_size or
                not 1 <= span <= self.effective_max_owner_span or
                address < expected_owner or address + size > expected_owner + span or
                max(address + size, owner_slot + 8, expected_owner + span) >= 2**64):
            raise ValueError('watch_read_invalid')
        return f'{address:#x}:{size}:{owner_slot:#x}:{expected_owner:#x}:{span:#x}'

    def read_batch(self, requests):
        """Read 1..64 bounded owned ranges in a single packet command."""
        if not requests or len(requests) > self.max_read_batch_items:
            raise ValueError('watch_read_batch_size_invalid')
        tokens = []
        total_bytes = 0
        for req in requests:
            if type(req) is not tuple or len(req) != 5:
                raise ValueError('watch_read_invalid')
            tokens.append(self._read_batch_token(*req))
            total_bytes += req[1]
        if total_bytes > self.effective_max_batch_bytes:
            raise ValueError('watch_read_batch_bytes_invalid')
        line = 'read_batch ' + ' '.join(tokens)
        if len(line) > self.max_read_batch_line_chars:
            raise ValueError('watch_read_batch_line_too_long')
        p = self._exchange(line, 'native_pending_batch_sample')
        try:
            self._pending(p)
            items = p.get('items')
            if (p.get('count') != len(requests) or type(items) is not list or len(items) != len(requests)
                    or p.get('double_read_equal') is not True or p.get('owner_anchor_checked') is not True
                    or p.get('object_lifetime') != 'unproven' or p.get('runtime_semantics') is not None
                    or p.get('atomic_snapshot') is not False):
                raise ValueError('batch_sample_shape')
            out = []
            for req, hex_str in zip(requests, items):
                if type(hex_str) is not str:
                    raise ValueError('batch_sample_item_type')
                raw = bytes.fromhex(hex_str)
                if len(raw) != req[1]:
                    raise ValueError('batch_sample_item_size')
                out.append(raw)
            return tuple(out)
        except Exception as error:
            self.connection_failed = True
            raise NativeReadError('collector_pending_batch_sample_mismatch') from error

    def _object_line(self, address, vtable_rva, fields):
        if (self.packet_id is None or not 0 < address < 2**64 or not 0 <= vtable_rva < 2**64 or
                not 1 <= len(fields) <= 64 or len(set(fields)) != len(fields) or
                sum(size for _, size in fields) > 4096 or any(
                    not 0 <= offset <= 1048576 or not 1 <= size <= 4096 or
                    offset + size > 1048576 or address + offset + size >= 2**64
                    for offset, size in fields)):
            raise ValueError('watch_object_invalid')
        return f'object {address} {vtable_rva} ' + ' '.join(f'{offset}:{size}' for offset, size in fields)

    def object_fields(self, address, vtable_rva, fields):
        fields = tuple((number(offset), number(size)) for offset, size in fields)
        p = self._exchange(self._object_line(address, vtable_rva, fields), 'native_pending_object_snapshot')
        try:
            self._pending(p)
            if (number(p['object_address']) != address or number(p['vtable_rva']) != vtable_rva or
                    p.get('vtable_checked_per_field') is not True or p.get('atomic_snapshot') is not False or
                    p.get('owner_proven') is not False or p.get('runtime_semantics') is not None or
                    len(p.get('fields', [])) != len(fields)):
                raise ValueError('object_shape')
            result = {}
            for key, field in zip(fields, p['fields']):
                if ((number(field['offset']), field['size']) != key or field.get('error') is not None or
                        field.get('stable') is not True):
                    raise ValueError('object_field_unstable')
                first, second = bytes.fromhex(field['first_hex']), bytes.fromhex(field['second_hex'])
                if first != second or len(first) != key[1]:
                    raise ValueError('object_field_bytes')
                result[key] = first
            return result
        except Exception as error:
            self.connection_failed = True
            raise NativeReadError('collector_pending_object_mismatch') from error

    @property
    def supports_vtable_scan_resume(self) -> bool:
        greeting = self._greeting()
        return self.supports_vtable_scan and greeting.get('vtable_scan_resume') is True

    def scan_vtable(self, vtable_rva: int, *, max_hits: int = 8, max_ms: int = 3000) -> tuple[int, ...]:
        """Scan committed private RW memory for objects whose leading QWORD equals base + vtable_rva."""
        return self._scan_vtable(vtable_rva, max_hits, max_ms)[0]

    def scan_vtable_slice(self, vtable_rva: int, *, start: int, max_hits: int, max_ms: int) -> tuple[tuple[int, ...], int]:
        """Search on from ``start`` (0 is the beginning).

        Returns the hits and where the next slice begins, which is 0 once the end was reached.
        """
        if not self.supports_vtable_scan_resume or type(start) is not int or not 0 <= start < 2**64 or start & 7:
            raise ValueError('scan_vtable_invalid')
        return self._scan_vtable(vtable_rva, max_hits, max_ms, start)

    def _scan_vtable(self, vtable_rva: int, max_hits: int, max_ms: int, start: int | None = None) -> tuple[tuple[int, ...], int]:
        if self.packet_id is not None:
            raise ValueError('scan_vtable_forbidden_in_packet')
        if (type(vtable_rva) is not int or not 0 <= vtable_rva < 2**64
                or type(max_hits) is not int or not 1 <= max_hits <= 64
                or type(max_ms) is not int or not 1 <= max_ms <= 15000):
            raise ValueError('scan_vtable_invalid')
        line = f'scan_vtable {vtable_rva:#x} {max_hits} {max_ms}'
        p = self._exchange(line if start is None else f'{line} {start:#x}', 'native_vtable_scan')
        try:
            hits_raw = p.get('hits')
            if (not self._identity_matches(p)
                    or number(p['vtable_rva']) != vtable_rva
                    or p.get('runtime_semantics') is not None
                    or type(hits_raw) is not list
                    or p.get('hit_count') != len(hits_raw)):
                raise ValueError('vtable_scan_shape')
            hits = []
            for raw in hits_raw:
                addr = number(raw)
                if not 0 < addr < 2**64:
                    raise ValueError('vtable_scan_hit_invalid')
                hits.append(addr)
            following = 0 if start is None else number(p['next_address'])
            if following and following < start:  # the same place means a slice without time to read
                raise ValueError('vtable_scan_next_address_invalid')
            return tuple(hits), following
        except Exception as error:
            self.connection_failed = True
            raise NativeReadError('collector_vtable_scan_mismatch') from error

    def end(self):
        return self._end('end')

    def end_retry(self):
        greeting = self._greeting()
        return self._end('end_retry' if greeting and greeting.get('packet_end_retry') is True else 'end')

    def discard(self, packet_id=None):
        """Abort the active packet without anchor/mapping validation when supported."""
        if packet_id is not None:
            if type(packet_id) is not int or packet_id <= 0:
                raise ValueError('packet_id_invalid')
            if self.packet_id is None:
                raise ValueError('packet_not_started')
            if packet_id != self.packet_id:
                raise ValueError('packet_id_mismatch')
        elif self.packet_id is None:
            return None
        if self.supports_packet_discard:
            packet, commands = self.packet_id, self.pending_commands
            p = self._exchange(f'discard {packet}', 'native_packet_discarded')
            false_fields = ('pending', 'validated', 'product_eligible', 'atomic_snapshot', 'aba_excluded')
            if (not self._identity_matches(p) or type(p.get('packet_id')) is not int or
                    p['packet_id'] != packet or type(p.get('commands')) is not int or
                    p['commands'] != commands or
                    self.command_id != packet + commands + 1 or
                    p.get('reason') != 'packet_discarded_by_client' or
                    p.get('packet_invalidated') is not True or p.get('runtime_semantics') is not None or
                    any(p.get(field) is not False for field in false_fields)):
                self.connection_failed = True
                raise NativeReadError('collector_packet_discard_mismatch')
            self.packet_id = None
            self._packet_fast_mode = False
            return p
        try:
            return self.end_retry()
        except PacketAnchorChanged as error:
            return {'packet_id': error.packet_id, 'packet_invalidated': True,
                    'validated': False, 'pending': False}

    def _end(self, verb):
        if self.packet_id is None:
            raise ValueError('packet_not_started')
        packet, commands = self.packet_id, self.pending_commands
        expected_mapping = (
            'packet_rpm_anchors_fast_v1'
            if getattr(self, '_packet_fast_mode', False)
            else 'packet_observed_pages_initial_ranges_and_end_v3'
        )
        p = self._exchange(f'{verb} {packet}', 'native_packet_finished')
        if (not self._identity_matches(p) or p.get('packet_id') != packet or p.get('validated') is not True or
                p.get('pending') is not False or p.get('commands') != commands or
                p.get('first_command_id') != (packet + 1 if commands else 0) or
                p.get('last_command_id') != (self.command_id - 1 if commands else 0) or
                p.get('mapping_validation') != expected_mapping or
                p.get('anchor_validation') != 'per_request_and_end' or
                p.get('identity_and_file_verified_at_end') is not True or
                p.get('atomic_snapshot') is not False or p.get('aba_excluded') is not False):
            self.connection_failed = True
            raise NativeReadError('collector_packet_end_mismatch')
        self.packet_id = None
        self._packet_fast_mode = False
        return p


class WatchReads(PacketReads):
    """Deduplicate first-pass requests; always issue every final comparison."""

    def read(self, *key):
        if self.phase == 'discovery' and key in self.saved:
            return self.saved[key]
        return super().read(*key)

