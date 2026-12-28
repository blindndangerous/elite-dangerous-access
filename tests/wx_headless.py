"""Pure-Python headless wxPython stub for offline unit tests (zero Win32 HWNDs).

Installs an in-memory ``wx`` module into ``sys.modules`` and reloads the
wx-dependent ``elite_access`` UI modules in topological order so offline tests
never create unpumped Win32 ``wx.App`` / ``wx.Frame`` / ``wx.Dialog`` HWNDs
that can stall Windows UIA/MSAA and freeze live NVDA.

Set ``ELITE_ACCESS_REAL_WX=1`` to opt out locally and use real ``wxPython``.
"""
from __future__ import annotations

from collections import deque
from contextlib import contextmanager
import importlib
import os
import sys
import threading
import types
from typing import Any, Callable, Iterator


_UI_MODULES: tuple[str, ...] = (
    'elite_access.launcher_focus_guard',
    'elite_access.launcher_tab_views',
    'elite_access.launcher_tabs',
    'elite_access.updater_dialog',
    'elite_access.launcher_window',
)


def use_real_wx() -> bool:
    """Return True only when the developer explicitly opts into real wxPython."""
    return os.environ.get('ELITE_ACCESS_REAL_WX', '0').strip().lower() in ('1', 'true', 'yes')


class FakeEvent:
    def __init__(self, eventType: int = 0, id: int = 0) -> None:
        self._event_type = int(eventType)
        self._id = int(id)
        self._skipped = False
        self._vetoed = False
        self._can_veto = True
        self._event_object: Any = None

    def GetEventType(self) -> int:
        return self._event_type

    def SetEventType(self, eventType: int) -> None:
        self._event_type = int(eventType)

    def GetId(self) -> int:
        return self._id

    def SetId(self, id: int) -> None:
        self._id = int(id)

    def Skip(self, skip: bool = True) -> None:
        self._skipped = bool(skip)

    def GetSkipped(self) -> bool:
        return self._skipped

    def CanVeto(self) -> bool:
        return self._can_veto

    def SetCanVeto(self, canVeto: bool) -> None:
        self._can_veto = bool(canVeto)

    def Veto(self, veto: bool = True) -> None:
        if self._can_veto:
            self._vetoed = bool(veto)

    def GetVeto(self) -> bool:
        return self._vetoed

    def GetEventObject(self) -> Any:
        return self._event_object

    def SetEventObject(self, obj: Any) -> None:
        self._event_object = obj


class FakeCommandEvent(FakeEvent):
    def __init__(self, commandEventType: int = 0, id: int = 0) -> None:
        super().__init__(commandEventType, id)
        self._int = 0
        self._string = ''

    def GetInt(self) -> int:
        return self._int

    def SetInt(self, i: int) -> None:
        self._int = int(i)

    def GetSelection(self) -> int:
        return self._int

    def SetSelection(self, sel: int) -> None:
        self._int = int(sel)

    def GetString(self) -> str:
        return self._string

    def SetString(self, s: str) -> None:
        self._string = str(s)

    def IsChecked(self) -> bool:
        return bool(self._int)


class FakeBookCtrlEvent(FakeCommandEvent):
    def __init__(self, commandEventType: int = 0, id: int = 0, nSel: int = -1, nOldSel: int = -1) -> None:
        super().__init__(commandEventType, id)
        self._int = int(nSel)
        self._old_sel = int(nOldSel)

    def GetOldSelection(self) -> int:
        return self._old_sel

    def SetOldSelection(self, sel: int) -> None:
        self._old_sel = int(sel)


class FakeListEvent(FakeCommandEvent):
    def __init__(self, commandEventType: int = 0, id: int = 0, index: int = 0) -> None:
        super().__init__(commandEventType, id)
        self._index = int(index)

    def GetIndex(self) -> int:
        return self._index

    def SetIndex(self, index: int) -> None:
        self._index = int(index)


class FakeKeyEvent(FakeEvent):
    def __init__(self, keyEventType: int = 0) -> None:
        super().__init__(keyEventType, 0)
        self._key_code = 0
        self._modifiers = 0

    def GetKeyCode(self) -> int:
        return self._key_code

    def SetKeyCode(self, keyCode: int) -> None:
        self._key_code = int(keyCode)

    def GetModifiers(self) -> int:
        return self._modifiers

    def SetModifiers(self, modifiers: int) -> None:
        self._modifiers = int(modifiers)


class FakeCloseEvent(FakeEvent):
    pass


class FakeEventBinder:
    def __init__(self, evt_type: int) -> None:
        self.typeId = int(evt_type)


class FakeAcceleratorEntry:
    def __init__(self, flags: int = 0, keyCode: int = 0, cmd: int = 0, item: Any = None) -> None:
        self.flags = flags
        self.keyCode = keyCode
        self.cmd = cmd
        self.item = item


class FakeAcceleratorTable:
    def __init__(self, entries: Any = ()) -> None:
        self.entries = list(entries)


class FakeSizer:
    def __init__(self) -> None:
        self._items: list[Any] = []

    def Add(self, item: Any, proportion: int = 0, flag: int = 0, border: int = 0, userData: Any = None) -> None:
        self._items.append((item, proportion, flag, border, userData))

    def AddStretchSpacer(self, prop: int = 1) -> None:
        self._items.append(('stretch_spacer', prop))

    def AddSpacer(self, size: int) -> None:
        self._items.append(('spacer', size))

    def Layout(self) -> None:
        pass

    def Fit(self, _window: Any = None) -> None:
        pass


