"""程序入口与全局异常处理。"""
from __future__ import annotations

import ctypes
import sys
import traceback
from pathlib import Path

from PySide6.QtWidgets import QApplication, QMessageBox

from . import __version__
from .config import DATA_DIR, ConfigStore, Settings
from .logger import AppLogger
from .ocr import OCRBackend
from .ui.main_window import MainWindow


def install_exception_hook(logger: AppLogger) -> None:
    def hook(exc_type, exc, tb) -> None:
        message = "".join(traceback.format_exception(exc_type, exc, tb))
        logger.error(f"未捕获异常：\n{message}")
        try:
            QMessageBox.critical(None, "程序异常", f"发生未处理异常，详情已写入日志：\n{DATA_DIR / 'logs' / 'run.log'}\n\n{exc}")
        except Exception:
            pass
        sys.__excepthook__(exc_type, exc, tb)

    sys.excepthook = hook


def run_selftest() -> int:
    """无界面自检：验证配置、详情判定与引擎初始化。"""
    import numpy as np

    from .engine import RecruitEngine
    from .inputctl import InputController
    from .models import TextItem
    from .vision import judge_detail_info, parse_detail_box

    logger = AppLogger()
    settings = Settings(
        name_point=[300, 400],
        invite_point=[360, 460],
        submenu_point=[480, 470],
    )
    errors = settings.validate()
    if errors:
        raise ValueError("；".join(errors))
    ocr = OCRBackend("none")
    results: list[str] = []

    def make_detail(guild: str = "", camp: str = "恶人谷"):
        frame = np.zeros((179, 251, 3), dtype=np.uint8)
        items = []

        def add(text: str, x: int, y: int, w: int, h: int, bgr):
            frame[y : y + h, x : x + w] = bgr
            items.append(TextItem(text, [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]))

        add("某某（玩家）", 20, 20, 120, 20, (69, 187, 2))     # 面板绿字
        if guild:
            add(f"[{guild}]", 20, 46, 70, 20, (221, 221, 221))  # 面板白字
        add("50级", 20, 72, 50, 20, (2, 134, 219))             # 面板橙字
        if camp:
            add(camp, 20, 98, 60, 20, (2, 134, 219))           # 面板橙字
        return frame, items

    frame, items = make_detail()
    info = parse_detail_box(frame, items)
    invite, _ = judge_detail_info(info)
    assert info.name == "某某" and info.camp == "恶人谷", info
    assert invite, "无帮会恶人谷应可邀请"
    frame, items = make_detail("某帮")
    guild, _ = judge_detail_info(parse_detail_box(frame, items))
    assert not guild, "已有帮会应跳过"
    frame, items = make_detail("", "浩气盟")
    haoqi, _ = judge_detail_info(parse_detail_box(frame, items))
    assert not haoqi, "浩气盟应跳过"
    results.append("详情判定 OK")

    engine = RecruitEngine(
        settings, logger, ocr,
        input_ctl=InputController(dry_run=True),
    )
    assert not engine.running
    results.append("引擎初始化 OK")

    print("自检通过：\n" + "\n".join(" - " + r for r in results))
    return 0


def _asset_path(name: str) -> str:
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    else:
        base = Path(__file__).resolve().parent
    return (base / "ui" / "assets" / name).as_posix()


