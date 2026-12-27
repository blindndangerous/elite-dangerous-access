"""Shared 4-way ``Left Alt + Arrow`` review cursor for non-focusable UI surfaces.

Keeps PR #65's ``LineReader`` intact for 1D text reading while routing
non-focusable surfaces through a 3-tier priority model without modifying
``DashboardKeyGate`` or ``HotkeysMixin``:

1. Primary registered surfaces (External Panel ``details_popup``, Galaxy Map
   ``map_panel_text`` / ``galaxy_map_3d``, and specialized 2D comparison grids).
2. Structured ``reader_lines`` fallback (Mission Board, Commodities Market,
   Fire Groups, and ``generic_ui`` companion panes).
3. Universal ``generic_text`` fallback for any active snapshot with a
   ``description``, ``companion_texts``, or multi-line ``texts``.

Unused axes return ``False`` so those arrows continue passing untouched to
Elite Dangerous.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from .line_reader import LineReader, split_lines

ReviewAxis = Literal['vertical', 'horizontal']


@dataclass(frozen=True)
class ReviewAxes:
    """Axes claimed by a review surface and whether holding a key repeats."""

    vertical: bool = False
    horizontal: bool = False
    vertical_repeat: bool = False
    horizontal_repeat: bool = False

    @property
    def any_active(self) -> bool:
        return self.vertical or self.horizontal


@dataclass(frozen=True)
class ReviewMoveResult:
    """Spoken text produced by one review-cursor step."""

    text: str
    surface: str
    axis: ReviewAxis
    step: int


class ReviewSurface(Protocol):
    """Contract implemented by non-focusable review adapters."""

    name: str

    def sync(self, context: Any) -> ReviewAxes:
        """Inspect *context* and return the axes this surface currently claims."""

    def move(self, axis: ReviewAxis, step: int) -> str | None:
        """Move along *axis* by *step* (``-1`` or ``+1``) and return spoken text."""

    def reset(self) -> None:
        """Clear cursor state when leaving the screen or losing focus."""


class TextLineReviewSurface:
    """1D vertical adapter wrapping ``LineReader`` without modifying it."""

    def __init__(
        self,
        name: str,
        text_getter: Callable[[Any], str | tuple[str, ...] | None],
        *,
        repeat: bool = False,
    ) -> None:
        self.name = name
        self._text_getter = text_getter
        self._repeat = bool(repeat)
        self._reader = LineReader()

    def sync(self, context: Any) -> ReviewAxes:
        active = self._reader.set_text(self._text_getter(context))
        return ReviewAxes(
            vertical=active,
            horizontal=False,
            vertical_repeat=(self._repeat if active else False),
            horizontal_repeat=False,
        )

    def move(self, axis: ReviewAxis, step: int) -> str | None:
        if axis != 'vertical':
            return None
        return self._reader.move(step)

    def reset(self) -> None:
        self._reader.set_text(None)


@dataclass(frozen=True)
class GridTable:
    """Structured table snapshot for 1D spec lists or 2D comparison grids."""

    key: Any
    rows: tuple[tuple[str, ...], ...]
    row_headers: tuple[str, ...] = ()
    col_headers: tuple[str, ...] = ()


class GridReviewSurface:
    """2D cell-by-cell comparison adapter with concise clamping at all edges.

    1-column tables automatically leave ``horizontal`` inactive so
    ``Left Alt + Left/Right`` remain available to the game. When
    ``preserve_position`` is ``True`` (the default), moving focus to a new item
    retains the matching row header (or clamps safely) so players can compare
    the same stat across items without navigating from the top every time.
    """

    def __init__(
        self,
        name: str,
        table_getter: Callable[[Any], GridTable | None],
        *,
        preserve_position: bool = True,
        repeat_vertical: bool = False,
        repeat_horizontal: bool = False,
    ) -> None:
        self.name = name
        self._table_getter = table_getter
        self._preserve_position = bool(preserve_position)
        self._repeat_vertical = bool(repeat_vertical)
        self._repeat_horizontal = bool(repeat_horizontal)
        self._table: GridTable | None = None
        self._row = -1
        self._col = 0
        self._last_row_header: str | None = None
        self._pending_read_current = False
        self._announced_col: int | None = None

    @staticmethod
    def _max_cols(table: GridTable) -> int:
        return max((len(r) for r in table.rows), default=0)

    @staticmethod
    def _header_at(headers: tuple[str, ...], index: int) -> str:
        if 0 <= index < len(headers):
            return headers[index].strip()
        return ''

    def _update_row_header(self, table: GridTable) -> None:
        hdr = self._header_at(table.row_headers, self._row)
        self._last_row_header = hdr or None

    def set_table(self, table: GridTable | None) -> ReviewAxes:
        if table is None or not table.rows:
            self.reset()
            return ReviewAxes()
        max_cols = self._max_cols(table)
        if max_cols <= 0:
            self.reset()
            return ReviewAxes()

        if self._table is not None and table.key == self._table.key:
            self._table = table
            if self._row >= 0:
                self._row = min(self._row, len(table.rows) - 1)
                self._col = min(self._col, max(0, len(table.rows[self._row]) - 1))
                self._update_row_header(table)
        else:
            if self._preserve_position and self._row >= 0:
                matched_row: int | None = None
                if self._last_row_header:
                    target = self._last_row_header.casefold()
                    for idx, raw_hdr in enumerate(table.row_headers):
                        if idx < len(table.rows) and raw_hdr.strip().casefold() == target:
                            matched_row = idx
                            break
                if matched_row is not None:
                    self._row = matched_row
                else:
                    self._row = min(self._row, len(table.rows) - 1)
                self._col = min(self._col, max(0, len(table.rows[self._row]) - 1))
                self._update_row_header(table)
                self._pending_read_current = True
            else:
                self._row = -1
                self._col = 0
                self._last_row_header = None
                self._pending_read_current = False
                self._announced_col = None
            self._table = table

        has_h = max_cols > 1
        return ReviewAxes(
            vertical=True,
            horizontal=has_h,
            vertical_repeat=self._repeat_vertical,
            horizontal_repeat=(self._repeat_horizontal and has_h),
        )

    def sync(self, context: Any) -> ReviewAxes:
        return self.set_table(self._table_getter(context))

    def _format_cell(
        self,
        table: GridTable,
        row: int,
        col: int,
        *,
        include_row: bool,
        include_col: bool,
    ) -> str:
        row_vals = table.rows[row]
        val = row_vals[col] if col < len(row_vals) else ''
        row_hdr = self._header_at(table.row_headers, row) if include_row else ''
        col_hdr = self._header_at(table.col_headers, col) if (include_col and self._max_cols(table) > 1) else ''
        if row_hdr and col_hdr:
            return f'{row_hdr}, {col_hdr}: {val}'
        if row_hdr:
            return f'{row_hdr}: {val}'
        if col_hdr:
            return f'{col_hdr}: {val}'
        return val

    def move(self, axis: ReviewAxis, step: int) -> str | None:
        table = self._table
        if table is None or not table.rows:
            return None
        max_cols = self._max_cols(table)
        if axis == 'vertical':
            if self._row < 0:
                self._row = 0
                self._col = min(self._col, max(0, len(table.rows[0]) - 1))
                first_entry = True
                self._pending_read_current = False
            elif self._pending_read_current:
                self._col = min(self._col, max(0, len(table.rows[self._row]) - 1))
                first_entry = False
                self._pending_read_current = False
            else:
                self._row = max(0, min(self._row + step, len(table.rows) - 1))
                self._col = min(self._col, max(0, len(table.rows[self._row]) - 1))
                first_entry = False
            self._update_row_header(table)
            include_col = bool(max_cols > 1 and (first_entry or self._announced_col != self._col))
            text = self._format_cell(table, self._row, self._col, include_row=True, include_col=include_col)
            self._announced_col = self._col
            return text
        if axis == 'horizontal':
            if max_cols <= 1:
                return None
            if self._row < 0:
                self._row = 0
                self._col = 0
                include_row = True
                self._pending_read_current = False
            else:
                include_row = self._pending_read_current
                self._pending_read_current = False
                self._col = max(0, min(self._col + step, max(0, len(table.rows[self._row]) - 1)))
            self._update_row_header(table)
            text = self._format_cell(
                table,
                self._row,
                self._col,
                include_row=include_row,
                include_col=True,
            )
            self._announced_col = self._col
            return text
        return None

    def reset(self) -> None:
        self._table = None
        self._row = -1
        self._col = 0
        self._last_row_header = None
        self._pending_read_current = False
        self._announced_col = None


class ReviewCursorRouter:
    """Routes ``Left Alt + Arrow`` steps to the highest-priority active surface.

    Primary surfaces always take precedence over ``fallback_surfaces``, so
    screen-specific adapters (e.g. Galaxy Map or 2D Outfitting/Market grids)
    registered with ``register(...)`` cleanly override generic 1D fallbacks.
    """

    def __init__(
        self,
        surfaces: Iterable[ReviewSurface] = (),
        *,
        fallback_surfaces: Iterable[ReviewSurface] = (),
    ) -> None:
        self._surfaces: list[ReviewSurface] = []
        self._fallback_surfaces: list[ReviewSurface] = []
        self._active_surface: ReviewSurface | None = None
        self._axes = ReviewAxes()
        for surface in surfaces:
            self.register(surface, fallback=False)
        for surface in fallback_surfaces:
            self.register(surface, fallback=True)

    @property
    def surfaces(self) -> tuple[ReviewSurface, ...]:
        return tuple(self._surfaces) + tuple(self._fallback_surfaces)

    @property
    def active_surface_name(self) -> str | None:
        return self._active_surface.name if self._active_surface is not None else None

    @property
    def axes(self) -> ReviewAxes:
        return self._axes

    def register(
        self,
        surface: ReviewSurface,
        *,
        priority: int | None = None,
        fallback: bool = False,
    ) -> None:
        """Register *surface*, replacing any existing surface with the same name."""
        if self._active_surface is not None and self._active_surface.name == surface.name:
            self._active_surface.reset()
            self._active_surface = None
            self._axes = ReviewAxes()
        self._surfaces = [s for s in self._surfaces if s.name != surface.name]
        self._fallback_surfaces = [s for s in self._fallback_surfaces if s.name != surface.name]
        target = self._fallback_surfaces if fallback else self._surfaces
        if priority is None:
            target.append(surface)
        else:
            idx = max(0, min(priority, len(target)))
            target.insert(idx, surface)

    def sync(self, context: Any) -> ReviewAxes:
        chosen: ReviewSurface | None = None
        chosen_axes = ReviewAxes()
        for surface in (*self._surfaces, *self._fallback_surfaces):
            axes = surface.sync(context)
            if axes.any_active:
                chosen = surface
                chosen_axes = axes
                break
        if self._active_surface is not None and self._active_surface is not chosen:
            self._active_surface.reset()
        self._active_surface = chosen
        self._axes = chosen_axes
        return chosen_axes

    def move(self, axis: ReviewAxis, step: int, context: Any = None) -> ReviewMoveResult | None:
        if context is not None:
            self.sync(context)
        active = self._active_surface
        if active is None:
            return None
        if axis == 'vertical' and not self._axes.vertical:
            return None
        if axis == 'horizontal' and not self._axes.horizontal:
            return None
        text = active.move(axis, step)
        if not text:
            return None
        return ReviewMoveResult(text=text, surface=active.name, axis=axis, step=step)

    def reset(self) -> None:
        for surface in (*self._surfaces, *self._fallback_surfaces):
            surface.reset()
        self._active_surface = None
        self._axes = ReviewAxes()


def _norm_review_key(line: str) -> str:
    return ' '.join(line.split()).casefold()


def _append_split_lines(raw_items: Iterable[Any], out: list[str], seen: set[str]) -> None:
    for item in raw_items:
        if not isinstance(item, str):
            continue
        for part in split_lines(item):
            cleaned = part.strip()
            if not cleaned:
                continue
            key = _norm_review_key(cleaned)
            if key and key not in seen:
                seen.add(key)
                out.append(cleaned)


def extract_snapshot_review_lines(snap: Any) -> tuple[str, ...] | None:
    """Extract universal 1D review lines from an active ``UIFocusSnapshot``."""
    if snap is None:
        return None
    if (
        getattr(snap, 'is_editing', False)
        or getattr(snap, 'is_text_input', False)
        or getattr(snap, 'is_wait_state', False)
        or getattr(snap, 'unlabelled', False)
    ):
        return None
    if getattr(snap, 'root_class', None) == 'MapUIApp':
        meta = getattr(snap, 'map_focus_meta', None)
        zone = meta.get('zone') if isinstance(meta, dict) else None
        if zone in ('map_canvas', 'top_search'):
            return None

    raw_comp = getattr(snap, 'companion_texts', ())
    comp_items = raw_comp if isinstance(raw_comp, (tuple, list)) else ()
    raw_desc = getattr(snap, 'description', None)

    comp_lines: list[str] = []
    seen: set[str] = set()
    _append_split_lines(comp_items, comp_lines, seen)

    desc_lines: list[str] = []
    if isinstance(raw_desc, str) and raw_desc.strip():
        _append_split_lines((raw_desc,), desc_lines, seen)

    # Keep button labels out when a shared description exists so moving across sibling
    # buttons preserves the player's reading position.
    if desc_lines:
        return tuple(comp_lines + desc_lines)

    raw_texts = getattr(snap, 'texts', ())
    text_items = raw_texts if isinstance(raw_texts, (tuple, list)) else ()
    lines: list[str] = []
    seen_all: set[str] = set()
    _append_split_lines(text_items, lines, seen_all)
    _append_split_lines(comp_items, lines, seen_all)
    if comp_lines or len(lines) >= 2:
        return tuple(lines)
    return None


def _extract_structured_reader_lines(provider: Any) -> str | tuple[str, ...] | None:
    """Return structured ``snap.reader_lines``, splitting prose only on ``generic_ui``."""
    if provider is None:
        return None
    snap_getter = getattr(provider, 'current_review_snapshot', None)
    if not callable(snap_getter):
        getter = getattr(provider, 'current_reader_lines', None)
        return getter() if callable(getter) else None

    snap = snap_getter()
    if snap is None or getattr(snap, 'is_editing', False) or getattr(snap, 'is_text_input', False):
        return None
    raw_rl = getattr(snap, 'reader_lines', None)
    if not raw_rl:
        return None

    if isinstance(raw_rl, str):
        base_items = [raw_rl.strip()] if raw_rl.strip() else []
    elif isinstance(raw_rl, (tuple, list)):
        base_items = [s.strip() for s in raw_rl if isinstance(s, str) and s.strip()]
    else:
        base_items = []
    if not base_items:
        return None

    out: list[str] = []
    seen: set[str] = set()
    norm_lines: list[str] = []
    is_generic_ui = getattr(snap, 'screen_kind', None) == 'generic_ui'
    for item in base_items:
        parts = split_lines(item) if (is_generic_ui and ('\n' in item or len(item) >= 60)) else (item,)
        for part in parts:
            cleaned = part.strip()
            if not cleaned:
                continue
            pk = _norm_review_key(cleaned)
            if pk and pk not in seen:
                seen.add(pk)
                norm_lines.append(pk)
                out.append(cleaned)

    raw_desc = getattr(snap, 'description', None)
    if isinstance(raw_desc, str) and raw_desc.strip():
        for part in split_lines(raw_desc):
            cleaned = part.strip()
            if not cleaned:
                continue
            pk = _norm_review_key(cleaned)
            if pk and pk not in seen and not any(pk in existing for existing in norm_lines):
                seen.add(pk)
                norm_lines.append(pk)
                out.append(cleaned)

    return tuple(out) or None


def build_default_review_router(provider_getter: Callable[[], Any]) -> ReviewCursorRouter:
    """Create the default 3-tier router: primary pop-ups, ``reader_lines``, and ``generic_text``."""

    def _details_popup_text(_ctx: Any) -> str | tuple[str, ...] | None:
        provider = provider_getter()
        if provider is None:
            return None
        getter = getattr(provider, 'current_details_text', None)
        return getter() if callable(getter) else None

    def _reader_lines_text(_ctx: Any) -> str | tuple[str, ...] | None:
        return _extract_structured_reader_lines(provider_getter())

    def _generic_snapshot_text(_ctx: Any) -> str | tuple[str, ...] | None:
        provider = provider_getter()
        if provider is None:
            return None
        snap_getter = getattr(provider, 'current_review_snapshot', None)
        if not callable(snap_getter):
            return None
        return extract_snapshot_review_lines(snap_getter())

    return ReviewCursorRouter(
        (TextLineReviewSurface('details_popup', _details_popup_text),),
        fallback_surfaces=(
            TextLineReviewSurface('reader_lines', _reader_lines_text),
            TextLineReviewSurface('generic_text', _generic_snapshot_text),
        ),
    )


REVIEW_HOTKEY_MAP: dict[str, tuple[ReviewAxis, int]] = {
    'review_up': ('vertical', -1),
    'review_down': ('vertical', 1),
    'review_left': ('horizontal', -1),
    'review_right': ('horizontal', 1),
    'line_previous': ('vertical', -1),
    'line_next': ('vertical', 1),
}


def apply_review_axes_to_gate(gate: Any, axes: ReviewAxes) -> None:
    """Push active review axes and repeat flags to ``DashboardKeyGate``."""
    if gate is not None:
        gate.configure(
            review_v_active=axes.vertical,
            review_h_active=axes.horizontal,
            review_v_repeat=axes.vertical_repeat,
            review_h_repeat=axes.horizontal_repeat,
        )


def dispatch_review_hotkey(worker: Any, router: ReviewCursorRouter, axis: ReviewAxis, step: int) -> ReviewMoveResult | None:
    """Move *router*, sync the key gate, and deliver/record any spoken output."""
    import time

    res = router.move(axis, step, context=worker)
    apply_review_axes_to_gate(getattr(worker, 'dashboard_gate', None), router.axes)
    if res is None:
        return None
    worker.deliver([worker.engine.make_message(res.text, 55, f'hud:review:{res.surface}:{time.monotonic_ns()}', scope='hud_query')])
    worker.record('system', 'review_cursor_read', {'surface': res.surface, 'axis': res.axis, 'step': res.step, 'text': res.text})
    return res
