"""Windows-specific overlay helpers: click-through & global hotkeys."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import sys

from PySide6.QtCore import QAbstractNativeEventFilter, QCoreApplication, QObject, Signal


GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020
WS_EX_LAYERED = 0x00080000
HWND_TOPMOST = -1
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020

WM_HOTKEY = 0x0312
MOD_NOREPEAT = 0x4000
VK_F7 = 0x76
VK_F8 = 0x77
VK_F9 = 0x78
HOTKEY_TOGGLE_VISIBILITY = 1
HOTKEY_TOGGLE_CLICK_THROUGH = 2
HOTKEY_READ_WIND_NOW = 3


def _is_win32_active() -> bool:
    if sys.platform != "win32":
        return False
    if os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen":
        return False
    return True


def _get_user32():
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    # Configure 64-bit safe WindowLongPtr signatures
    if ctypes.sizeof(ctypes.c_void_p) == 8:
        get_long = user32.GetWindowLongPtrW
        set_long = user32.SetWindowLongPtrW
    else:
        get_long = user32.GetWindowLongW
        set_long = user32.SetWindowLongW
    get_long.argtypes = [wintypes.HWND, ctypes.c_int]
    get_long.restype = ctypes.c_ssize_t
    set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    set_long.restype = ctypes.c_ssize_t
    user32.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    user32.SetWindowPos.restype = wintypes.BOOL
    user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
    user32.RegisterHotKey.restype = wintypes.BOOL
    user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.UnregisterHotKey.restype = wintypes.BOOL
    return user32, get_long, set_long


def set_click_through(hwnd: int, enabled: bool) -> bool:
    """Toggle WS_EX_TRANSPARENT on a top-level Windows HWND."""
    if not _is_win32_active() or not hwnd:
        return False
    try:
        user32, get_long, set_long = _get_user32()
        handle = wintypes.HWND(int(hwnd))
        ex_style = int(get_long(handle, GWL_EXSTYLE))
        ex_style |= WS_EX_LAYERED
        if enabled:
            ex_style |= WS_EX_TRANSPARENT
        else:
            ex_style &= ~WS_EX_TRANSPARENT
        set_long(handle, GWL_EXSTYLE, ex_style)
        user32.SetWindowPos(
            handle,
            wintypes.HWND(HWND_TOPMOST),
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED,
        )
        return True
    except Exception:
        return False


class _NativeHotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, on_hotkey) -> None:
        super().__init__()
        self._on_hotkey = on_hotkey

    def nativeEventFilter(self, event_type, message):
        if event_type not in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            return False, 0
        try:
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY:
                self._on_hotkey(int(msg.wParam))
        except Exception:
            pass
        return False, 0


class WinHotkeyManager(QObject):
    """Registers global F7/F8/F9 hotkeys via Win32 RegisterHotKey (no keyboard hook)."""

    toggle_visibility = Signal()
    toggle_click_through = Signal()
    read_wind_now = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._registered_ids: list[int] = []
        self._filter: _NativeHotkeyFilter | None = None
        self.status: dict[str, bool] = {"F7": False, "F8": False, "F9": False}

    def register_defaults(self) -> dict[str, bool]:
        if not _is_win32_active():
            return dict(self.status)
        self.unregister_all()
        try:
            user32, _, _ = _get_user32()
            self._filter = _NativeHotkeyFilter(self._dispatch)
            app = QCoreApplication.instance()
            if app is not None:
                app.installNativeEventFilter(self._filter)

            if user32.RegisterHotKey(None, HOTKEY_TOGGLE_VISIBILITY, MOD_NOREPEAT, VK_F8):
                self._registered_ids.append(HOTKEY_TOGGLE_VISIBILITY)
                self.status["F8"] = True
            else:
                self.status["F8"] = False

            if user32.RegisterHotKey(None, HOTKEY_TOGGLE_CLICK_THROUGH, MOD_NOREPEAT, VK_F9):
                self._registered_ids.append(HOTKEY_TOGGLE_CLICK_THROUGH)
                self.status["F9"] = True
            else:
                self.status["F9"] = False

            if user32.RegisterHotKey(None, HOTKEY_READ_WIND_NOW, MOD_NOREPEAT, VK_F7):
                self._registered_ids.append(HOTKEY_READ_WIND_NOW)
                self.status["F7"] = True
            else:
                self.status["F7"] = False
        except Exception:
            self.status = {"F7": False, "F8": False, "F9": False}
        return dict(self.status)

    def _dispatch(self, hotkey_id: int) -> None:
        if hotkey_id == HOTKEY_TOGGLE_VISIBILITY:
            self.toggle_visibility.emit()
        elif hotkey_id == HOTKEY_TOGGLE_CLICK_THROUGH:
            self.toggle_click_through.emit()
        elif hotkey_id == HOTKEY_READ_WIND_NOW:
            self.read_wind_now.emit()

    def unregister_all(self) -> None:
        if _is_win32_active():
            try:
                user32, _, _ = _get_user32()
                for hid in self._registered_ids:
                    user32.UnregisterHotKey(None, hid)
            except Exception:
                pass
        self._registered_ids.clear()
        if self._filter is not None:
            app = QCoreApplication.instance()
            if app is not None:
                app.removeNativeEventFilter(self._filter)
            self._filter = None
        self.status = {"F7": False, "F8": False, "F9": False}
