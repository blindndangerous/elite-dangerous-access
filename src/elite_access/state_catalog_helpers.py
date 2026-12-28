"""Stateless parsing and immutable-copy helpers for :mod:`elite_access.state_catalog`."""
from __future__ import annotations

import copy
from datetime import datetime, timezone
from functools import lru_cache
import hashlib
import json
import math
from typing import Any

from .protocol import parse_timestamp

_IMMUTABLE_SCALARS = (type(None), bool, int, float, str, bytes)


@lru_cache(maxsize=512)
def _parse_ts_str(value: str) -> datetime:
    return parse_timestamp(value)


def _parse_ts(value: Any) -> datetime:
    return _parse_ts_str(value) if type(value) is str else parse_timestamp(value)


def _canonical_digest(data: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')
    ).hexdigest()


def _is_immutable(value: Any) -> bool:
    if type(value) in _IMMUTABLE_SCALARS:
        return True
    if type(value) is tuple:
        return all(_is_immutable(item) for item in value)
    return False


def _safe_copy(value: Any) -> Any:
    return value if _is_immutable(value) else copy.deepcopy(value)


def _stamp(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')


def _number(value, low=None, high=None):
    if type(value) not in (int, float):
        return None
    try:
        result = float(value)
    except OverflowError:
        return None
    return result if math.isfinite(result) and (low is None or low <= result) and (high is None or result <= high) else None


def _text(value):
    if (not isinstance(value, str) or not value.strip() or value.strip().startswith('$')
            or len(value) > 256 or any(ord(c) < 32 for c in value)):
        return None
    return value.strip()


def _flags(value):
    return value if type(value) is int and 0 <= value < 2**64 else None
