"""配置模型与持久化（仅保留焦点列表邀请入帮流程）。"""
from __future__ import annotations

import copy
import json
import os
import sys
import tempfile
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

if getattr(sys, "frozen", False):
    APP_DIR = Path(sys.executable).resolve().parent
else:
    APP_DIR = Path(__file__).resolve().parent.parent


def _writable(directory: Path) -> bool:
    try:
        directory.mkdir(parents=True, exist_ok=True)
        probe = directory / ".write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def _resolve_data_dir() -> Path:
    """配置固定在程序/exe 同级的 data 目录；仅在该目录不可写时回退用户目录。"""
    candidates = [APP_DIR / "data"]
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidates.append(Path(local) / "GuildRecruitHelper" / "data")
    for candidate in candidates:
        if _writable(candidate):
            return candidate
    return candidates[0]


DATA_DIR = _resolve_data_dir()
CONFIG_PATH = DATA_DIR / "settings.json"


@dataclass
class Settings:
    # 三个由 F9 锁定的屏幕绝对坐标
    name_point: list[int] = field(default_factory=lambda: [-1, -1])     # 焦点列表第一个名字
    invite_point: list[int] = field(default_factory=lambda: [-1, -1])   # 右键菜单【邀请】
    submenu_point: list[int] = field(default_factory=lambda: [-1, -1])  # 二级菜单【邀请入帮】

    # 游戏窗口（自动获取，不调整窗口位置大小）
    game_rect: list[int] = field(default_factory=lambda: [0, 0, 0, 0])
    game_hwnd: int = 0
    window_title_keywords: list[str] = field(
        default_factory=lambda: ["剑网3", "剑叁", "JX3", "无界"]
    )

    # 角色详情区域：按游戏窗口右下角自动计算
    detail_region: list[int] = field(default_factory=lambda: [0, 0, 0, 0])

    # 用户可配置项：只保留速度调整、滚动量、回滚阈值、同一角色最多次数
    speed_ms: int = 0                   # 统一等待时间：应用到详情/菜单/悬停/点击/滚动/轮询全部等待
    scroll_delta: int = -240            # 每处理一个角色后的滚轮量（负=向下）
    scroll_back_threshold: int = 30     # 回滚阈值：连续处理多少个角色/向下滚轮轮数（始终自动回滚）
    max_invites: int = 3                # 同一角色累计最多邀请次数

    exclude_faction: str = "浩气盟"

    ocr_backend: str = "auto"           # auto / rapidocr / none
    log_level: str = "INFO"

    def validate(self) -> list[str]:
        errors: list[str] = []
        for name, label in (
            ("name_point", "名字位置"),
            ("invite_point", "邀请菜单位置"),
            ("submenu_point", "邀请入帮位置"),
        ):
            point = getattr(self, name)
            if (
                not isinstance(point, list)
                or len(point) != 2
                or any(not isinstance(v, (int, float)) for v in point)
                or point[0] < 0
                or point[1] < 0
            ):
                errors.append(f"请先用 F9 定位【{label}】")
        for name, low, high in (
            ("speed_ms", 0, 10000),
            ("scroll_delta", -2400, 2400),
            ("scroll_back_threshold", 1, 1000),
            ("max_invites", 1, 100),
        ):
            value = getattr(self, name)
            if not isinstance(value, int) or not (low <= value <= high):
                errors.append(f"{name} 应在 {low} ~ {high} 之间，当前为 {value}")
        if self.ocr_backend not in ("auto", "rapidocr", "none"):
            errors.append("OCR 后端只能是 auto / rapidocr / none")
        return errors


class ConfigStore:
    def __init__(self, path: Path = CONFIG_PATH):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def load(self) -> Settings:
        defaults = Settings()
        if not self.path.exists():
            return defaults
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("配置文件根节点必须是对象")
        except Exception as exc:
            backup = self.path.with_suffix(".json.bak")
            try:
                backup.write_bytes(self.path.read_bytes())
            except OSError:
                pass
            print(f"[配置] 读取失败，已回退默认值（备份：{backup.name}）：{exc}")
            return defaults

        known = {f.name for f in fields(Settings)}
        values: dict[str, Any] = {}
        for key, default in asdict(defaults).items():
            if key not in raw:
                values[key] = copy.deepcopy(default)
                continue
            value = raw[key]
            if isinstance(default, list) and isinstance(value, list):
                if len(value) == len(default) and all(
                    isinstance(v, (int, float)) for v in value
                ):
                    values[key] = [int(v) for v in value]
                elif len(value) == len(default) and all(isinstance(v, str) for v in value):
                    values[key] = list(value)
                else:
                    values[key] = copy.deepcopy(default)
            elif type(value) is type(default):
                values[key] = value
            else:
                values[key] = copy.deepcopy(default)
        # 旧默认滚动量 -120 统一迁移为新默认 -240
        if raw.get("scroll_delta") == -120:
            values["scroll_delta"] = -240
        # 旧默认回滚阈值 10 统一迁移为新默认 30
        if raw.get("scroll_back_threshold") == 10:
            values["scroll_back_threshold"] = 30
        cleaned = {k: v for k, v in values.items() if k in known}
        return Settings(**cleaned)

    def save(self, settings: Settings) -> None:
        """保存配置；完整性校验放在引擎启动前做。"""
        payload = json.dumps(asdict(settings), ensure_ascii=False, indent=2)
        fd, tmp = tempfile.mkstemp(prefix="settings-", suffix=".json", dir=str(self.path.parent))
        try:
            with open(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
            Path(tmp).replace(self.path)
        finally:
            Path(tmp).unlink(missing_ok=True)
