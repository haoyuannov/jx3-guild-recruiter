"""屏幕捕获与游戏窗口管理（仅使用 Windows 系统 API 与 Pillow）。"""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from typing import Optional

import numpy as np
from PIL import ImageGrab

IS_WINDOWS = sys.platform == "win32"

# 游戏窗口标题中常见的任意关键词即可命中
DEFAULT_TITLE_KEYWORDS = ("剑网3", "剑叁", "JX3", "无界", "剑侠情缘网络版叁")


def screen_size() -> tuple[int, int]:
    if not IS_WINDOWS:
        return 1920, 1080
    user32 = ctypes.windll.user32
    return int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))


def grab_region(rect: list[int] | tuple[int, ...]) -> np.ndarray:
    """截取区域，返回 BGR ndarray（RapidOCR/OpenCV 常用格式）。"""
    x, y, w, h = (int(v) for v in rect)
    if w <= 0 or h <= 0:
        raise ValueError("截图区域宽高必须大于 0")
    image = ImageGrab.grab(bbox=(x, y, x + w, y + h), all_screens=True)
    return np.asarray(image.convert("RGB"))[:, :, ::-1].copy()


def grab_full_screen() -> np.ndarray:
    w, h = screen_size()
    return grab_region([0, 0, w, h])


def list_game_windows(keywords: Optional[list[str]] = None) -> list[dict]:
    """枚举可见顶层窗口，返回标题包含任一关键词的窗口。"""
    if not IS_WINDOWS:
        return []
    keys = [str(k).lower() for k in (keywords or DEFAULT_TITLE_KEYWORDS) if str(k).strip()]
    user32 = ctypes.windll.user32
    results: list[dict] = []

    class RECT(ctypes.Structure):
        _fields_ = [
            ("left", ctypes.c_long),
            ("top", ctypes.c_long),
            ("right", ctypes.c_long),
            ("bottom", ctypes.c_long),
        ]

    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def callback(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length == 0:
            return True
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        title = buffer.value
        lowered = title.lower()
        if keys and not any(k in lowered for k in keys):
            return True
        # 排除标题里恰好带“剑网3”的浏览器等非游戏窗口
        if any(noise in lowered for noise in ("microsoft edge", "google chrome", "firefox", "bilibili")):
            return True
        if user32.IsIconic(hwnd):
            return True
        r = RECT()
        if user32.GetWindowRect(hwnd, ctypes.byref(r)):
            rect = [int(r.left), int(r.top), int(r.right - r.left), int(r.bottom - r.top)]
            # 过滤最小化/屏外/过小的窗口（例如浏览器标题里也带“剑网3”）
            if rect[0] <= -10000 or rect[1] <= -10000 or rect[2] < 300 or rect[3] < 200:
                return True
            results.append({"hwnd": int(hwnd), "title": title, "rect": rect})
        return True

    user32.EnumWindows(WNDENUMPROC(callback), 0)
    return results


def foreground_hwnd() -> int:
    if not IS_WINDOWS:
        return 0
    return int(ctypes.windll.user32.GetForegroundWindow() or 0)


VK_MENU = 0x12
KEYEVENTF_KEYUP = 0x0002


def release_modifiers() -> None:
    """兜底释放 Alt 键，避免任何异常路径导致系统认为 Alt 一直被按住。"""
    if not IS_WINDOWS:
        return
    try:
        ctypes.windll.user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
    except Exception:
        pass


def focus_game_window(hwnd: int) -> bool:
    """把游戏窗口置前；任何路径都保证 Alt 键被松开。"""
    if not IS_WINDOWS or not hwnd:
        return False
    user32 = ctypes.windll.user32
    try:
        # 已经是前台时不要重复置前：Alt 键技巧在部分系统上反而会把焦点切走
        if int(user32.GetForegroundWindow() or 0) == int(hwnd):
            return True
        user32.ShowWindow(ctypes.c_void_p(hwnd), 9)  # SW_RESTORE
        user32.SetForegroundWindow(ctypes.c_void_p(hwnd))
        if int(user32.GetForegroundWindow() or 0) == int(hwnd):
            return True

        # 系统前台锁定时，用 Alt 轻按一下再置前；必须在 finally 中松开
        user32.keybd_event(VK_MENU, 0, 0, 0)
        try:
            user32.SetForegroundWindow(ctypes.c_void_p(hwnd))
            user32.BringWindowToTop(ctypes.c_void_p(hwnd))
        finally:
            user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
        return int(user32.GetForegroundWindow() or 0) == int(hwnd)
    except Exception:
        return False
    finally:
        # 兜底：即使上面抛异常/提前返回，也再发一次 Alt 松开
        release_modifiers()


def cursor_pos() -> tuple[int, int]:
    if not IS_WINDOWS:
        return 0, 0
    point = wintypes.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(point))
    return int(point.x), int(point.y)
