"""鼠标键盘模拟与全局热键轮询（Windows SendInput / GetAsyncKeyState）。"""
from __future__ import annotations

import ctypes
import threading
import time
from typing import Callable, Optional, Sequence

IS_WINDOWS = __import__("sys").platform == "win32"

VK_CONTROL = 0x11
VK_F9 = 0x78
VK_F12 = 0x7B
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_WHEEL = 0x0800


class InputController:
    def __init__(self, dry_run: bool = False, bounds: tuple[int, int, int, int] | None = None):
        self.dry_run = dry_run
        self.user32 = ctypes.windll.user32 if IS_WINDOWS and not dry_run else None
        self.bounds = bounds  # (x, y, w, h) 游戏窗口，所有鼠标操作都被夹在此范围内

    def set_bounds(self, rect: Sequence[int] | None) -> None:
        if rect and len(rect) == 4 and rect[2] > 0 and rect[3] > 0:
            self.bounds = (int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3]))

    def _clamp(self, x: int, y: int) -> tuple[int, int]:
        if not self.bounds:
            return int(x), int(y)
        bx, by, bw, bh = self.bounds
        # 留 2px 边距，避免点到窗口边框之外
        return (
            max(bx + 2, min(int(x), bx + bw - 3)),
            max(by + 2, min(int(y), by + bh - 3)),
        )

    def move(self, x: int, y: int) -> None:
        if self.user32:
            x, y = self._clamp(x, y)
            self.user32.SetCursorPos(x, y)

    def click(self, x: int, y: int, button: str = "right") -> None:
        if not self.user32:
            return
        x, y = self._clamp(int(x), int(y))
        self.user32.SetCursorPos(x, y)
        time.sleep(0.03)
        down = MOUSEEVENTF_RIGHTDOWN if button == "right" else MOUSEEVENTF_LEFTDOWN
        up = MOUSEEVENTF_RIGHTUP if button == "right" else MOUSEEVENTF_LEFTUP
        self.user32.mouse_event(down, 0, 0, 0, 0)
        time.sleep(0.03)
        self.user32.mouse_event(up, 0, 0, 0, 0)

    def right_click(self, x: int, y: int) -> None:
        self.click(x, y, "right")

    def left_click(self, x: int, y: int) -> None:
        self.click(x, y, "left")

    def press_key(self, vk: int, hold: float = 0.04) -> None:
        if not self.user32:
            return
        self.user32.keybd_event(int(vk), 0, 0, 0)
        try:
            time.sleep(hold)
        finally:
            self.user32.keybd_event(int(vk), 0, 2, 0)

    def scroll(self, x: int, y: int, delta: int) -> None:
        """在焦点列表上滚动滚轮；delta 为 WHEEL_DELTA(120) 的整数倍，负数为向下。"""
        if not self.user32:
            return
        x, y = self._clamp(int(x), int(y))
        self.user32.SetCursorPos(x, y)
        time.sleep(0.03)
        data = int(delta) & 0xFFFFFFFF
        self.user32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, data, 0)


class HotkeyPoller:
    """后台轮询 Ctrl+F12（启停）与 F9（记录当前鼠标位置）。

    相比注册全局热键，轮询实现不依赖隐藏窗口消息循环，冲突更少。
    """

    def __init__(
        self,
        on_toggle: Callable[[], None],
        on_capture_point: Callable[[], None],
        interval: float = 0.05,
    ):
        self.on_toggle = on_toggle
        self.on_capture_point = on_capture_point
        self.interval = interval
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._prev_toggle = False
        self._prev_f9 = False

    @staticmethod
    def _down(vk: int) -> bool:
        if not IS_WINDOWS:
            return False
        return bool(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="hotkeys")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1.0)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                toggle = self._down(VK_CONTROL) and self._down(VK_F12)
                f9 = self._down(VK_F9)
                if toggle and not self._prev_toggle:
                    self.on_toggle()
                if f9 and not self._prev_f9:
                    self.on_capture_point()
                self._prev_toggle, self._prev_f9 = toggle, f9
            except Exception:
                pass  # 热键轮询永不影响主流程
            self._stop.wait(self.interval)