class FakeBoxSizer(FakeSizer):
    def __init__(self, orient: int = 4) -> None:
        super().__init__()
        self.orient = orient


class FakeStaticBoxSizer(FakeBoxSizer):
    def __init__(self, box_or_orient: Any, orient_or_parent: Any = 4) -> None:
        orient = orient_or_parent if isinstance(orient_or_parent, int) else box_or_orient
        super().__init__(int(orient) if isinstance(orient, int) else 4)
        self.box = None if isinstance(box_or_orient, int) else box_or_orient


class FakeListItem:
    def __init__(self) -> None:
        self._text = ''
        self._width = -1

    def SetText(self, text: str) -> None:
        self._text = str(text)

    def GetText(self) -> str:
        return self._text

    def SetWidth(self, width: int) -> None:
        self._width = int(width)

    def GetWidth(self) -> int:
        return self._width


class _HeadlessRuntimeState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.app: FakeApp | None = None
        self.focused: FakeWindow | None = None
        self.next_id = 1000
        self.call_after_queue: deque[tuple[Callable[..., Any], tuple[Any, ...], dict[str, Any]]] = deque()
        self.active_timers: set[Any] = set()

    def alloc_id(self) -> int:
        with self.lock:
            self.next_id += 1
            return self.next_id

    def reset(self) -> None:
        with self.lock:
            timers = list(self.active_timers)
            self.active_timers.clear()
            self.call_after_queue.clear()
            self.focused = None
            self.app = None
        for t in timers:
            try:
                t.Stop()
            except Exception:
                pass


_STATE = _HeadlessRuntimeState()


class FakeApp:
    def __init__(self, redirect: bool = False, filename: str | None = None, useBestVisual: bool = False, clearSigInt: bool = True) -> None:
        self.redirect = redirect
        self.filename = filename
        self.useBestVisual = useBestVisual
        self.clearSigInt = clearSigInt
        self._top_window: Any = None
        with _STATE.lock:
            _STATE.app = self

    @staticmethod
    def Get() -> FakeApp | None:
        return _STATE.app

    def SetTopWindow(self, win: Any) -> None:
        self._top_window = win

    def GetTopWindow(self) -> Any:
        return self._top_window

    def MainLoop(self) -> int:
        self.ProcessPendingEvents()
        return 0

    def ExitMainLoop(self) -> None:
        pass

    def ProcessPendingEvents(self) -> None:
        # Drain queued CallAfter callbacks (bounded to guard against infinite re-queuing)
        for _ in range(1000):
            with _STATE.lock:
                if not _STATE.call_after_queue:
                    break
                batch = list(_STATE.call_after_queue)
                _STATE.call_after_queue.clear()
            for fn, args, kwargs in batch:
                fn(*args, **kwargs)

    def Yield(self, onlyIfNeeded: bool = False) -> bool:
        self.ProcessPendingEvents()
        return True

    def Destroy(self) -> None:
        timers: list[Any] = []
        with _STATE.lock:
            if _STATE.app is self:
                _STATE.app = None
                _STATE.call_after_queue.clear()
                _STATE.focused = None
                timers = list(_STATE.active_timers)
                _STATE.active_timers.clear()
        for t in timers:
            try:
                t.Stop()
            except Exception:
                pass


def _get_app() -> FakeApp | None:
    return FakeApp.Get()


