"""Opt-in notification area action for the native Windows main window.

The owner thread handles every call. Close remains the regular shutdown path.
"""
import ctypes as c
from ctypes import wintypes as w

WM_SYSCOMMAND = 0x0112
WM_TRAY = 0x8000 + 42
TO_TRAY = 0x1D20
RESTORE, EXIT = 1, 2
MF_GRAYED, MF_SEPARATOR = 0x0001, 0x0800
ICON_ID = 1
NIM_ADD, NIM_DELETE, NIM_SETVERSION = 0, 2, 4
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_SHOWTIP = 1, 2, 4, 128
SW_HIDE, SW_SHOW, SW_RESTORE = 0, 5, 9


class NotifyIcon(c.Structure):
    _fields_ = [
        ("cbSize", w.DWORD), ("hWnd", w.HWND), ("uID", w.UINT),
        ("uFlags", w.UINT), ("uCallbackMessage", w.UINT), ("hIcon", w.HICON),
        ("szTip", w.WCHAR * 128), ("dwState", w.DWORD), ("dwStateMask", w.DWORD),
        ("szInfo", w.WCHAR * 256), ("uVersion", w.UINT),
        ("szInfoTitle", w.WCHAR * 64), ("dwInfoFlags", w.DWORD),
        ("guidItem", c.c_byte * 16), ("hBalloonIcon", w.HICON),
    ]


def _bind(lib, name, result, *args):
    fn = getattr(lib, name)
    fn.restype, fn.argtypes = result, args
    return fn


