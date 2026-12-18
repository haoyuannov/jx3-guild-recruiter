"""主界面：三个 F9 坐标定位、参数设置、详情预览与运行日志。"""
from __future__ import annotations

import queue
from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from .. import capture
from ..config import ConfigStore, Settings
from ..engine import RecruitEngine
from ..inputctl import HotkeyPoller
from ..logger import AppLogger
from ..ocr import OCRBackend

STATUS_STYLE = {
    "idle": ("待机", "#64748b"),
    "running": ("运行中", "#15803d"),
    "stopping": ("停止中…", "#b45309"),
    "error": ("启动失败", "#b91c1c"),
    "stopped": ("已停止", "#64748b"),
}

SLOTS = [
    ("name_point", "名字位置", "焦点列表第一个名字的位置"),
    ("invite_point", "邀请菜单位置", "右键菜单中【邀请】的位置"),
    ("submenu_point", "邀请入帮位置", "二级菜单中【邀请入帮】的位置"),
]


class MainWindow(QMainWindow):
    def __init__(self, settings: Settings, logger: AppLogger, ocr: OCRBackend):
        super().__init__()
        self.settings = settings
        self.config_store = ConfigStore()
        self.log = logger
        self.ocr = ocr
        self.events: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.controls: dict[str, QWidget] = {}
        self.point_labels: dict[str, QLabel] = {}
        self.slot_buttons: dict[str, QPushButton] = {}
        self._loading = True
        self._last_status = "idle"
        self.active_slot = "name_point"
        self._locating = True

        self.setWindowTitle("帮会收人助手 · 焦点列表邀请入帮")
        self.resize(1180, 740)
        self.setMinimumSize(980, 620)
        self._build_ui()
        self.log.subscribe(lambda ts, level, msg: self.events.put(("log", (ts, level, msg))))

        callbacks = {
            "on_status": lambda state: self.events.put(("status", state)),
            "on_preview": lambda *args: self.events.put(("preview", args)),
            "on_stats": lambda stats: self.events.put(("stats", stats)),
        }
        self.engine = RecruitEngine(settings, logger, ocr, callbacks=callbacks)

        self.hotkeys = HotkeyPoller(
            lambda: self.events.put(("action_toggle", None)),
            lambda: self.events.put(("capture_point", None)),
        )
        self.hotkeys.start()

        self.timer = QTimer(self)
        self.timer.setInterval(80)
        self.timer.timeout.connect(self._drain_events)
        self.timer.start()

        self.cursor_timer = QTimer(self)
        self.cursor_timer.setInterval(120)
        self.cursor_timer.timeout.connect(self._update_cursor_label)
        self.cursor_timer.start()

        self._loading = False
        self._refresh_windows()
        self._load_controls()
        unset_slot = self._first_unset_slot()
        if unset_slot:
            self._locating = True
            self._set_active_slot(unset_slot)
        else:
            self._locating = False
            self.active_slot = "name_point"
            self._refresh_slot_highlight()
            self._update_cursor_label()
            s = self.settings
            self.log.info(
                f"已载入上次定位：名字={tuple(s.name_point)}，"
                f"邀请={tuple(s.invite_point)}，邀请入帮={tuple(s.submenu_point)}，可直接开始收人"
            )
        self._set_status("idle")
        self.log.info(
            f"就绪；OCR：{ocr.name if ocr.available else '不可用'}"
            + (f"（{ocr.error}）" if ocr.error else "")
        )
        if not ocr.available:
            self.log.warn("OCR 不可用：无法识别角色详情，请重新安装依赖后重启")

    # ---------- UI 构建 ----------
    def _build_ui(self) -> None:
        toolbar = QHBoxLayout()
        self.status_label = QLabel("● 待机")
        self.status_label.setStyleSheet("color:#64748b; font-weight:600;")
        self.start_btn = QPushButton("▶ 开始收人")
        self.start_btn.setObjectName("primary")
        self.start_btn.clicked.connect(self._toggle_engine)
        refresh_btn = QPushButton("刷新游戏窗口")
        refresh_btn.clicked.connect(self._refresh_windows)
        focus_btn = QPushButton("聚焦游戏窗口")
        focus_btn.clicked.connect(self._focus_window)
        toolbar.addWidget(self.status_label)
        toolbar.addStretch(1)
        toolbar.addWidget(self.start_btn)
        toolbar.addWidget(refresh_btn)
        toolbar.addWidget(focus_btn)

        left_scroll = QScrollArea()
        left_scroll.setWidgetResizable(True)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(6, 6, 6, 6)

        group_loc = QGroupBox("坐标定位（按 F9 锁定）")
        loc_layout = QVBoxLayout(group_loc)
        self.cursor_label = QLabel("鼠标位置：-, -  ｜  当前定位：名字位置")
        self.cursor_label.setStyleSheet("color:#1d4ed8; font-weight:600; padding:2px;")
        self.cursor_label.setWordWrap(True)
        loc_layout.addWidget(self.cursor_label)
        for key, title, desc in SLOTS:
            row = QHBoxLayout()
            label = QLabel(f"{title}：未设置")
            label.setMinimumWidth(190)
            self.point_labels[key] = label
            btn = QPushButton("定位")
            btn.setFixedWidth(64)
            btn.clicked.connect(lambda _=False, k=key: self._set_active_slot(k))
            self.slot_buttons[key] = btn
            row.addWidget(label)
            row.addWidget(btn)
            loc_layout.addLayout(row)
            tip = QLabel(desc)
            tip.setStyleSheet("color:#64748b; padding-left:4px;")
            loc_layout.addWidget(tip)
        left_layout.addWidget(group_loc)

        group_param = QGroupBox("执行参数")
        form = QFormLayout(group_param)
        speed_box = self._spin(form, "speed_ms", "速度调整(ms)", 0, 10000, 10)
        speed_box.setToolTip(
            "统一速度调整：该值同步作为详情、右键菜单、悬停、点击、滚动、每轮的全部等待时间；"
            "0 为不等待，设为 60 时所有等待统一为 60ms"
        )
        self._spin(form, "scroll_delta", "滚动量(负=向下)", -2400, 2400, 120)
        self._spin(form, "scroll_back_threshold", "回滚阈值(角色/轮)", 1, 1000, 1, suffix=" 轮")
        self._spin(form, "max_invites", "同一角色最多邀请次数", 1, 100, 1, suffix=" 次")
        left_layout.addWidget(group_param)

        group_info = QGroupBox("当前状态")
        info_form = QFormLayout(group_info)
        self.window_label = QLabel("未获取")
        self.window_label.setWordWrap(True)
        self.detail_label = QLabel("未计算")
        self.detail_label.setWordWrap(True)
        info_form.addRow("游戏窗口", self.window_label)
        info_form.addRow("详情区域", self.detail_label)
        left_layout.addWidget(group_info)
        left_layout.addStretch(1)
        left_scroll.setWidget(left)

        preview_group = QGroupBox("角色详情识别预览")
        preview_layout = QVBoxLayout(preview_group)
        self.preview_label = QLabel("等待开始…")
        self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_label.setMinimumHeight(230)
        self.preview_label.setStyleSheet("background:#0f172a; color:#94a3b8; border-radius:6px;")
        preview_layout.addWidget(self.preview_label, 1)
        self.verdict_label = QLabel("判定结果：—")
        preview_layout.addWidget(self.verdict_label)

        log_group = QGroupBox("运行日志")
        log_layout = QVBoxLayout(log_group)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(1000)
        log_layout.addWidget(self.log_view)

        right = QSplitter(Qt.Orientation.Vertical)
        right.addWidget(preview_group)
        right.addWidget(log_group)
        right.setSizes([280, 420])

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(left_scroll)
        splitter.addWidget(right)
        splitter.setSizes([400, 760])

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.addLayout(toolbar)
        layout.addWidget(splitter, 1)
        self.setCentralWidget(central)
        self.statusBar().showMessage(
            "流程：点击第一个名字 → 识别右下角详情 → 无帮会且非浩气盟才邀请 → 滚轮下一位 ｜ F9 锁定当前定位 ｜ Ctrl+F12 启停"
        )

    def _spin(
        self,
        form: QFormLayout,
        key: str,
        title: str,
        low: int,
        high: int,
        step: int,
        suffix: str = "",
    ) -> QSpinBox:
        box = QSpinBox()
        box.setRange(low, high)
        box.setSingleStep(step)
        box.setAccelerated(True)
        if suffix:
            box.setSuffix(suffix)
        box.setToolTip(
            f"{title}：点击右侧 ▲ 增大、▼ 减小，也可以直接输入数值或用鼠标滚轮调节"
        )
        box.valueChanged.connect(lambda value, k=key: self._set_value(k, int(value)))
        self.controls[key] = box
        form.addRow(title, box)
        return box

    # ---------- 设置读写 ----------
    def _load_controls(self) -> None:
        self._loading = True
        for key, widget in self.controls.items():
            value = getattr(self.settings, key)
            if isinstance(widget, QSpinBox):
                widget.setValue(int(value))
        self._refresh_point_labels()
        self._refresh_window_labels()
        self._loading = False

    def _set_value(self, key: str, value: Any) -> None:
        if self._loading:
            return
        setattr(self.settings, key, value)
        try:
            self.config_store.save(self.settings)
        except Exception as exc:
            self.log.warn(f"设置保存失败：{exc}")

    def _refresh_point_labels(self) -> None:
        for key, title, _desc in SLOTS:
            point = getattr(self.settings, key)
            text = f"({point[0]}, {point[1]})" if len(point) == 2 and point[0] >= 0 else "未设置"
            self.point_labels[key].setText(f"{title}：{text}")
        self._refresh_slot_highlight()

    def _refresh_slot_highlight(self) -> None:
        for key, button in self.slot_buttons.items():
            active = key == self.active_slot
            button.setStyleSheet("background:#2563eb; color:#ffffff; border-radius:4px;" if active else "")

    def _first_unset_slot(self) -> str | None:
        for key, _title, _desc in SLOTS:
            point = getattr(self.settings, key)
            if len(point) != 2 or point[0] < 0 or point[1] < 0:
                return key
        return None

    def _slot_title(self, key: str) -> str:
        return next(title for k, title, _ in SLOTS if k == key)

    def _set_active_slot(self, key: str) -> None:
        self.active_slot = key
        self._locating = True
        self._refresh_slot_highlight()
        desc = next(d for k, _t, d in SLOTS if k == key)
        self.log.info(f"当前定位【{self._slot_title(key)}】：请把鼠标移到{desc}，按 F9 锁定")
        self._update_cursor_label()

    def _lock_current_point(self) -> None:
        x, y = capture.cursor_pos()
        key = self.active_slot
        setattr(self.settings, key, [int(x), int(y)])
        try:
            self.config_store.save(self.settings)
        except Exception as exc:
            self.log.warn(f"坐标保存失败：{exc}")
        self._refresh_point_labels()
        self.log.info(f"F9 已锁定【{self._slot_title(key)}】：({x}, {y})")

        # 自动切到下一个定位项（按 名字 → 邀请 → 邀请入帮 顺序）
        keys = [k for k, *_ in SLOTS]
        index = keys.index(key)
        for offset in range(1, len(keys) + 1):
            next_key = keys[(index + offset) % len(keys)]
            point = getattr(self.settings, next_key)
            if len(point) != 2 or point[0] < 0 or point[1] < 0:
                self._set_active_slot(next_key)
                break
        else:
            self._locating = False
            self._refresh_slot_highlight()
            self._update_cursor_label()
            s = self.settings
            self.log.info(
                f"三个坐标已锁定并保存：名字={tuple(s.name_point)}，"
                f"邀请={tuple(s.invite_point)}，邀请入帮={tuple(s.submenu_point)}，可以点击【开始收人】"
            )

    def _update_cursor_label(self) -> None:
        try:
            x, y = capture.cursor_pos()
            pos = f"{x}, {y}"
        except Exception:
            pos = "-, -"
        if not self._locating:
            self.cursor_label.setText(f"鼠标位置：{pos}  ｜  上次定位已保存，可直接开始（点【定位】可重新设置）")
            return
        title = self._slot_title(self.active_slot)
        self.cursor_label.setText(f"鼠标位置：{pos}  ｜  当前定位：{title}（按 F9 锁定）")

    # ---------- 窗口信息 ----------
    def _refresh_window_labels(self) -> None:
        rect = self.settings.game_rect
        self.window_label.setText(str(rect) if rect[2] > 0 else "未获取")
        detail = self.settings.detail_region
        self.detail_label.setText(str(detail) if detail[2] > 0 else "未计算")

    def _refresh_windows(self) -> None:
        windows = capture.list_game_windows(self.settings.window_title_keywords)
        if not windows:
            self.log.warn("未发现游戏窗口，请确认游戏已启动")
            return
        large = [w for w in windows if w["rect"][2] >= 800 and w["rect"][3] >= 500] or windows
        window = next(
            (w for w in large if w["hwnd"] == self.settings.game_hwnd),
            max(large, key=lambda w: w["rect"][2] * w["rect"][3]),
        )
        self.settings.game_hwnd = int(window["hwnd"])
        self.settings.game_rect = list(window["rect"])
        # 详情区域与引擎保持同一算法
        gx, gy, gw, gh = (int(v) for v in self.settings.game_rect)
        self.settings.detail_region = [
            gx + int(gw * 0.87),
            gy + int(gh * 0.82),
            int(gw * 0.13),
            int(gh * 0.16),
        ]
        self._set_value_silent()
        self._refresh_window_labels()
        self.log.info(
            f"发现游戏窗口：{window['title']} {self.settings.game_rect}，详情区域 {self.settings.detail_region}"
        )

    def _set_value_silent(self) -> None:
        try:
            self.config_store.save(self.settings)
        except Exception:
            pass

    def _focus_window(self) -> None:
        if not self.settings.game_hwnd:
            self._refresh_windows()
        if not self.settings.game_hwnd:
            return
        ok = capture.focus_game_window(self.settings.game_hwnd)
        self.log.info("已聚焦游戏窗口" if ok else "窗口聚焦失败")

    # ---------- 运行 ----------
    def _toggle_engine(self) -> None:
        if self.engine.running:
            self.engine.stop()
            return
        self._set_value_silent()
        errors = self.settings.validate()
        if errors:
            for error in errors:
                self.log.error(error)
            self._set_status("error")
            return
        self.engine.toggle()

    def _set_status(self, state: str) -> None:
        text, color = STATUS_STYLE.get(state, (state, "#64748b"))
        self._last_status = state
        self.status_label.setText(f"● {text}")
        self.status_label.setStyleSheet(f"color:{color}; font-weight:600;")
        self.start_btn.setText("■ 停止收人" if state in ("running", "stopping") else "▶ 开始收人")

    def _draw_preview(self, frame, items, verdict: str) -> None:
        self.verdict_label.setText(f"判定结果：{verdict}")
        if frame is None:
            return
        height, width = frame.shape[:2]
        image = QImage(frame.data, width, height, 3 * width, QImage.Format.Format_BGR888)
        pixmap = QPixmap.fromImage(image.copy())
        painter = QPainter(pixmap)
        for item in items:
            x, y, w, h = item.rect
            painter.setPen(QPen(QColor("#38bdf8"), 1))
            painter.drawRect(x, y, w, h)
        painter.end()
        scaled = pixmap.scaled(
            self.preview_label.size(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.preview_label.setPixmap(scaled)

    def _drain_events(self) -> None:
        count = 0
        while count < 40:
            try:
                kind, payload = self.events.get_nowait()
            except queue.Empty:
                break
            count += 1
            if kind == "log":
                ts, level, msg = payload
                color = {"ERROR": "#b91c1c", "WARNING": "#b45309", "INFO": "#334155"}.get(level, "#64748b")
                self.log_view.appendHtml(
                    f'<span style="color:#94a3b8">{ts}</span> '
                    f'<span style="color:{color}">[{level}] {msg}</span>'
                )
            elif kind == "status":
                self._set_status(payload)
            elif kind == "preview":
                self._draw_preview(*payload)
            elif kind == "stats":
                stats = payload
                self.detail_label.setText(
                    f"{self.settings.detail_region} ｜ 已处理 {stats.processed} · 已邀请 {stats.invited} · "
                    f"跳过 {stats.skipped} · 异常 {stats.errors}"
                )
            elif kind == "action_toggle":
                self._toggle_engine()
            elif kind == "capture_point":
                self._lock_current_point()

    def shutdown(self) -> None:
        """窗口关闭/程序退出时兜底：保存配置、停止引擎与热键，释放按键。"""
        try:
            self.config_store.save(self.settings)
        except Exception:
            pass
        try:
            self.hotkeys.stop()
        except Exception:
            pass
        try:
            self.cursor_timer.stop()
        except Exception:
            pass
        try:
            self.engine.stop()
        except Exception:
            pass
        capture.release_modifiers()

    def closeEvent(self, event) -> None:
        self.shutdown()
        super().closeEvent(event)
