"""日志：同时写文件，并把结构化记录推送给订阅者（UI 使用）。"""
from __future__ import annotations

import logging
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Callable, Deque

from .config import DATA_DIR

LOG_DIR = DATA_DIR / "logs"


class AppLogger:
    def __init__(self, level: str = "INFO", log_dir: Path | None = None):
        directory = Path(log_dir) if log_dir is not None else LOG_DIR
        directory.mkdir(parents=True, exist_ok=True)
        self._subscribers: list[Callable[[str, str, str], None]] = []
        self._recent: Deque[tuple[str, str, str]] = deque(maxlen=300)
        self.py_logger = logging.getLogger("guild_recruiter")
        self.py_logger.setLevel(getattr(logging, level.upper(), logging.INFO))
        for old in self.py_logger.handlers[:]:
            old.flush()
            old.close()
        self.py_logger.handlers.clear()
        handler = logging.FileHandler(directory / "run.log", encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
        self.py_logger.addHandler(handler)
        self.py_logger.propagate = False

    def subscribe(self, fn: Callable[[str, str, str], None]) -> None:
        if fn not in self._subscribers:
            self._subscribers.append(fn)
            for record in list(self._recent):
                fn(*record)

    def _emit(self, level: str, message: str, write_file: bool = False) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        record = (ts, level.upper(), message)
        self._recent.append(record)
        # run.log 只记录邀请成功；其余日志仅推送给 UI
        if write_file:
            self.py_logger.info(message)
        for subscriber in list(self._subscribers):
            try:
                subscriber(*record)
            except Exception:
                # UI 回调失败不应影响主流程
                pass

    def log(self, level: str, message: str) -> None:
        self._emit(level, message, write_file=False)

    def invite_success(self, message: str) -> None:
        """记录一次成功邀请：同时显示在 UI 并写入 run.log。"""
        self._emit("INFO", message, write_file=True)

    def info(self, message: str) -> None:
        self.log("INFO", message)

    def warn(self, message: str) -> None:
        self.log("WARNING", message)

    def error(self, message: str) -> None:
        self.log("ERROR", message)

    def debug(self, message: str) -> None:
        self.log("DEBUG", message)