def _spinbox_style() -> str:
    up_icon = _asset_path("chevron-up.png")
    down_icon = _asset_path("chevron-down.png")
    return f"""
        QSpinBox {{
            padding: 4px 30px 4px 8px;
            min-height: 24px;
        }}
        QSpinBox::up-button {{
            subcontrol-origin: border;
            subcontrol-position: top right;
            width: 24px;
            margin: 2px 2px 0px 0px;
            border: 1px solid #cbd5e1;
            border-bottom: none;
            border-top-left-radius: 4px;
            border-top-right-radius: 4px;
            background: #f1f5f9;
        }}
        QSpinBox::down-button {{
            subcontrol-origin: border;
            subcontrol-position: bottom right;
            width: 24px;
            margin: 0px 2px 2px 0px;
            border: 1px solid #cbd5e1;
            border-bottom-left-radius: 4px;
            border-bottom-right-radius: 4px;
            background: #f1f5f9;
        }}
        QSpinBox::up-button:hover, QSpinBox::down-button:hover {{
            background: #dbeafe;
            border-color: #60a5fa;
        }}
        QSpinBox::up-button:pressed, QSpinBox::down-button:pressed {{
            background: #bfdbfe;
            border-color: #2563eb;
        }}
        QSpinBox::up-arrow {{
            image: url("{up_icon}");
            width: 12px;
            height: 12px;
        }}
        QSpinBox::down-arrow {{
            image: url("{down_icon}");
            width: 12px;
            height: 12px;
        }}
        QSpinBox::up-arrow:disabled, QSpinBox::down-arrow:disabled {{
            opacity: 0.35;
        }}
    """


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    # Qt 6 默认使用 PER_MONITOR_AWARE_V2，无需提前手动设置，否则会触发
    # “SetProcessDpiAwarenessContext() failed: 拒绝访问”的重复设置警告。
    if "--selftest" in argv:
        return run_selftest()

    settings = ConfigStore().load()
    logger = AppLogger(settings.log_level)
    install_exception_hook(logger)

    app = QApplication(argv)
    app.setApplicationName("帮会收人助手")
    app.setApplicationVersion(__version__)

    # 单实例锁：避免同时打开多个助手，各自线程同时移动鼠标
    single_instance_mutex = None
    if sys.platform == "win32":
        kernel32 = ctypes.windll.kernel32
        single_instance_mutex = kernel32.CreateMutexW(
            None, False, "Local\\GuildRecruitHelper_SingleInstance"
        )
        if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            kernel32.CloseHandle(single_instance_mutex)
            QMessageBox.warning(None, "已在运行", "帮会收人助手已经在运行中，请勿重复打开。")
            return 0
    app.setStyleSheet(
        """
        QWidget { font-family: 'Microsoft YaHei', 'Segoe UI'; font-size: 12px; color: #1e293b; }
        QMainWindow, QDialog { background: #f8fafc; }
        QGroupBox { font-weight: 600; border: 1px solid #e2e8f0; border-radius: 6px; margin-top: 10px; padding-top: 8px; }
        QGroupBox::title { subcontrol-origin: margin; left: 10px; color: #334155; }
        QPushButton { background: #ffffff; border: 1px solid #cbd5e1; border-radius: 5px; padding: 6px 12px; }
        QPushButton:hover { background: #f1f5f9; border-color: #94a3b8; }
        QPushButton#primary { background: #2563eb; color: #ffffff; border-color: #1d4ed8; }
        QPushButton#primary:hover { background: #1d4ed8; }
        QLineEdit, QSpinBox, QComboBox { border: 1px solid #cbd5e1; border-radius: 4px; padding: 4px 6px; background: #ffffff; }
        QTableWidget, QPlainTextEdit { border: 1px solid #e2e8f0; border-radius: 5px; background: #ffffff; }
        QScrollArea { border: none; background: transparent; }
        """
    )
    app.setStyleSheet(app.styleSheet() + _spinbox_style())

    ocr_error = None
    try:
        ocr = OCRBackend(settings.ocr_backend)
    except Exception as exc:
        ocr_error = str(exc)
        ocr = OCRBackend("none")
        logger.error(ocr_error)

    try:
        window = MainWindow(settings, logger, ocr)
        app.aboutToQuit.connect(window.shutdown)
        window.show()
        if ocr_error:
            QMessageBox.warning(window, "OCR 后端不可用", f"{ocr_error}\n\n程序仍可打开设置，但无法识别角色详情。")
        return app.exec()
    except Exception as exc:
        logger.error(f"启动失败：{exc}")
        QMessageBox.critical(None, "启动失败", f"{exc}\n日志：{DATA_DIR / 'logs' / 'run.log'}")
        return 1
    finally:
        for handler in logger.py_logger.handlers[:]:
            handler.flush()
            handler.close()


if __name__ == "__main__":
    raise SystemExit(main())