class Windows:
    def __init__(self):
        user = c.WinDLL("user32", use_last_error=True)
        shell = c.WinDLL("shell32", use_last_error=True)
        self.notify = _bind(shell, "Shell_NotifyIconW", w.BOOL, w.DWORD, c.POINTER(NotifyIcon))
        self.menu = _bind(user, "GetSystemMenu", w.HMENU, w.HWND, w.BOOL)
        self.append = _bind(user, "AppendMenuW", w.BOOL, w.HMENU, w.UINT, c.c_size_t, w.LPCWSTR)
        self.popup = _bind(user, "CreatePopupMenu", w.HMENU)
        self.destroy = _bind(user, "DestroyMenu", w.BOOL, w.HMENU)
        self.track = _bind(user, "TrackPopupMenu", w.UINT, w.HMENU, w.UINT,
                           c.c_int, c.c_int, c.c_int, w.HWND, c.c_void_p)
        self.foreground = _bind(user, "SetForegroundWindow", w.BOOL, w.HWND)
        self.show = _bind(user, "ShowWindow", w.BOOL, w.HWND, c.c_int)
        self.iconic = _bind(user, "IsIconic", w.BOOL, w.HWND)
        self.post = _bind(user, "PostMessageW", w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
        self.register = _bind(user, "RegisterWindowMessageW", w.UINT, w.LPCWSTR)
        self.class_icon = _bind(user, "GetClassLongPtrW" if c.sizeof(c.c_void_p) == 8
                                else "GetClassLongW", w.HICON, w.HWND, c.c_int)
        self.default_icon = _bind(user, "LoadIconW", w.HICON, w.HINSTANCE, c.c_void_p)
        self.language = _bind(c.WinDLL("kernel32"), "GetUserDefaultUILanguage", w.WORD)


class Tray:
    def __init__(self, hwnd, api=None, *, status=None):
        self.api = api or Windows()
        self.hwnd = hwnd
        self.hidden = False
        self.in_menu = False
        self.destroyed = False
        self.taskbar_created = self.api.register("TaskbarCreated")
        self.status = status
        self.language = self.api.language() & 1023
        self.labels = {
            4: ("最小化到托盘(&T)", "打开下载器(&O)", "退出下载器(&X)"),
            17: ("トレイに格納(&T)", "ダウンローダーを開く(&O)", "終了(&X)"),
        }.get(self.language, ("Minimize to &tray", "&Open downloader", "E&xit downloader"))
        self.data = NotifyIcon()
        self.data.cbSize = c.sizeof(NotifyIcon)
        self.data.hWnd = hwnd
        self.data.uID = ICON_ID
        self.data.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP | NIF_SHOWTIP
        self.data.uCallbackMessage = WM_TRAY
        # Borrow the class icon, whose lifetime is owned by wv2_native.
        self.data.hIcon = (self.api.class_icon(hwnd, -34) or self.api.class_icon(hwnd, -14)
                           or self.api.default_icon(None, 32512))
        self.data.szTip = "TVD"
        menu = self.api.menu(hwnd, False)
        self.enabled = bool(menu and self.taskbar_created and self.data.hIcon
                            and self.api.append(menu, 0, TO_TRAY, self.labels[0]))

    def _add(self):
        data = c.byref(self.data)
        if not self.api.notify(NIM_ADD, data):
            return False
        self.data.uVersion = 4
        if not self.api.notify(NIM_SETVERSION, data):
            self.api.notify(NIM_DELETE, data)
            return False
        return True

    def detach(self):
        if self.hidden:
            self.hidden = False
            self.api.notify(NIM_DELETE, c.byref(self.data))

    def restore(self):
        if self.destroyed:
            return
        self.detach()
        self.api.show(self.hwnd, SW_RESTORE if self.api.iconic(self.hwnd) else SW_SHOW)
        self.api.foreground(self.hwnd)

    def _status_text(self):
        idle, active, unavailable = {
            4: ("当前无下载任务", "任务 {0} · 处理中 {1} · 已暂停 {2}", "下载状态暂不可用"),
            17: ("実行中のダウンロードなし", "タスク {0} · 処理中 {1} · 一時停止 {2}", "ダウンロード状況を取得できません"),
        }.get(self.language, ("No active downloads", "Tasks {0} · Processing {1} · Paused {2}",
                               "Download status unavailable"))
        try:
            tasks, busy, paused = self.status()
            if not all(type(n) is int and n >= 0 for n in (tasks, busy, paused)):
                return unavailable
            return active.format(tasks, busy, paused) if tasks else idle
        except Exception:
            # Status is optional. Always keep Restore and Exit accessible.
            return unavailable

    def _menu(self, pos):
        if self.in_menu:
            return
        menu = self.api.popup()
        if not menu:
            self.restore()
            return
        self.in_menu = True
        try:
            if self.status is not None and self.api.append(menu, MF_GRAYED, 0, self._status_text()):
                self.api.append(menu, MF_SEPARATOR, 0, None)
            if not (self.api.append(menu, 0, RESTORE, self.labels[1])
                    and self.api.append(menu, 0, EXIT, self.labels[2])):
                self.restore()
                return
            self.api.foreground(self.hwnd)
            command = self.api.track(menu, 0x0102, c.c_short(pos).value,
                                     c.c_short(pos >> 16).value, 0, self.hwnd, None)
            if self.destroyed:
                return
            self.api.post(self.hwnd, 0, 0, 0)
            if command == RESTORE:
                self.restore()
            elif command == EXIT:
                if not self.api.post(self.hwnd, 0x0010, 0, 0):
                    self.restore()
        finally:
            self.in_menu = False
            self.api.destroy(menu)

    def handle(self, msg, wp, lp):
        if self.destroyed or not self.enabled:
            return False
        if msg == WM_SYSCOMMAND and (wp & 0xfff0) == TO_TRAY:
            if not self.hidden and self._add():
                self.hidden = True
                self.api.show(self.hwnd, SW_HIDE)
            return True
        if msg == self.taskbar_created and self.hidden:
            if not self._add():
                self.restore()
            return True
        if msg == WM_TRAY and self.hidden and ((lp >> 16) & 0xffff) == ICON_ID:
            event = lp & 0xffff
            if event in (0x0400, 0x0401, 0x0203):  # NIN_SELECT, KEYSELECT, double click
                self.restore()
            elif event == 0x007B:  # WM_CONTEXTMENU on notification version 4
                self._menu(wp)
            return True
        if msg in (0x0010, 0x0002):  # WM_CLOSE, WM_DESTROY
            self.destroyed = True
            self.detach()
        return False
