"""Layer 3: Pure-stdlib Windows system tray guard for SynapseVault (zero third-party deps).

Uses Win32 user32/shell32/kernel32 via ctypes to host a lightweight single-instance
notification-area icon with:
- Left-click: open Web Console in default browser
- Right-click menu: live status header, Open Console, Pause/Resume Injection,
  Start/Restart Daemon, and Quit Completely (gracefully shuts down daemon + tray).
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import hashlib
import os
from pathlib import Path
import threading
import time
from typing import Any, Callable

if os.name == "nt":
    LRESULT = ctypes.c_ssize_t
    WPARAM = ctypes.c_size_t
    LPARAM = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, WPARAM, LPARAM)

    WM_NULL = 0x0000
    WM_DESTROY = 0x0002
    WM_CLOSE = 0x0010
    WM_LBUTTONUP = 0x0202
    WM_LBUTTONDBLCLK = 0x0203
    WM_RBUTTONUP = 0x0205
    WM_CONTEXTMENU = 0x007B
    WM_APP = 0x8000
    WM_TRAYICON = WM_APP + 20

    NIM_ADD = 0x00000000
    NIM_MODIFY = 0x00000001
    NIM_DELETE = 0x00000002
    NIF_MESSAGE = 0x00000001
    NIF_ICON = 0x00000002
    NIF_TIP = 0x00000004

    MF_STRING = 0x00000000
    MF_GRAYED = 0x00000001
    MF_SEPARATOR = 0x00000800
    TPM_LEFTALIGN = 0x0000
    TPM_RIGHTBUTTON = 0x0002
    TPM_BOTTOMALIGN = 0x0020
    TPM_RETURNCMD = 0x0100

    IMAGE_ICON = 1
    LR_LOADFROMFILE = 0x0010
    LR_DEFAULTSIZE = 0x0040
    IDI_APPLICATION = 32512
    ERROR_ALREADY_EXISTS = 183
    SYNCHRONIZE = 0x00100000

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.UINT),
            ("style", wintypes.UINT),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
            ("hIconSm", wintypes.HICON),
        ]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("hWnd", wintypes.HWND),
            ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT),
            ("uCallbackMessage", wintypes.UINT),
            ("hIcon", wintypes.HICON),
            ("szTip", ctypes.c_wchar * 128),
            ("dwState", wintypes.DWORD),
            ("dwStateMask", wintypes.DWORD),
            ("szInfo", ctypes.c_wchar * 256),
            ("uVersion", wintypes.UINT),
            ("szInfoTitle", ctypes.c_wchar * 64),
            ("dwInfoFlags", wintypes.DWORD),
            ("guidItem", ctypes.c_byte * 16),
            ("hBalloonIcon", wintypes.HICON),
        ]

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _shell32 = ctypes.WinDLL("shell32", use_last_error=True)

    _kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    _kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    _kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    _kernel32.CreateMutexW.restype = wintypes.HANDLE
    _kernel32.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    _kernel32.OpenMutexW.restype = wintypes.HANDLE
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL

    _user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
    _user32.RegisterClassExW.restype = wintypes.ATOM
    _user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
    _user32.UnregisterClassW.restype = wintypes.BOOL
    _user32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
    ]
    _user32.CreateWindowExW.restype = wintypes.HWND
    _user32.DestroyWindow.argtypes = [wintypes.HWND]
    _user32.DestroyWindow.restype = wintypes.BOOL
    _user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
    _user32.DefWindowProcW.restype = LRESULT
    _user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    _user32.GetMessageW.restype = wintypes.BOOL
    _user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    _user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    _user32.PostQuitMessage.argtypes = [ctypes.c_int]
    _user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
    _user32.PostMessageW.restype = wintypes.BOOL
    _user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
    _user32.RegisterWindowMessageW.restype = wintypes.UINT
    _user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
    _user32.LoadImageW.restype = wintypes.HANDLE
    _user32.LoadIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR]
    _user32.LoadIconW.restype = wintypes.HICON
    _user32.DestroyIcon.argtypes = [wintypes.HICON]
    _user32.DestroyIcon.restype = wintypes.BOOL
    _user32.CreatePopupMenu.argtypes = []
    _user32.CreatePopupMenu.restype = wintypes.HMENU
    _user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
    _user32.AppendMenuW.restype = wintypes.BOOL
    _user32.SetMenuDefaultItem.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.UINT]
    _user32.SetMenuDefaultItem.restype = wintypes.BOOL
    _user32.DestroyMenu.argtypes = [wintypes.HMENU]
    _user32.DestroyMenu.restype = wintypes.BOOL
    _user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    _user32.GetCursorPos.restype = wintypes.BOOL
    _user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    _user32.SetForegroundWindow.restype = wintypes.BOOL
    _user32.TrackPopupMenu.argtypes = [
        wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, wintypes.HWND, wintypes.LPVOID,
    ]
    _user32.TrackPopupMenu.restype = wintypes.BOOL
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, LPARAM)
    _user32.EnumWindows.argtypes = [WNDENUMPROC, LPARAM]
    _user32.EnumWindows.restype = wintypes.BOOL
    _user32.IsWindowVisible.argtypes = [wintypes.HWND]
    _user32.IsWindowVisible.restype = wintypes.BOOL
    _user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    _user32.GetWindowTextLengthW.restype = ctypes.c_int
    _user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetWindowTextW.restype = ctypes.c_int
    _user32.IsIconic.argtypes = [wintypes.HWND]
    _user32.IsIconic.restype = wintypes.BOOL
    _user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.ShowWindow.restype = wintypes.BOOL
    SW_RESTORE = 9
    _shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
    _shell32.Shell_NotifyIconW.restype = wintypes.BOOL


ID_STATUS = 1000
ID_OPEN = 1001
ID_TOGGLE_PAUSE = 1002
ID_RESTART = 1003
ID_QUIT = 1009


def tray_mutex_name(data_dir: Path) -> str:
    digest = hashlib.sha256(str(data_dir.expanduser().resolve()).lower().encode("utf-8")).hexdigest()[:16]
    return f"Local\\SynapseVaultTray_{digest}"


def is_tray_running(data_dir: Path) -> bool:
    if os.name != "nt":
        return False
    handle = _kernel32.OpenMutexW(SYNCHRONIZE, False, tray_mutex_name(data_dir))
    if handle:
        _kernel32.CloseHandle(handle)
        return True
    return False


def focus_existing_console_window(title_prefix: str = "SynapseVault ·") -> bool:
    """If a visible SynapseVault console window is already open on Windows, restore & focus it."""
    if os.name != "nt":
        return False
    matched: list[Any] = []

    def _cb(hwnd: Any, _lparam: int) -> bool:
        if not _user32.IsWindowVisible(hwnd):
            return True
        n = _user32.GetWindowTextLengthW(hwnd)
        if n <= 0 or n > 256:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        _user32.GetWindowTextW(hwnd, buf, n + 1)
        title = buf.value
        if title.startswith(title_prefix):
            matched.append(hwnd)
            return False
        return True

    cb = WNDENUMPROC(_cb)
    _user32.EnumWindows(cb, 0)
    if not matched:
        return False
    hwnd = matched[0]
    if _user32.IsIconic(hwnd):
        _user32.ShowWindow(hwnd, SW_RESTORE)
    _user32.SetForegroundWindow(hwnd)
    return True


class WindowsTrayGuard:
    """Single-instance Windows system tray companion for SynapseVault."""

    def __init__(
        self,
        *,
        data_dir: Path,
        icon_path: Path | None,
        get_status: Callable[[], dict[str, Any]],
        on_open: Callable[[], None],
        on_toggle_pause: Callable[[bool], None],
        on_restart_or_start: Callable[[bool], None],
        on_quit_all: Callable[[], None],
        poll_interval_s: float = 15.0,
    ) -> None:
        if os.name != "nt":
            raise RuntimeError("WindowsTrayGuard is only supported on Windows")
        self.data_dir = data_dir.expanduser().resolve()
        self.icon_path = icon_path
        self._get_status = get_status
        self._on_open = on_open
        self._on_toggle_pause = on_toggle_pause
        self._on_restart_or_start = on_restart_or_start
        self._on_quit_all = on_quit_all
        self._poll_interval_s = max(5.0, float(poll_interval_s))

        self._mutex: Any = None
        self._hwnd: Any = None
        self._hicon: Any = None
        self._custom_icon = False
        self._class_name = f"SynapseVaultTrayWnd_{os.getpid()}"
        self._taskbar_created_msg = _user32.RegisterWindowMessageW("TaskbarCreated")
        self._stop_evt = threading.Event()
        self._last_click_ts = 0.0
        self._quitting = False
        self._status: dict[str, Any] = {"running": False, "paused": False, "rss_mb": None, "version": ""}
        self._status_lock = threading.Lock()
        self._wndproc = WNDPROC(self._handle_message)

    def _load_icon(self) -> tuple[Any, bool]:
        if self.icon_path and self.icon_path.is_file():
            hicon = _user32.LoadImageW(None, str(self.icon_path), IMAGE_ICON, 0, 0, LR_LOADFROMFILE | LR_DEFAULTSIZE)
            if hicon:
                return hicon, True
        return _user32.LoadIconW(None, ctypes.cast(IDI_APPLICATION, wintypes.LPCWSTR)), False

    def _format_tooltip(self, st: dict[str, Any]) -> str:
        if not st.get("running"):
            return "SynapseVault · 已停止（左键打开 / 右键菜单）"
        rss = st.get("rss_mb")
        rss_txt = f" · {rss} MB" if rss is not None else ""
        if st.get("paused"):
            return f"SynapseVault · 已暂停注入{rss_txt}"
        return f"SynapseVault · 运行中{rss_txt}"

    def _notify_icon(self, action: int, tooltip: str | None = None) -> bool:
        if not self._hwnd:
            return False
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = self._hicon
        tip = tooltip if tooltip is not None else self._format_tooltip(self._snapshot_status())
        nid.szTip = tip[:127]
        return bool(_shell32.Shell_NotifyIconW(action, ctypes.byref(nid)))

    def _snapshot_status(self) -> dict[str, Any]:
        with self._status_lock:
            return dict(self._status)

    def _refresh_status(self) -> dict[str, Any]:
        try:
            fresh = self._get_status() or {}
        except Exception:
            fresh = {"running": False, "paused": False, "rss_mb": None, "version": ""}
        with self._status_lock:
            self._status = dict(fresh)
        if self._hwnd and not self._stop_evt.is_set():
            self._notify_icon(NIM_MODIFY, self._format_tooltip(fresh))
        return fresh

    def _poll_loop(self) -> None:
        self._refresh_status()
        while not self._stop_evt.wait(self._poll_interval_s):
            self._refresh_status()

    def _run_async(self, fn: Callable[[], None], *, refresh_after: bool = True) -> None:
        def _worker() -> None:
            try:
                fn()
            finally:
                if refresh_after and not self._stop_evt.is_set():
                    time.sleep(0.5)
                    self._refresh_status()

        threading.Thread(target=_worker, daemon=True).start()

    def _show_menu(self) -> None:
        st = self._refresh_status()
        running = bool(st.get("running"))
        paused = bool(st.get("paused"))
        rss = st.get("rss_mb")
        ver = st.get("version") or ""
        header = (
            f"SynapseVault {('v' + ver) if ver else ''} · "
            + ("已暂停注入" if (running and paused) else ("运行中" if running else "已停止"))
            + (f" ({rss} MB)" if (running and rss is not None) else "")
        )

        hmenu = _user32.CreatePopupMenu()
        if not hmenu:
            return
        try:
            _user32.AppendMenuW(hmenu, MF_STRING | MF_GRAYED, ID_STATUS, header)
            _user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
            _user32.AppendMenuW(hmenu, MF_STRING, ID_OPEN, "打开记忆库面板 (Open Console)")
            _user32.SetMenuDefaultItem(hmenu, ID_OPEN, 0)
            pause_label = "恢复记忆注入 (Resume Injection)" if paused else "暂停记忆注入 (Pause Injection)"
            _user32.AppendMenuW(hmenu, MF_STRING | (0 if running else MF_GRAYED), ID_TOGGLE_PAUSE, pause_label)
            restart_label = "重启守护进程 (Restart Daemon)" if running else "启动守护进程 (Start Daemon)"
            _user32.AppendMenuW(hmenu, MF_STRING, ID_RESTART, restart_label)
            _user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
            _user32.AppendMenuW(hmenu, MF_STRING, ID_QUIT, "彻底关闭记忆库 (Quit Completely)")

            pt = wintypes.POINT()
            _user32.GetCursorPos(ctypes.byref(pt))
            _user32.SetForegroundWindow(self._hwnd)
            cmd = _user32.TrackPopupMenu(
                hmenu,
                TPM_LEFTALIGN | TPM_BOTTOMALIGN | TPM_RETURNCMD | TPM_RIGHTBUTTON,
                pt.x,
                pt.y,
                0,
                self._hwnd,
                None,
            )
            _user32.PostMessageW(self._hwnd, WM_NULL, 0, 0)
        finally:
            _user32.DestroyMenu(hmenu)

        if cmd == ID_OPEN:
            self._run_async(self._on_open, refresh_after=False)
        elif cmd == ID_TOGGLE_PAUSE and running:
            self._run_async(lambda: self._on_toggle_pause(not paused))
        elif cmd == ID_RESTART:
            self._run_async(lambda: self._on_restart_or_start(running))
        elif cmd == ID_QUIT and not self._quitting:
            self._quitting = True
            self._stop_evt.set()

            def _do_quit() -> None:
                try:
                    self._on_quit_all()
                finally:
                    if self._hwnd:
                        _user32.PostMessageW(self._hwnd, WM_CLOSE, 0, 0)

            threading.Thread(target=_do_quit, daemon=True).start()

    def _handle_message(self, hwnd: Any, msg: int, wparam: int, lparam: int) -> int:
        if msg == self._taskbar_created_msg and self._taskbar_created_msg:
            self._notify_icon(NIM_ADD)
            return 0
        if msg == WM_TRAYICON:
            evt = lparam & 0xFFFF
            if evt in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                now = time.monotonic()
                if now - self._last_click_ts >= 0.9:
                    self._last_click_ts = now
                    self._run_async(self._on_open, refresh_after=False)
                return 0
            if evt in (WM_RBUTTONUP, WM_CONTEXTMENU):
                self._show_menu()
                return 0
        elif msg == WM_CLOSE:
            self._stop_evt.set()
            self._notify_icon(NIM_DELETE)
            _user32.DestroyWindow(hwnd)
            return 0
        elif msg == WM_DESTROY:
            self._stop_evt.set()
            self._notify_icon(NIM_DELETE)
            _user32.PostQuitMessage(0)
            return 0
        return _user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def run(self) -> int:
        mutex_name = tray_mutex_name(self.data_dir)
        self._mutex = _kernel32.CreateMutexW(None, False, mutex_name)
        if not self._mutex:
            return 1
        if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
            _kernel32.CloseHandle(self._mutex)
            self._mutex = None
            return 0

        hinst = _kernel32.GetModuleHandleW(None)
        self._hicon, self._custom_icon = self._load_icon()
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = hinst
        wc.hIcon = self._hicon
        wc.lpszClassName = self._class_name
        atom = _user32.RegisterClassExW(ctypes.byref(wc))
        if not atom:
            _kernel32.CloseHandle(self._mutex)
            self._mutex = None
            return 1

        try:
            self._hwnd = _user32.CreateWindowExW(
                0, self._class_name, "SynapseVault Tray", 0,
                0, 0, 0, 0, None, None, hinst, None,
            )
            if not self._hwnd:
                return 1
            self._notify_icon(NIM_ADD)
            threading.Thread(target=self._poll_loop, daemon=True).start()
            msg = wintypes.MSG()
            while _user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                _user32.TranslateMessage(ctypes.byref(msg))
                _user32.DispatchMessageW(ctypes.byref(msg))
            return 0
        finally:
            self._stop_evt.set()
            if self._hwnd:
                self._notify_icon(NIM_DELETE)
                self._hwnd = None
            if self._custom_icon and self._hicon:
                _user32.DestroyIcon(self._hicon)
                self._hicon = None
            _user32.UnregisterClassW(self._class_name, hinst)
            if self._mutex:
                _kernel32.CloseHandle(self._mutex)
                self._mutex = None
