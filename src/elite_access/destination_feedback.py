"""Spoken confirmation when the in-system destination lock changes.

Status.json carries the locked destination (System address, Body id, Name).
Players who cannot see the HUD otherwise have no way to know whether a
station, a planet or nothing is locked before they engage supercruise.
Other-system targets are already announced from the FSDTarget journal event,
so this module only speaks for destinations inside the current system, or
when the current system is not yet known.
"""

from __future__ import annotations

from typing import Any, Mapping

from .accessibility import AccessibilityEngine, FOCUS, INFO
from .i18n import pick, t
from .protocol import Observation, SpeechMessage
from .ship_feedback import _NON_STATION_POI_RE, _STATION_DEST_RE

_SHIP_CONTEXTS = frozenset({'ship', 'fighter', 'srv'})
_SYSTEM_EVENTS = frozenset({'Location', 'FSDJump', 'CarrierJump'})


def _clean_name(dest: Mapping[str, Any]) -> str | None:
    for key in ('Name_Localised', 'Name'):
        val = dest.get(key)
        if isinstance(val, str):
            cleaned = val.strip()
            if cleaned and not cleaned.startswith('$'):
                return cleaned
    return None


def _looks_like_station(name: str) -> bool:
    if _NON_STATION_POI_RE.search(name):
        return False
    return bool(_STATION_DEST_RE.search(name))


def _parts(obs: Observation | Mapping[str, Any]) -> tuple[Any, Any, Any]:
    if isinstance(obs, Observation):
        return obs.source, obs.kind, obs.payload
    if isinstance(obs, Mapping):
        return obs.get('source'), obs.get('kind'), obs.get('payload', {})
    return None, None, {}


class DestinationLockFeedback:
    def __init__(self, engine: AccessibilityEngine) -> None:
        self.engine = engine
        self._seeded = False
        self._current_system: int | None = None
        self._fsd_target_system: int | None = None
        self._last_sig: tuple[Any, ...] | None = None
        self._last_was_local = False

    def reset(self) -> None:
        self._seeded = False
        self._current_system = None
        self._fsd_target_system = None
        self._last_sig = None
        self._last_was_local = False

    def on_observation(self, obs: Observation | Mapping[str, Any], *, verbosity: str = 'normal') -> list[SpeechMessage]:
        source, kind, payload = _parts(obs)
        if self.engine.last_rejection is not None or not isinstance(payload, Mapping):
            return []
        if source == 'journal':
            self._on_journal(kind, payload)
            return []
        if source == 'status':
            return self._on_status(payload, verbosity=verbosity)
        return []

    def _on_journal(self, kind: Any, data: Mapping[str, Any]) -> None:
        if kind in _SYSTEM_EVENTS:
            addr = data.get('SystemAddress')
            if type(addr) is int and addr != self._current_system:
                self._current_system = addr
                # Arriving in a new system: any previous in-system lock is gone.
                self._last_was_local = False
        elif kind == 'FSDTarget':
            addr = data.get('SystemAddress')
            self._fsd_target_system = addr if type(addr) is int else None
        elif kind == 'LoadGame':
            self.reset()

    def _on_status(self, data: Mapping[str, Any], *, verbosity: str) -> list[SpeechMessage]:
        ctx = self.engine.read_state('context.vehicle')
        if ctx.status != 'current' or ctx.value not in _SHIP_CONTEXTS:
            return []
        dest = data.get('Destination')
        if isinstance(dest, Mapping):
            name = _clean_name(dest)
            sig = (dest.get('System'), dest.get('Body'), name)
        else:
            name, sig = None, None
        if not self._seeded:
            # Startup: remember the current lock silently instead of announcing it.
            self._seeded = True
            self._last_sig = sig
            self._last_was_local = sig is not None and self._is_local(sig[0])
            return []
        if sig == self._last_sig:
            return []
        self._last_sig = sig
        if sig is None:
            was_local = self._last_was_local
            self._last_was_local = False
            if not was_local or verbosity == 'quiet' or self._docked(data):
                return []
            return [self.engine.make_message(
                pick('목적지 해제', 'Destination cleared'),
                INFO, 'ship:destination_lock', scope='status',
            )]
        system = sig[0]
        local = self._is_local(system)
        self._last_was_local = local
        if name is None:
            # Locked, but the game gave only an unlocalised token: nothing useful to say.
            return []
        if not local and (self._current_system is not None or system == self._fsd_target_system):
            return []
        if local and _looks_like_station(name):
            text = t('목적지 설정: {name}, 이 성계의 정거장', 'Destination locked: {name}, station in this system', name=name)
        elif local:
            text = t('목적지 설정: {name}, 이 성계', 'Destination locked: {name}, in this system', name=name)
        else:
            text = t('목적지 설정: {name}', 'Destination locked: {name}', name=name)
        return [self.engine.make_message(text, FOCUS, 'ship:destination_lock', scope='status')]

    def _is_local(self, system: Any) -> bool:
        return self._current_system is not None and type(system) is int and system == self._current_system

    @staticmethod
    def _docked(data: Mapping[str, Any]) -> bool:
        # Status.json Flags bit 0 = docked, bit 1 = landed. The game drops the lock on arrival.
        flags = data.get('Flags')
        return type(flags) is int and bool(flags & 0b11)
