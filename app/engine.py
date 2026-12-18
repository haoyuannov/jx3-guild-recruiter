"""焦点列表邀请入帮引擎。

固定流程（不识别任何人名文本）：
1. 左键点击“焦点列表第一个名字”的固定坐标；
2. 等待右下角角色详情出现并 OCR；
3. 无帮会且非浩气盟 → 右键该坐标 → 移到【邀请】 → 移到二级菜单【邀请入帮】并点击；
4. 无法判断或定位失败 → 跳过并提示；
5. 每处理完一个角色，在名字位置滚动滚轮，让下一个名字上移到第一格。
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any, Callable, Optional

import numpy as np

from . import capture, vision
from .config import DATA_DIR, Settings
from .inputctl import InputController
from .logger import AppLogger
from .ocr import OCRBackend
from .records import InviteCounter


@dataclass
class Stats:
    processed: int = 0
    invited: int = 0
    skipped: int = 0
    errors: int = 0


class RecruitEngine:
    def __init__(
        self,
        settings: Settings,
        logger: AppLogger,
        ocr: OCRBackend,
        callbacks: Optional[dict[str, Callable[..., Any]]] = None,
        input_ctl: Optional[InputController] = None,
        counter: Optional[InviteCounter] = None,
    ):
        self.settings = settings
        self.log = logger
        self.ocr = ocr
        self.input = input_ctl or InputController()
        self.callbacks = callbacks or {}
        self.counter = counter or InviteCounter()
        self.stats = Stats()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_invited_name = ""
        self._since_rollback = 0     # 上次回滚后已处理的角色数
        self._down_steps = 0         # 上次回滚后已向下滚动的轮数

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def emit(self, name: str, *args: Any) -> None:
        fn = self.callbacks.get(name)
        if not fn:
            return
        try:
            fn(*args)
        except Exception as exc:
            self.log.debug(f"回调 {name} 异常：{exc}")

    # ---------- 生命周期 ----------
    def start(self) -> None:
        if self.running:
            return
        errors = self.settings.validate()
        if errors:
            raise ValueError("；".join(errors))
        if not self.ocr.available:
            raise RuntimeError("OCR 后端不可用，请重新安装依赖或切换 OCR 后端")
        self._resolve_game_window()
        capture.release_modifiers()
        self._last_invited_name = ""
        self._since_rollback = 0
        self._down_steps = 0
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="focus-recruit")
        self._thread.start()
        self.emit("on_status", "running")
        s = self.settings
        self.log.info(
            f"已启动焦点列表收人：名字位置={tuple(s.name_point)}，"
            f"邀请位置={tuple(s.invite_point)}，邀请入帮位置={tuple(s.submenu_point)}，"
            f"详情区域={s.detail_region}，滚动量={s.scroll_delta}"
        )

    def stop(self) -> None:
        thread = self._thread
        if thread is None:
            capture.release_modifiers()
            return
        self._stop.set()
        thread.join(timeout=5.0)
        if thread.is_alive():
            # 不能把引用清掉：否则马上再点开始会清空停止标志，旧线程会“复活”
            self.log.warn("引擎线程仍在执行当前动作，结束后会立即退出")
            self.emit("on_status", "stopping")
            return
        self._thread = None
        capture.release_modifiers()

    def toggle(self) -> None:
        if self.running:
            self.stop()
        else:
            try:
                self.start()
            except Exception as exc:
                self.log.error(f"启动失败：{exc}")
                self.emit("on_status", "error")

    # ---------- 窗口与区域 ----------
    def _pick_window(self, windows: list[dict]) -> dict:
        """优先选面积大的真正游戏窗口，过滤“剑叁按键”等小工具窗口。"""
        large = [w for w in windows if w["rect"][2] >= 800 and w["rect"][3] >= 500] or windows
        return next(
            (w for w in large if w["hwnd"] == self.settings.game_hwnd),
            max(large, key=lambda w: w["rect"][2] * w["rect"][3]),
        )

    def _resolve_game_window(self) -> bool:
        windows = capture.list_game_windows(self.settings.window_title_keywords)
        if not windows:
            return False
        window = self._pick_window(windows)
        self.settings.game_hwnd = int(window["hwnd"])
        self.settings.game_rect = list(window["rect"])
        self._update_detail_region()
        self.input.set_bounds(self.settings.game_rect)
        return True

    def _update_detail_region(self) -> None:
        rect = self.settings.game_rect
        if len(rect) != 4 or rect[2] <= 0 or rect[3] <= 0:
            self.settings.detail_region = [0, 0, 0, 0]
            return
        gx, gy, gw, gh = (int(v) for v in rect)
        # 角色详情固定出现在游戏窗口右下角
        self.settings.detail_region = [
            gx + int(gw * 0.87),
            gy + int(gh * 0.82),
            int(gw * 0.13),
            int(gh * 0.16),
        ]

    def _refresh_window_if_needed(self) -> None:
        windows = capture.list_game_windows(self.settings.window_title_keywords)
        if not windows:
            return
        window = self._pick_window(windows)
        if (
            list(window["rect"]) != list(self.settings.game_rect)
            or int(window["hwnd"]) != self.settings.game_hwnd
        ):
            self.settings.game_hwnd = int(window["hwnd"])
            self.settings.game_rect = list(window["rect"])
            self._update_detail_region()
            self.input.set_bounds(self.settings.game_rect)
            self.log.info(f"游戏窗口位置变化，已更新为 {self.settings.game_rect}")

    # ---------- 主循环 ----------
    def _loop(self) -> None:
        try:
            while not self._stop.is_set():
                try:
                    self._process_one()
                    self.emit("on_stats", self.stats)
                except Exception as exc:
                    self.stats.errors += 1
                    self.log.warn(f"本轮异常：{exc}")
                    self.emit("on_stats", self.stats)
                    self._stop.wait(0.8)
                    continue
                self._wait(self.settings.speed_ms)
        finally:
            if self._stop.is_set():
                capture.release_modifiers()
                self.emit("on_status", "stopped")
                self.log.info("已停止")

    def _wait(self, ms: int) -> bool:
        """等待指定毫秒；若期间收到停止信号返回 False。"""
        return not self._stop.wait(max(0.0, ms / 1000.0))

    def _save_detail_debug(self, frame: Optional[np.ndarray], items) -> Optional[str]:
        """识别不完整时保存原始详情截图和 OCR 诊断文本，便于排查。"""
        if frame is None:
            return None
        try:
            from PIL import Image

            debug_dir = DATA_DIR / "debug"
            debug_dir.mkdir(parents=True, exist_ok=True)
            image_path = debug_dir / "detail_fail.png"
            text_path = debug_dir / "detail_fail.txt"
            Image.fromarray(frame[:, :, ::-1]).save(image_path)
            text_path.write_text(vision.describe_items(frame, items), encoding="utf-8")
            return str(image_path)
        except Exception as exc:
            self.log.debug(f"保存详情诊断失败：{exc}")
            return None

    def _process_one(self) -> None:
        if self._stop.is_set():
            return
        s = self.settings
        self._refresh_window_if_needed()
        # 默认总是先把游戏窗口置前（不再提供勾选开关）
        if s.game_hwnd and capture.foreground_hwnd() != s.game_hwnd:
            capture.focus_game_window(s.game_hwnd)
            if not self._wait(250):
                return

        nx, ny = int(s.name_point[0]), int(s.name_point[1])
        self.stats.processed += 1

        # 1) 点击第一个名字所在位置
        try:
            if self._stop.is_set():
                return
            self.input.left_click(nx, ny)
        except Exception as exc:
            self.stats.errors += 1
            self.log.warn(f"点击名字位置失败：{exc}")
            self._scroll_next()
            return
        if not self._wait(s.speed_ms):
            return

        # 2) 识别右下角角色详情（只取详情背景框内的名字/帮会/阵营字段）
        frame: Optional[np.ndarray] = None
        items = []
        info = vision.DetailInfo()
        try:
            frame = capture.grab_region(s.detail_region)
            items = self.ocr.recognize(frame)
            info = vision.parse_detail_box(
                frame, items, s.exclude_faction, ocr_func=self.ocr.recognize
            )
            can_invite, reason = vision.judge_detail_info(info, s.exclude_faction)
        except Exception as exc:
            # 读不到文字/详情也按无帮会处理，继续邀请
            can_invite, reason = True, f"详情识别失败（{exc}），按无帮会继续邀请"

        if self._stop.is_set():
            return

        missing: list[str] = []
        if not info.found:
            missing.append("有效详情框")
        else:
            if not info.name:
                missing.append("角色名")
            if not info.camp:
                missing.append("阵营")
        if missing:
            raw = vision.describe_items(frame, items)
            debug_path = self._save_detail_debug(frame, items)
            suffix = f"；诊断图：{debug_path}" if debug_path else ""
            self.log.warn(
                f"详情识别不完整（缺{'、'.join(missing)}）；OCR原文：{raw}{suffix}"
            )

        role_name = info.name
        shown_name = role_name or "未识别角色"
        verdict = f"【{shown_name}】" + ("可邀请：" if can_invite else "跳过：") + reason
        self.emit("on_preview", frame, info.items, verdict)

        if not can_invite:
            self.stats.skipped += 1
            self.log.info(f"跳过当前角色【{shown_name}】：{reason}")
            self.emit("on_stats", self.stats)
            self._scroll_next()
            return

        # 去重与次数限制：按角色名累计，达到上限后不再邀请
        if role_name:
            used = self.counter.count(role_name)
            if used >= s.max_invites:
                self.stats.skipped += 1
                self.log.info(
                    f"跳过当前角色【{shown_name}】：已达到邀请上限（{used}/{s.max_invites}）"
                )
                self.emit("on_stats", self.stats)
                self._scroll_next()
                return
            if role_name == self._last_invited_name:
                self.stats.skipped += 1
                self.log.info(
                    f"跳过当前角色【{shown_name}】：与上一次邀请对象相同，避免连续邀请"
                )
                self.emit("on_stats", self.stats)
                self._scroll_next()
                return

        # 3) 右键 → 邀请 → 邀请入帮
        ix, iy = int(s.invite_point[0]), int(s.invite_point[1])
        sx, sy = int(s.submenu_point[0]), int(s.submenu_point[1])
        try:
            if self._stop.is_set():
                return
            self.input.right_click(nx, ny)
            if not self._wait(s.speed_ms):
                self.input.press_key(0x1B)
                return
            self.input.move(ix, iy)
            if not self._wait(s.speed_ms):
                self.input.press_key(0x1B)
                return
            if self._stop.is_set():
                self.input.press_key(0x1B)
                return
            self.input.move(sx, sy)
            if not self._wait(s.speed_ms):
                self.input.press_key(0x1B)
                return
            if self._stop.is_set():
                self.input.press_key(0x1B)
                return
            self.input.left_click(sx, sy)
            self.stats.invited += 1
            new_count = self.counter.increment(role_name) if role_name else 0
            self._last_invited_name = role_name
            self.log.invite_success(f"已邀请当前角色【{shown_name}】入帮（点击位置 {sx},{sy}）")
            if role_name:
                self.log.info(f"【{shown_name}】累计已邀请 {new_count}/{s.max_invites} 次")
        except Exception as exc:
            self.stats.errors += 1
            self.log.warn(f"邀请动作失败【{shown_name}】：{exc}")
            try:
                self.input.press_key(0x1B)
            except Exception:
                pass
        self.emit("on_stats", self.stats)

        if not self._wait(s.speed_ms):
            return
        self._scroll_next()

    def _scroll_next(self) -> None:
        """处理完一个角色后的列表滚动；达到阈值时反向回滚到列表顶部。"""
        if self._stop.is_set():
            return
        s = self.settings
        nx, ny = int(s.name_point[0]), int(s.name_point[1])
        self._since_rollback += 1

        # 自动回滚默认始终开启，不再提供勾选开关
        if self._since_rollback >= s.scroll_back_threshold:
            steps = self._down_steps
            if steps > 0:
                up_delta = abs(int(s.scroll_delta)) or 120
                try:
                    for index in range(steps):
                        if self._stop.is_set():
                            break
                        self.input.scroll(nx, ny, up_delta)
                        if index < steps - 1:
                            self._stop.wait(0.05)
                except Exception as exc:
                    self.log.warn(f"回滚焦点列表失败：{exc}")
                self.log.info(
                    f"已连续处理 {self._since_rollback} 个角色（向下滚动 {steps} 轮），"
                    "自动回滚到列表第一个位置"
                )
            self._since_rollback = 0
            self._down_steps = 0
            self._wait(s.speed_ms)
            return

        try:
            self.input.scroll(nx, ny, int(s.scroll_delta))
            self._down_steps += 1
        except Exception as exc:
            self.log.warn(f"滚动焦点列表失败：{exc}")
        self._wait(s.speed_ms)
