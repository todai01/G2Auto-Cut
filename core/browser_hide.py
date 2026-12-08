"""Окна Chrome / Edge, которые открывает Playwright (сервисы синтеза и переменных), — без значка в панели задач.

Браузер запускается «с окном» (не headless) и стоит за краем экрана; в панели задач от него оставалась кнопка.
Окну даётся уникальный заголовок, по нему оно находится и получает стиль «окно-инструмент» (WS_EX_TOOLWINDOW):
кнопка в панели задач и Alt+Tab пропадает, само окно и страница работают как раньше. Только Windows."""
import os
import sys
import time


def hide_browser_taskbar(page, tag):
    if sys.platform != 'win32' or os.environ.get('GVOX_VARSVC_SHOW'):
        return False
    try:
        page.evaluate("t => { document.title = t; }", tag)
    except Exception:
        return False
    try:
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        found = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def cb(hwnd, _lp):
            n = u.GetWindowTextLengthW(hwnd)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                u.GetWindowTextW(hwnd, buf, n + 1)
                if buf.value.startswith(tag):
                    found.append(hwnd)
            return True
        for _ in range(20):                                 # Chrome меняет заголовок окна не сразу
            found.clear()
            u.EnumWindows(cb, 0)
            if found:
                break
            time.sleep(0.1)
        get = getattr(u, 'GetWindowLongPtrW', None) or u.GetWindowLongW
        setw = getattr(u, 'SetWindowLongPtrW', None) or u.SetWindowLongW
        get.argtypes, get.restype = [wintypes.HWND, ctypes.c_int], ctypes.c_ssize_t
        setw.argtypes, setw.restype = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t], ctypes.c_ssize_t
        GWL_EXSTYLE, WS_EX_TOOLWINDOW, WS_EX_APPWINDOW = -20, 0x00000080, 0x00040000
        for hwnd in found:
            style = get(hwnd, GWL_EXSTYLE)
            new = (style | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW
            if new == style:
                continue
            u.ShowWindow(hwnd, 0)                           # SW_HIDE: стиль для панели задач применяется при следующем показе
            setw(hwnd, GWL_EXSTYLE, new)
            u.ShowWindow(hwnd, 4)                           # SW_SHOWNOACTIVATE — окно остаётся (за краем экрана), фокус не отбирает
        return bool(found)
    except Exception:
        return False