def _call_after(callableObj: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
    with _STATE.lock:
        if _STATE.app is None:
            raise RuntimeError('wx.App is not active')
        _STATE.call_after_queue.append((callableObj, args, kwargs))


class FakeCallLater:
    def __init__(self, millis: int, callableObj: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        self._millis = max(0, int(millis))
        self._callable = callableObj
        self._args = args
        self._kwargs = kwargs
        self._stopped = False
        self._has_run = False
        self._generation = 0
        self._result: Any = None
        self._timer: threading.Timer | None = None
        with _STATE.lock:
            _STATE.active_timers.add(self)
        self.Start(self._millis)

    def Start(self, millis: int | None = None, *args: Any, **kwargs: Any) -> None:
        self.Stop()
        if millis is not None:
            self._millis = max(0, int(millis))
        if args:
            self._args = args
        if kwargs:
            self._kwargs = kwargs
        self._stopped = False
        self._has_run = False
        gen = self._generation
        delay = self._millis / 1000.0
        timer = threading.Timer(delay, self._on_timer, args=(gen,))
        timer.daemon = True
        self._timer = timer
        with _STATE.lock:
            _STATE.active_timers.add(self)
        timer.start()

    def Stop(self) -> None:
        self._generation += 1
        self._stopped = True
        t = self._timer
        self._timer = None
        if t is not None:
            t.cancel()
        with _STATE.lock:
            _STATE.active_timers.discard(self)

    def _on_timer(self, gen: int) -> None:
        if self._stopped or gen != self._generation:
            return
        self.Notify()

    def IsRunning(self) -> bool:
        return not self._stopped and not self._has_run and self._timer is not None

    def HasRun(self) -> bool:
        return self._has_run

    def GetResult(self) -> Any:
        return self._result

    def Notify(self) -> None:
        with _STATE.lock:
            _STATE.active_timers.discard(self)
            app = _STATE.app
        if self._stopped or app is None:
            return
        self._has_run = True
        try:
            _call_after(self._invoke)
        except RuntimeError:
            pass

    def _invoke(self) -> None:
        if self._stopped:
            return
        self._result = self._callable(*self._args, **self._kwargs)


class FakeTimer:
    def __init__(self, owner: Any = None, id: int = -1) -> None:
        self._owner = owner
        self._id = id
        self._running = False
        self._timer: threading.Timer | None = None
        self._handler: Callable[..., Any] | None = None

    def Bind(self, _event: Any, handler: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        self._handler = handler

    def Start(self, milliseconds: int = -1, oneShot: bool = False) -> bool:
        self.Stop()
        self._running = True
        with _STATE.lock:
            _STATE.active_timers.add(self)
        return True

    def Stop(self) -> None:
        self._running = False
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        with _STATE.lock:
            _STATE.active_timers.discard(self)

    def IsRunning(self) -> bool:
        return self._running


class FakeWindow:
    def __init__(
        self,
        parent: FakeWindow | None = None,
        id: int = -1,
        pos: tuple[int, int] = (-1, -1),
        size: tuple[int, int] = (-1, -1),
        style: int = 0,
        name: str = '',
    ) -> None:
        self._parent = parent
        self._id = _STATE.alloc_id() if id == -1 else int(id)
        self._pos = pos
        self._size = size
        self._min_size = (-1, -1)
        self._style = style
        self._name = str(name)
        self._label = ''
        self._title = ''
        self._enabled = True
        self._shown = True
        self._destroyed = False
        self._children: list[FakeWindow] = []
        self._sizer: FakeSizer | None = None
        self._bindings: dict[int, list[Callable[[Any], Any]]] = {}
        self._accel_table: FakeAcceleratorTable | None = None
        if parent is not None:
            parent._ensure_alive()
            parent._children.append(self)

    def _ensure_alive(self) -> None:
        if self._destroyed:
            raise RuntimeError(f'wrapped C/C++ object of type {type(self).__name__} has been deleted')

    def __bool__(self) -> bool:
        return not self._destroyed

    def GetHandle(self) -> int:
        self._ensure_alive()
        return 0

    def GetId(self) -> int:
        self._ensure_alive()
        return self._id

    def SetId(self, id: int) -> None:
        self._ensure_alive()
        self._id = int(id)

    def GetParent(self) -> FakeWindow | None:
        self._ensure_alive()
        return self._parent

    def GetChildren(self) -> list[FakeWindow]:
        self._ensure_alive()
        return list(self._children)

    def GetTopLevelParent(self) -> FakeWindow:
        self._ensure_alive()
        cur: FakeWindow = self
        while cur._parent is not None and not isinstance(cur, FakeTopLevelWindow):
            cur = cur._parent
        return cur

    def GetLabel(self) -> str:
        self._ensure_alive()
        return self._label

    def SetLabel(self, label: str) -> None:
        self._ensure_alive()
        self._label = str(label)

    def GetName(self) -> str:
        self._ensure_alive()
        return self._name

    def SetName(self, name: str) -> None:
        self._ensure_alive()
        self._name = str(name)

    def Enable(self, enable: bool = True) -> bool:
        self._ensure_alive()
        changed = self._enabled != bool(enable)
        self._enabled = bool(enable)
        return changed

    def Disable(self) -> bool:
        return self.Enable(False)

    def IsEnabled(self) -> bool:
        self._ensure_alive()
        return self._enabled

    def Show(self, show: bool = True) -> bool:
        self._ensure_alive()
        changed = self._shown != bool(show)
        self._shown = bool(show)
        return changed

    def Hide(self) -> bool:
        return self.Show(False)

    def IsShown(self) -> bool:
        self._ensure_alive()
        return self._shown

    def Raise(self) -> None:
        self._ensure_alive()

    def SetFocus(self) -> None:
        self._ensure_alive()
        if self._enabled:
            with _STATE.lock:
                _STATE.focused = self

    @staticmethod
    def FindFocus() -> FakeWindow | None:
        with _STATE.lock:
            win = _STATE.focused
        if win is not None and win._destroyed:
            return None
        return win

    def SetMinSize(self, minSize: tuple[int, int]) -> None:
        self._ensure_alive()
        self._min_size = tuple(minSize)

    def GetMinSize(self) -> tuple[int, int]:
        self._ensure_alive()
        return self._min_size

    def SetSize(self, size: tuple[int, int]) -> None:
        self._ensure_alive()
        self._size = tuple(size)

    def GetSize(self) -> tuple[int, int]:
        self._ensure_alive()
        return self._size

    def SetSizer(self, sizer: FakeSizer | None, deleteOld: bool = True) -> None:
        self._ensure_alive()
        self._sizer = sizer

    def GetSizer(self) -> FakeSizer | None:
        self._ensure_alive()
        return self._sizer

    def Layout(self) -> bool:
        self._ensure_alive()
        return True

    def Fit(self) -> None:
        self._ensure_alive()

    def SetAcceleratorTable(self, accel: FakeAcceleratorTable) -> None:
        self._ensure_alive()
        self._accel_table = accel

    def Bind(self, event: FakeEventBinder | int, handler: Callable[[Any], Any], source: Any = None, id: int = -1, id2: int = -1) -> None:
        self._ensure_alive()
        evt_id = event.typeId if isinstance(event, FakeEventBinder) else int(event)
        self._bindings.setdefault(evt_id, []).append(handler)

    def ProcessEvent(self, event: FakeEvent) -> bool:
        self._ensure_alive()
        handlers = list(self._bindings.get(event.GetEventType(), ()))
        if not handlers:
            return False
        for handler in reversed(handlers):
            event.Skip(False)
            handler(event)
            if not event.GetSkipped():
                return True
        return False

    def Close(self, force: bool = False) -> bool:
        if self._destroyed:
            return False
        evt = FakeCloseEvent(FakeWxIds.wxEVT_CLOSE_WINDOW, self._id)
        evt.SetCanVeto(not force)
        evt.SetEventObject(self)
        handled = self.ProcessEvent(evt)
        if evt.GetVeto() and not force:
            return False
        if not handled and not self._destroyed:
            self.Destroy()
        return True

    def Destroy(self) -> bool:
        if self._destroyed:
            return False
        for child in list(self._children):
            child.Destroy()
        self._destroyed = True
        with _STATE.lock:
            if _STATE.focused is self:
                _STATE.focused = None
        return True


class FakeTopLevelWindow(FakeWindow):
    def __init__(
        self,
        parent: FakeWindow | None = None,
        id: int = -1,
        title: str = '',
        pos: tuple[int, int] = (-1, -1),
        size: tuple[int, int] = (-1, -1),
        style: int = 0,
        name: str = '',
    ) -> None:
        super().__init__(parent, id=id, pos=pos, size=size, style=style, name=name)
        self._title = str(title)
        self._escape_id = FakeWxIds.ID_CANCEL
        self._active = True

    def GetTitle(self) -> str:
        self._ensure_alive()
        return self._title

    def SetTitle(self, title: str) -> None:
        self._ensure_alive()
        self._title = str(title)

    def IsActive(self) -> bool:
        self._ensure_alive()
        return self._active and self._shown

    def SetEscapeId(self, id: int) -> None:
        self._ensure_alive()
        self._escape_id = int(id)

    def GetEscapeId(self) -> int:
        self._ensure_alive()
        return self._escape_id


class FakeFrame(FakeTopLevelWindow):
    def __init__(
        self,
        parent: FakeWindow | None = None,
        id: int = -1,
        title: str = '',
        pos: tuple[int, int] = (-1, -1),
        size: tuple[int, int] = (-1, -1),
        style: int = 0,
        name: str = 'frame',
    ) -> None:
        super().__init__(parent, id=id, title=title, pos=pos, size=size, style=style, name=name)


class FakeDialog(FakeTopLevelWindow):
    def __init__(
        self,
        parent: FakeWindow | None = None,
        id: int = -1,
        title: str = '',
        pos: tuple[int, int] = (-1, -1),
        size: tuple[int, int] = (-1, -1),
        style: int = 0,
        name: str = 'dialog',
    ) -> None:
        super().__init__(parent, id=id, title=title, pos=pos, size=size, style=style, name=name)
        self._modal = False
        self._return_code = FakeWxIds.ID_CANCEL

    def ShowModal(self) -> int:
        self._ensure_alive()
        self._modal = True
        try:
            return self._return_code
        finally:
            self._modal = False

    def IsModal(self) -> bool:
        self._ensure_alive()
        return self._modal

    def EndModal(self, retCode: int) -> None:
        self._ensure_alive()
        self._return_code = int(retCode)
        self._modal = False

    def GetReturnCode(self) -> int:
        self._ensure_alive()
        return self._return_code

    def SetReturnCode(self, retCode: int) -> None:
        self._ensure_alive()
        self._return_code = int(retCode)


class FakePanel(FakeWindow):
    def __init__(
        self,
        parent: FakeWindow,
        id: int = -1,
        pos: tuple[int, int] = (-1, -1),
        size: tuple[int, int] = (-1, -1),
        style: int = 0,
        name: str = 'panel',
    ) -> None:
        super().__init__(parent, id=id, pos=pos, size=size, style=style, name=name)


class FakeControl(FakeWindow):
    pass


class FakeStaticBox(FakeControl):
    def __init__(
        self,
        parent: FakeWindow,
        id: int = -1,
        label: str = '',
        pos: tuple[int, int] = (-1, -1),
        size: tuple[int, int] = (-1, -1),
        style: int = 0,
        name: str = 'staticbox',
    ) -> None:
        super().__init__(parent, id=id, pos=pos, size=size, style=style, name=name)
        self._label = str(label)


class FakeStaticText(FakeControl):
    def __init__(
        self,
        parent: FakeWindow,
        id: int = -1,
        label: str = '',
        pos: tuple[int, int] = (-1, -1),
        size: tuple[int, int] = (-1, -1),
        style: int = 0,
        name: str = 'statictext',
    ) -> None:
        super().__init__(parent, id=id, pos=pos, size=size, style=style, name=name)
        self._label = str(label)


class FakeButton(FakeControl):
    def __init__(
        self,
        parent: FakeWindow,
        id: int = -1,
        label: str = '',
        pos: tuple[int, int] = (-1, -1),
        size: tuple[int, int] = (-1, -1),
        style: int = 0,
        name: str = 'button',
    ) -> None:
        super().__init__(parent, id=id, pos=pos, size=size, style=style, name=name)
        self._label = str(label)
        self._is_default = False

    def SetDefault(self) -> None:
        self._ensure_alive()
        self._is_default = True


class FakeCheckBox(FakeControl):
    def __init__(
        self,
        parent: FakeWindow,
        id: int = -1,
        label: str = '',
        pos: tuple[int, int] = (-1, -1),
        size: tuple[int, int] = (-1, -1),
        style: int = 0,
        name: str = 'checkbox',
    ) -> None:
        super().__init__(parent, id=id, pos=pos, size=size, style=style, name=name)
        self._label = str(label)
        self._value = False

    def GetValue(self) -> bool:
        self._ensure_alive()
        return self._value

    def SetValue(self, state: bool) -> None:
        self._ensure_alive()
        self._value = bool(state)

    def IsChecked(self) -> bool:
        return self.GetValue()


class FakeChoice(FakeControl):
    def __init__(
        self,
        parent: FakeWindow,
        id: int = -1,
        pos: tuple[int, int] = (-1, -1),
        size: tuple[int, int] = (-1, -1),
        choices: Any = (),
        style: int = 0,
        name: str = 'choice',
    ) -> None:
        super().__init__(parent, id=id, pos=pos, size=size, style=style, name=name)
        self._items = [str(c) for c in choices]
        self._selection = FakeWxIds.NOT_FOUND

    def Set(self, items: Any) -> None:
        self._ensure_alive()
        self._items = [str(c) for c in items]
        self._selection = FakeWxIds.NOT_FOUND

    def SetItems(self, items: Any) -> None:
        self.Set(items)

    def GetItems(self) -> list[str]:
        self._ensure_alive()
        return list(self._items)

    def GetCount(self) -> int:
        self._ensure_alive()
        return len(self._items)

    def GetSelection(self) -> int:
        self._ensure_alive()
        return self._selection

    def SetSelection(self, n: int) -> None:
        self._ensure_alive()
        idx = int(n)
        if 0 <= idx < len(self._items):
            self._selection = idx
        elif idx == FakeWxIds.NOT_FOUND:
            self._selection = FakeWxIds.NOT_FOUND

    def GetStringSelection(self) -> str:
        self._ensure_alive()
        if 0 <= self._selection < len(self._items):
            return self._items[self._selection]
        return ''

    def GetString(self, n: int) -> str:
        self._ensure_alive()
        idx = int(n)
        return self._items[idx] if 0 <= idx < len(self._items) else ''

    def Append(self, item: str) -> int:
        self._ensure_alive()
        self._items.append(str(item))
        return len(self._items) - 1

    def Clear(self) -> None:
        self.Set(())


class FakeTextCtrl(FakeControl):
    def __init__(
        self,
        parent: FakeWindow,
        id: int = -1,
        value: str = '',
        pos: tuple[int, int] = (-1, -1),
        size: tuple[int, int] = (-1, -1),
        style: int = 0,
        name: str = 'textctrl',
    ) -> None:
        super().__init__(parent, id=id, pos=pos, size=size, style=style, name=name)
        self._value = str(value)
        self._insertion_point = len(self._value)

    def GetValue(self) -> str:
        self._ensure_alive()
        return self._value

    def SetValue(self, value: str) -> None:
        self._ensure_alive()
        self._value = str(value)
        self._insertion_point = len(self._value)

    def ChangeValue(self, value: str) -> None:
        self.SetValue(value)

    def AppendText(self, text: str) -> None:
        self._ensure_alive()
        self._value += str(text)
        self._insertion_point = len(self._value)

    def Clear(self) -> None:
        self.SetValue('')

    def SetInsertionPointEnd(self) -> None:
        self._ensure_alive()
        self._insertion_point = len(self._value)

    def GetInsertionPoint(self) -> int:
        self._ensure_alive()
        return self._insertion_point


class FakeGauge(FakeControl):
    def __init__(
        self,
        parent: FakeWindow,
        id: int = -1,
        range: int = 100,
        pos: tuple[int, int] = (-1, -1),
        size: tuple[int, int] = (-1, -1),
        style: int = 0,
        name: str = 'gauge',
    ) -> None:
        super().__init__(parent, id=id, pos=pos, size=size, style=style, name=name)
        self._range = max(1, int(range))
        self._value = 0

    def SetRange(self, range: int) -> None:
        self._ensure_alive()
        self._range = max(1, int(range))

    def GetRange(self) -> int:
        self._ensure_alive()
        return self._range

    def SetValue(self, pos: int) -> None:
        self._ensure_alive()
        self._value = max(0, min(self._range, int(pos)))

    def GetValue(self) -> int:
        self._ensure_alive()
        return self._value

    def Pulse(self) -> None:
        self._ensure_alive()
        self._value = (self._value + 1) % (self._range + 1)


class FakeNotebook(FakeControl):
    def __init__(
        self,
        parent: FakeWindow,
        id: int = -1,
        pos: tuple[int, int] = (-1, -1),
        size: tuple[int, int] = (-1, -1),
        style: int = 0,
        name: str = 'notebook',
    ) -> None:
        super().__init__(parent, id=id, pos=pos, size=size, style=style, name=name)
        self._pages: list[FakeWindow] = []
        self._page_texts: list[str] = []
        self._selection = FakeWxIds.NOT_FOUND

    def AddPage(self, page: FakeWindow, text: str, select: bool = False, imageId: int = -1) -> bool:
        self._ensure_alive()
        self._pages.append(page)
        self._page_texts.append(str(text))
        if select or self._selection == FakeWxIds.NOT_FOUND:
            self._selection = len(self._pages) - 1
        return True

    def GetPageCount(self) -> int:
        self._ensure_alive()
        return len(self._pages)

    def GetPage(self, nPage: int) -> FakeWindow:
        self._ensure_alive()
        return self._pages[int(nPage)]

    def GetPageText(self, nPage: int) -> str:
        self._ensure_alive()
        return self._page_texts[int(nPage)]

    def SetPageText(self, nPage: int, strText: str) -> bool:
        self._ensure_alive()
        self._page_texts[int(nPage)] = str(strText)
        return True

    def GetSelection(self) -> int:
        self._ensure_alive()
        return self._selection

    def SetSelection(self, nPage: int) -> int:
        self._ensure_alive()
        prev = self._selection
        idx = int(nPage)
        if 0 <= idx < len(self._pages) and idx != prev:
            self._selection = idx
            evt = FakeBookCtrlEvent(FakeWxIds.wxEVT_NOTEBOOK_PAGE_CHANGED, self._id, idx, prev)
            evt.SetEventObject(self)
            self.ProcessEvent(evt)
        return prev

    def ChangeSelection(self, nPage: int) -> int:
        self._ensure_alive()
        prev = self._selection
        idx = int(nPage)
        if 0 <= idx < len(self._pages):
            self._selection = idx
        return prev


class FakeListCtrl(FakeControl):
    def __init__(
        self,
        parent: FakeWindow,
        id: int = -1,
        pos: tuple[int, int] = (-1, -1),
        size: tuple[int, int] = (-1, -1),
        style: int = 0,
        name: str = 'listctrl',
    ) -> None:
        super().__init__(parent, id=id, pos=pos, size=size, style=style, name=name)
        self._columns: list[FakeListItem] = []
        self._rows: list[list[str]] = []
        self._selected: set[int] = set()

    def InsertColumn(self, col: int, heading: str, format: int = 0, width: int = -1) -> int:
        self._ensure_alive()
        item = FakeListItem()
        item.SetText(heading)
        item.SetWidth(width)
        idx = max(0, min(len(self._columns), int(col)))
        self._columns.insert(idx, item)
        return idx

    def SetColumn(self, col: int, item: FakeListItem) -> bool:
        self._ensure_alive()
        idx = int(col)
        if 0 <= idx < len(self._columns):
            self._columns[idx].SetText(item.GetText())
            if item.GetWidth() >= 0:
                self._columns[idx].SetWidth(item.GetWidth())
            return True
        return False

    def GetColumn(self, col: int) -> FakeListItem:
        self._ensure_alive()
        return self._columns[int(col)]

    def GetColumnCount(self) -> int:
        self._ensure_alive()
        return len(self._columns)

    def DeleteAllItems(self) -> bool:
        self._ensure_alive()
        self._rows.clear()
        self._selected.clear()
        return True

    def InsertItem(self, index: int, label: str) -> int:
        self._ensure_alive()
        idx = max(0, min(len(self._rows), int(index)))
        self._rows.insert(idx, [str(label)])
        return idx

    def SetItem(self, index: int, col: int, label: str) -> bool:
        self._ensure_alive()
        r = int(index)
        c = int(col)
        if not (0 <= r < len(self._rows)) or c < 0:
            return False
        row = self._rows[r]
        while len(row) <= c:
            row.append('')
        row[c] = str(label)
        return True

    def GetItemText(self, item: int, col: int = 0) -> str:
        self._ensure_alive()
        r = int(item)
        c = int(col)
        if 0 <= r < len(self._rows) and 0 <= c < len(self._rows[r]):
            return self._rows[r][c]
        return ''

    def GetItemCount(self) -> int:
        self._ensure_alive()
        return len(self._rows)

    def Select(self, idx: int, on: bool = True) -> None:
        self._ensure_alive()
        row = int(idx)
        if on and 0 <= row < len(self._rows):
            self._selected.add(row)
        else:
            self._selected.discard(row)

    def GetFirstSelected(self) -> int:
        self._ensure_alive()
        return min(self._selected) if self._selected else -1


class FakeWxIds:
    NOT_FOUND = -1
    ID_ANY = -1
    ID_OK = 5100
    ID_CANCEL = 5101
    ID_CLOSE = 5001

    wxEVT_BUTTON = 10001
    wxEVT_CHOICE = 10002
    wxEVT_CHECKBOX = 10003
    wxEVT_CLOSE_WINDOW = 10004
    wxEVT_CHAR_HOOK = 10005
    wxEVT_NOTEBOOK_PAGE_CHANGED = 10006
    wxEVT_LIST_ITEM_SELECTED = 10007


def _get_top_level_parent(win: FakeWindow | None) -> FakeWindow | None:
    if win is None:
        return None
    return win.GetTopLevelParent()


def _message_box(message: str, caption: str = '', style: int = 0x0004, parent: FakeWindow | None = None) -> int:
    return FakeWxIds.ID_OK


def build_headless_wx_module() -> types.ModuleType:
    """Create a fresh pure-Python headless ``wx`` module."""
    mod = types.ModuleType('wx')
    mod.__elite_headless_wx__ = True  # type: ignore[attr-defined]
    mod.__version__ = '4.2.0-headless-stub'  # type: ignore[attr-defined]

    # Constants & IDs
    mod.NOT_FOUND = FakeWxIds.NOT_FOUND  # type: ignore[attr-defined]
    mod.ID_ANY = FakeWxIds.ID_ANY  # type: ignore[attr-defined]
    mod.ID_OK = FakeWxIds.ID_OK  # type: ignore[attr-defined]
    mod.ID_CANCEL = FakeWxIds.ID_CANCEL  # type: ignore[attr-defined]
    mod.ID_CLOSE = FakeWxIds.ID_CLOSE  # type: ignore[attr-defined]

    mod.DEFAULT_FRAME_STYLE = 0x20000000  # type: ignore[attr-defined]
    mod.DEFAULT_DIALOG_STYLE = 0x20000000  # type: ignore[attr-defined]
    mod.RESIZE_BORDER = 0x0040  # type: ignore[attr-defined]
    mod.CLOSE_BOX = 0x1000  # type: ignore[attr-defined]

    mod.HORIZONTAL = 4  # type: ignore[attr-defined]
    mod.VERTICAL = 8  # type: ignore[attr-defined]
    mod.EXPAND = 8192  # type: ignore[attr-defined]
    mod.ALL = 240  # type: ignore[attr-defined]
    mod.LEFT = 16  # type: ignore[attr-defined]
    mod.RIGHT = 32  # type: ignore[attr-defined]
    mod.TOP = 64  # type: ignore[attr-defined]
    mod.BOTTOM = 128  # type: ignore[attr-defined]
    mod.ALIGN_RIGHT = 512  # type: ignore[attr-defined]
    mod.ALIGN_CENTER_VERTICAL = 2048  # type: ignore[attr-defined]

    mod.TE_MULTILINE = 32  # type: ignore[attr-defined]
    mod.TE_READONLY = 16  # type: ignore[attr-defined]
    mod.VSCROLL = 0x80000000  # type: ignore[attr-defined]
    mod.LC_REPORT = 32  # type: ignore[attr-defined]
    mod.LC_SINGLE_SEL = 8192  # type: ignore[attr-defined]
    mod.BORDER_SUNKEN = 0x08000000  # type: ignore[attr-defined]

    mod.OK = 0x0004  # type: ignore[attr-defined]
    mod.CANCEL = 0x0010  # type: ignore[attr-defined]
    mod.ICON_ERROR = 0x0200  # type: ignore[attr-defined]
    mod.ICON_INFORMATION = 0x0800  # type: ignore[attr-defined]
    mod.WXK_ESCAPE = 27  # type: ignore[attr-defined]

    mod.ACCEL_NORMAL = 0  # type: ignore[attr-defined]
    mod.ACCEL_ALT = 1  # type: ignore[attr-defined]
    mod.ACCEL_CTRL = 2  # type: ignore[attr-defined]
    mod.ACCEL_SHIFT = 4  # type: ignore[attr-defined]
    mod.DefaultPosition = (-1, -1)  # type: ignore[attr-defined]
    mod.DefaultSize = (-1, -1)  # type: ignore[attr-defined]

    # Event IDs and binders
    mod.wxEVT_BUTTON = FakeWxIds.wxEVT_BUTTON  # type: ignore[attr-defined]
    mod.wxEVT_CHOICE = FakeWxIds.wxEVT_CHOICE  # type: ignore[attr-defined]
    mod.wxEVT_CHECKBOX = FakeWxIds.wxEVT_CHECKBOX  # type: ignore[attr-defined]
    mod.wxEVT_CLOSE_WINDOW = FakeWxIds.wxEVT_CLOSE_WINDOW  # type: ignore[attr-defined]
    mod.wxEVT_CHAR_HOOK = FakeWxIds.wxEVT_CHAR_HOOK  # type: ignore[attr-defined]
    mod.wxEVT_NOTEBOOK_PAGE_CHANGED = FakeWxIds.wxEVT_NOTEBOOK_PAGE_CHANGED  # type: ignore[attr-defined]
    mod.wxEVT_LIST_ITEM_SELECTED = FakeWxIds.wxEVT_LIST_ITEM_SELECTED  # type: ignore[attr-defined]

    mod.EVT_BUTTON = FakeEventBinder(FakeWxIds.wxEVT_BUTTON)  # type: ignore[attr-defined]
    mod.EVT_CHOICE = FakeEventBinder(FakeWxIds.wxEVT_CHOICE)  # type: ignore[attr-defined]
    mod.EVT_CHECKBOX = FakeEventBinder(FakeWxIds.wxEVT_CHECKBOX)  # type: ignore[attr-defined]
    mod.EVT_CLOSE = FakeEventBinder(FakeWxIds.wxEVT_CLOSE_WINDOW)  # type: ignore[attr-defined]
    mod.EVT_CHAR_HOOK = FakeEventBinder(FakeWxIds.wxEVT_CHAR_HOOK)  # type: ignore[attr-defined]
    mod.EVT_NOTEBOOK_PAGE_CHANGED = FakeEventBinder(FakeWxIds.wxEVT_NOTEBOOK_PAGE_CHANGED)  # type: ignore[attr-defined]
    mod.EVT_LIST_ITEM_SELECTED = FakeEventBinder(FakeWxIds.wxEVT_LIST_ITEM_SELECTED)  # type: ignore[attr-defined]

    # Classes
    mod.PyEventBinder = FakeEventBinder  # type: ignore[attr-defined]
    mod.Event = FakeEvent  # type: ignore[attr-defined]
    mod.CommandEvent = FakeCommandEvent  # type: ignore[attr-defined]
    mod.BookCtrlEvent = FakeBookCtrlEvent  # type: ignore[attr-defined]
    mod.ListEvent = FakeListEvent  # type: ignore[attr-defined]
    mod.KeyEvent = FakeKeyEvent  # type: ignore[attr-defined]
    mod.CloseEvent = FakeCloseEvent  # type: ignore[attr-defined]
    mod.AcceleratorEntry = FakeAcceleratorEntry  # type: ignore[attr-defined]
    mod.AcceleratorTable = FakeAcceleratorTable  # type: ignore[attr-defined]

    mod.App = FakeApp  # type: ignore[attr-defined]
    mod.Sizer = FakeSizer  # type: ignore[attr-defined]
    mod.BoxSizer = FakeBoxSizer  # type: ignore[attr-defined]
    mod.StaticBoxSizer = FakeStaticBoxSizer  # type: ignore[attr-defined]
    mod.ListItem = FakeListItem  # type: ignore[attr-defined]

    mod.Window = FakeWindow  # type: ignore[attr-defined]
    mod.TopLevelWindow = FakeTopLevelWindow  # type: ignore[attr-defined]
    mod.Frame = FakeFrame  # type: ignore[attr-defined]
    mod.Dialog = FakeDialog  # type: ignore[attr-defined]
    mod.Panel = FakePanel  # type: ignore[attr-defined]
    mod.Control = FakeControl  # type: ignore[attr-defined]
    mod.StaticBox = FakeStaticBox  # type: ignore[attr-defined]
    mod.StaticText = FakeStaticText  # type: ignore[attr-defined]
    mod.Button = FakeButton  # type: ignore[attr-defined]
    mod.CheckBox = FakeCheckBox  # type: ignore[attr-defined]
    mod.Choice = FakeChoice  # type: ignore[attr-defined]
    mod.TextCtrl = FakeTextCtrl  # type: ignore[attr-defined]
    mod.Gauge = FakeGauge  # type: ignore[attr-defined]
    mod.Notebook = FakeNotebook  # type: ignore[attr-defined]
    mod.ListCtrl = FakeListCtrl  # type: ignore[attr-defined]

    # Functions
    mod.GetApp = _get_app  # type: ignore[attr-defined]
    mod.CallAfter = _call_after  # type: ignore[attr-defined]
    mod.CallLater = FakeCallLater  # type: ignore[attr-defined]
    mod.Timer = FakeTimer  # type: ignore[attr-defined]
    mod.FindFocus = FakeWindow.FindFocus  # type: ignore[attr-defined]
    mod.GetTopLevelParent = _get_top_level_parent  # type: ignore[attr-defined]
    mod.MessageBox = _message_box  # type: ignore[attr-defined]
    return mod


def _reload_ui_modules() -> None:
    for mod_name in _UI_MODULES:
        if mod_name in sys.modules:
            importlib.reload(sys.modules[mod_name])
        else:
            importlib.import_module(mod_name)


class HeadlessWxInstall:
    """Handle returned by :func:`install_headless_wx` to restore ``sys.modules`` cleanly."""

    def __init__(
        self,
        wx_mod: types.ModuleType,
        *,
        active: bool,
        prev_wx: Any = None,
        prev_wx_submods: dict[str, Any] | None = None,
        preexisting_ui_modules: set[str] | None = None,
    ) -> None:
        self.wx = wx_mod
        self._active = active
        self._restored = False
        self._prev_wx = prev_wx
        self._prev_wx_submods = prev_wx_submods or {}
        self._preexisting_ui_modules = preexisting_ui_modules or set()

    def restore(self) -> None:
        if not self._active or self._restored:
            return
        self._restored = True
        global _ACTIVE_DEPTH, _ACTIVE_ROOT_INSTALL
        _ACTIVE_DEPTH = max(0, _ACTIVE_DEPTH - 1)
        if _ACTIVE_DEPTH > 0:
            return
        root = _ACTIVE_ROOT_INSTALL or self
        _ACTIVE_ROOT_INSTALL = None
        root._do_restore()

    def _do_restore(self) -> None:
        _STATE.reset()
        for key in list(sys.modules):
            if key == 'wx' or key.startswith('wx.'):
                sys.modules.pop(key, None)
        if self._prev_wx is not None:
            sys.modules['wx'] = self._prev_wx
        for key, mod in self._prev_wx_submods.items():
            sys.modules[key] = mod

        pkg = sys.modules.get('elite_access')
        for mod_name in _UI_MODULES:
            if mod_name in self._preexisting_ui_modules and mod_name in sys.modules:
                importlib.reload(sys.modules[mod_name])
            else:
                sys.modules.pop(mod_name, None)
                if pkg is not None:
                    short = mod_name.rsplit('.', 1)[-1]
                    if hasattr(pkg, short):
                        try:
                            delattr(pkg, short)
                        except AttributeError:
                            pass


_ACTIVE_DEPTH = 0
_ACTIVE_ROOT_INSTALL: HeadlessWxInstall | None = None


def install_headless_wx() -> HeadlessWxInstall:
    """Install the pure-Python headless ``wx`` stub and reload UI modules.

    Safe across nested callers and when ``elite_access.launcher_window`` (and
    real ``wx``) was previously imported in the same process (e.g. during
    ``unittest discover`` after ``test_access_cli.py``).
    """
    global _ACTIVE_DEPTH, _ACTIVE_ROOT_INSTALL
    if use_real_wx():
        real_wx = importlib.import_module('wx')
        _reload_ui_modules()
        return HeadlessWxInstall(real_wx, active=False)

    if _ACTIVE_DEPTH > 0 and _ACTIVE_ROOT_INSTALL is not None:
        _ACTIVE_DEPTH += 1
        return HeadlessWxInstall(_ACTIVE_ROOT_INSTALL.wx, active=True)

    prev_wx = sys.modules.get('wx')
    prev_wx_submods = {
        k: v for k, v in sys.modules.items() if k.startswith('wx.')
    }
    preexisting_ui_modules = {m for m in _UI_MODULES if m in sys.modules}

    for key in list(prev_wx_submods):
        sys.modules.pop(key, None)

    headless_wx = build_headless_wx_module()
    sys.modules['wx'] = headless_wx
    _STATE.reset()
    _reload_ui_modules()

    _ACTIVE_DEPTH = 1
    root = HeadlessWxInstall(
        headless_wx,
        active=True,
        prev_wx=prev_wx,
        prev_wx_submods=prev_wx_submods,
        preexisting_ui_modules=preexisting_ui_modules,
    )
    _ACTIVE_ROOT_INSTALL = root
    return root


@contextmanager
def headless_wx_scope() -> Iterator[types.ModuleType]:
    """Context manager installing headless ``wx`` and restoring on exit."""
    handle = install_headless_wx()
    try:
        yield handle.wx
    finally:
        handle.restore()
