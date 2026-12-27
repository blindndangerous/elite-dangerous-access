"""Elite Dangerous accessibility research and assistive output."""
from __future__ import annotations

from pathlib import Path
import sys

__version__ = "1.0.0-beta.5"

_REPO_ROOT = Path(__file__).resolve().parents[2]
if (_REPO_ROOT / "native").is_dir():
    _root_str = str(_REPO_ROOT)
    if _root_str not in sys.path:
        sys.path.append(_root_str)
