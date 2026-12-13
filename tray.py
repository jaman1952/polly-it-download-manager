"""Native Windows System Tray icon and context menu using ctypes (zero external dependencies)."""

from __future__ import annotations

import sys
import threading
from pathlib import Path
from typing import Callable

from app_config import APP_NAME, BASE_DIR, RESOURCE_DIR


class SystemTrayIcon:
    """IDM-style Windows System Tray icon with double-click restore & right-click menu."""

    def __init__(
        self,
        tooltip: str,
        on_show: Callable[[], None],
        on_add_url: Callable[[], None],
        on_pause_all: Callable[[], None],
        on_start_queue: Callable[[], None],
        on_stop_queue: Callable[[], None],
        on_drop_basket: Callable[[], None],
        on_speed_limiter: Callable[[], None],
        on_options: Callable[[], None],
        on_exit: Callable[[], None],
        on_check_updates: Callable[[], None] | None = None,
    ) -> None:
        self.tooltip = tooltip[:120]
        self.on_show = on_show
        self.on_add_url = on_add_url
        self.on_pause_all = on_pause_all
        self.on_start_queue = on_start_queue
        self.on_stop_queue = on_stop_queue
        self.on_drop_basket = on_drop_basket
        self.on_speed_limiter = on_speed_limiter
        self.on_options = on_options
        self.on_exit = on_exit
        self.on_check_updates = on_check_updates
        self._thread: threading.Thread | None = None
        self._hwnd = 0
        self._hicon = 0
        self._running = False
        self._nid_cls = None

    def start(self) -> None:
        if sys.platform != "win32" or self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._run_win32, daemon=True)
        self._thread.start()

    def set_tooltip(self, text: str) -> None:
        self.tooltip = text[:120]
        if sys.platform != "win32" or not self._hwnd or not self._nid_cls:
            return
        try:
            import ctypes

            nid = self._nid_cls()
            nid.cbSize = ctypes.sizeof(self._nid_cls)
            nid.hWnd = self._hwnd
            nid.uID = 1
            nid.uFlags = 0x00000004  # NIF_TIP
            nid.szTip = self.tooltip
            ctypes.windll.shell32.Shell_NotifyIconW(0x00000001, ctypes.byref(nid))  # NIM_MODIFY
        except Exception:
            pass

    def show_notification(self, title: str, message: str) -> None:
        if sys.platform != "win32" or not self._hwnd or not self._nid_cls:
            return
        try:
            import ctypes

            nid = self._nid_cls()
            nid.cbSize = ctypes.sizeof(self._nid_cls)
            nid.hWnd = self._hwnd
            nid.uID = 1
            nid.uFlags = 0x00000010  # NIF_INFO
            nid.szInfoTitle = title[:60]
            nid.szInfo = message[:240]
            nid.dwInfoFlags = 0x00000001  # NIIF_INFO
            ctypes.windll.shell32.Shell_NotifyIconW(0x00000001, ctypes.byref(nid))  # NIM_MODIFY
        except Exception:
            pass

    def stop(self) -> None:
        self._running = False
        if sys.platform == "win32" and self._hwnd:
            try:
                import ctypes

                WM_CLOSE = 0x0010
                ctypes.windll.user32.PostMessageW(self._hwnd, WM_CLOSE, 0, 0)
            except Exception:
                pass

    def _find_ico_path(self) -> str:
        for root in (BASE_DIR, RESOURCE_DIR):
            cand = root / "app_icon.ico"
            if cand.is_file():
                return str(cand)
        return ""

    def _run_win32(self) -> None:
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            shell32 = ctypes.windll.shell32
            kernel32 = ctypes.windll.kernel32

            LRESULT = ctypes.c_longlong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_long
            user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            user32.DefWindowProcW.restype = LRESULT
            user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            user32.PostMessageW.restype = wintypes.BOOL
            user32.CreateWindowExW.argtypes = [
                wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
            ]
            user32.CreateWindowExW.restype = wintypes.HWND
            user32.LoadImageW.argtypes = [
                wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT
            ]
            user32.LoadImageW.restype = wintypes.HANDLE
            user32.LoadIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPVOID]
            user32.LoadIconW.restype = wintypes.HICON
            user32.SetForegroundWindow.argtypes = [wintypes.HWND]
            user32.TrackPopupMenu.argtypes = [
                wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.LPVOID
            ]
            user32.CreatePopupMenu.restype = wintypes.HMENU
            user32.DestroyMenu.argtypes = [wintypes.HMENU]
            user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.WPARAM, wintypes.LPCWSTR]
            kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
            kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE

            WM_USER = 0x0400
            WM_TRAY = WM_USER + 20
            WM_DESTROY = 0x0002
            WM_COMMAND = 0x0111
            WM_LBUTTONDBLCLK = 0x0203
            WM_RBUTTONUP = 0x0205

            NIM_ADD = 0x00000000
            NIM_DELETE = 0x00000002
            NIF_MESSAGE = 0x00000001
            NIF_ICON = 0x00000002
            NIF_TIP = 0x00000004

            IMAGE_ICON = 1
            LR_LOADFROMFILE = 0x00000010
            LR_DEFAULTSIZE = 0x00000040
            IDI_APPLICATION = 32512

            MF_STRING = 0x00000000
            MF_SEPARATOR = 0x00000800
            TPM_LEFTALIGN = 0x0000
            TPM_RETURNCMD = 0x0100
            TPM_NONOTIFY = 0x0080

            WNDPROC = ctypes.WINFUNCTYPE(
                ctypes.c_longlong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_long,
                wintypes.HWND,
                wintypes.UINT,
                wintypes.WPARAM,
                wintypes.LPARAM,
            )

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
                    ("szTip", wintypes.WCHAR * 128),
                    ("dwState", wintypes.DWORD),
                    ("dwStateMask", wintypes.DWORD),
                    ("szInfo", wintypes.WCHAR * 256),
                    ("uTimeoutOrVersion", wintypes.UINT),
                    ("szInfoTitle", wintypes.WCHAR * 64),
                    ("dwInfoFlags", wintypes.DWORD),
                ]

            actions = {
                1001: self.on_show,
                1002: self.on_add_url,
                1003: self.on_pause_all,
                1004: self.on_start_queue,
                1005: self.on_stop_queue,
                1006: self.on_drop_basket,
                1007: self.on_speed_limiter,
                1008: self.on_options,
                1009: self.on_exit,
                1010: self.on_check_updates,
            }

            def show_menu(hwnd) -> None:
                hmenu = user32.CreatePopupMenu()
                user32.AppendMenuW(hmenu, MF_STRING, 1001, f"Show {APP_NAME}")
                user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
                user32.AppendMenuW(hmenu, MF_STRING, 1002, "Add new download...")
                user32.AppendMenuW(hmenu, MF_STRING, 1003, "Pause all downloads")
                user32.AppendMenuW(hmenu, MF_STRING, 1004, "Start main queue")
                user32.AppendMenuW(hmenu, MF_STRING, 1005, "Stop queue")
                user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
                user32.AppendMenuW(hmenu, MF_STRING, 1006, "Show / Hide Drop Basket")
                user32.AppendMenuW(hmenu, MF_STRING, 1007, "Speed Limiter...")
                user32.AppendMenuW(hmenu, MF_STRING, 1008, "Options...")
                if self.on_check_updates:
                    user32.AppendMenuW(hmenu, MF_STRING, 1010, "Check for Updates...")
                user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
                user32.AppendMenuW(hmenu, MF_STRING, 1009, "Exit")

                pt = wintypes.POINT()
                user32.GetCursorPos(ctypes.byref(pt))
                user32.SetForegroundWindow(hwnd)
                cmd = user32.TrackPopupMenu(
                    hmenu, TPM_LEFTALIGN | TPM_RETURNCMD | TPM_NONOTIFY, pt.x, pt.y, 0, hwnd, None
                )
                user32.DestroyMenu(hmenu)
                if cmd in actions and actions[cmd]:
                    actions[cmd]()

            def wnd_proc(hwnd, msg, wparam, lparam):
                if msg == WM_TRAY:
                    if lparam == WM_LBUTTONDBLCLK:
                        self.on_show()
                    elif lparam == WM_RBUTTONUP:
                        show_menu(hwnd)
                    return 0
                if msg == WM_COMMAND:
                    cmd = wparam & 0xFFFF
                    if cmd in actions:
                        actions[cmd]()
                    return 0
                if msg == WM_DESTROY:
                    user32.PostQuitMessage(0)
                    return 0
                return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

            proc_cb = WNDPROC(wnd_proc)
            hinst = kernel32.GetModuleHandleW(None)
            cls_name = "PollyITTrayWindowClass"

            wc = WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
            wc.lpfnWndProc = proc_cb
            wc.hInstance = hinst
            wc.lpszClassName = cls_name
            user32.RegisterClassExW(ctypes.byref(wc))

            hwnd = user32.CreateWindowExW(
                0, cls_name, APP_NAME, 0, 0, 0, 0, 0, None, None, hinst, None
            )
            self._hwnd = hwnd

            ico_path = self._find_ico_path()
            hicon = 0
            if ico_path:
                hicon = user32.LoadImageW(None, ico_path, IMAGE_ICON, 16, 16, LR_LOADFROMFILE | LR_DEFAULTSIZE)
            if not hicon:
                hicon = user32.LoadIconW(None, IDI_APPLICATION)

            nid = NOTIFYICONDATAW()
            self._nid_cls = NOTIFYICONDATAW
            self._hicon = hicon
            nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
            nid.hWnd = hwnd
            nid.uID = 1
            nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
            nid.uCallbackMessage = WM_TRAY
            nid.hIcon = hicon
            nid.szTip = self.tooltip
            shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))

            msg = wintypes.MSG()
            while self._running and user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))

            shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
        except Exception:
            self._running = False
