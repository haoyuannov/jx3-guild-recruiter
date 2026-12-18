"""焦点列表邀请入帮流程单元测试（不依赖真实游戏）。"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import capture, vision  # noqa: E402
from app.config import ConfigStore, Settings  # noqa: E402
from app.engine import RecruitEngine  # noqa: E402
from app.inputctl import InputController  # noqa: E402
from app.logger import AppLogger  # noqa: E402
from app.models import TextItem  # noqa: E402
from app.records import InviteCounter  # noqa: E402

GREEN = (69, 187, 2)       # BGR (对应面板绿字 RGB 2,187,69)
WHITE = (221, 221, 221)    # 面板亮白字
ORANGE = (2, 134, 219)     # BGR (对应面板橙字 RGB 219,134,2)
OTHER = (240, 120, 40)     # 蓝色系，非规定颜色
DIM_GREEN = (94, 210, 63)  # 半透明背景透出的浅绿字 RGB 63,210,94


def make_detail(
    name: str = "某某",
    guild: str = "",
    camp: str = "恶人谷",
    level: str = "50",
    name_text: str | None = None,
    guild_text: str | None = None,
    name_color=GREEN,
    guild_color=WHITE,
    camp_color=ORANGE,
    extras=(),
):
    """生成合成详情帧与 OCR 项。extras: [(text,x,y,w,h,bgr)] 用于背景框外干扰文字。"""
    frame = np.zeros((179, 251, 3), dtype=np.uint8)
    items: list[TextItem] = []

    def add(text: str, x: int, y: int, w: int, h: int, bgr):
        frame[y : y + h, x : x + w] = bgr
        items.append(TextItem(text, [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]))

    if name_text is not None:
        add(name_text, 20, 20, 130, 20, name_color)
    elif name:
        add(f"{name}（玩家）", 20, 20, 130, 20, name_color)
    if guild_text is not None:
        add(guild_text, 20, 46, 70, 20, guild_color)
    elif guild:
        add(f"[{guild}]", 20, 46, 70, 20, guild_color)
    add(f"{level}级", 20, 72, 50, 20, ORANGE)
    if camp:
        add(camp, 20, 98, 60, 20, camp_color)
    for text, x, y, w, h, bgr in extras:
        add(text, x, y, w, h, bgr)
    return frame, items


class FakeLogger:
    def __init__(self):
        self.messages: list[tuple[str, str]] = []
        self.file_messages: list[str] = []

    def info(self, message):
        self.messages.append(("INFO", message))

    def warn(self, message):
        self.messages.append(("WARNING", message))

    def error(self, message):
        self.messages.append(("ERROR", message))

    def debug(self, message):
        self.messages.append(("DEBUG", message))

    def invite_success(self, message):
        self.messages.append(("INFO", message))
        self.file_messages.append(message)

    @property
    def texts(self):
        return [m for _level, m in self.messages]


class FakeOCR:
    def __init__(self, items):
        self.items = items
        self.name = "fake"
        self.available = True

    def recognize(self, image):
        return self.items


class RecordingInput(InputController):
    def __init__(self):
        super().__init__(dry_run=True)
        self.actions: list[tuple] = []

    def move(self, x, y):
        self.actions.append(("move", int(x), int(y)))

    def left_click(self, x, y):
        self.actions.append(("left_click", int(x), int(y)))

    def right_click(self, x, y):
        self.actions.append(("right_click", int(x), int(y)))

    def scroll(self, x, y, delta):
        self.actions.append(("scroll", int(x), int(y), int(delta)))

    def press_key(self, vk, hold=0.04):
        self.actions.append(("press_key", int(vk)))


class TestConfig(unittest.TestCase):
    def test_defaults_and_roundtrip(self):
        store = ConfigStore(ROOT / "data" / "test_settings.json")
        settings = store.load()
        self.assertEqual(settings.speed_ms, 0)
        self.assertEqual(settings.scroll_delta, -240)
        self.assertEqual(settings.max_invites, 3)
        self.assertEqual(settings.scroll_back_threshold, 30)
        self.assertFalse(hasattr(settings, "auto_focus_window"))
        self.assertFalse(hasattr(settings, "scroll_back_enabled"))
        settings.name_point = [300, 400]
        settings.invite_point = [360, 460]
        settings.submenu_point = [480, 470]
        store.save(settings)
        loaded = store.load()
        self.assertEqual(loaded.name_point, [300, 400])
        self.assertEqual(loaded.invite_point, [360, 460])
        self.assertEqual(loaded.submenu_point, [480, 470])
        (ROOT / "data" / "test_settings.json").unlink(missing_ok=True)

    def test_requires_three_points(self):
        errors = Settings().validate()
        self.assertEqual(len(errors), 3)
        settings = Settings(name_point=[1, 1], invite_point=[2, 2], submenu_point=[3, 3])
        self.assertEqual(settings.validate(), [])


class TestLogger(unittest.TestCase):
    def test_only_invite_success_written_to_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            logger = AppLogger(log_dir=Path(tmp))
            try:
                ui: list[str] = []
                logger.subscribe(lambda _ts, _level, msg: ui.append(msg))
                logger.info("启动信息")
                logger.warn("警告信息")
                logger.error("错误信息")
                logger.debug("调试信息")
                success = "已邀请当前角色【某某】入帮（点击位置 480,470）"
                logger.invite_success(success)
                logger.info("普通日志")
                log_text = (Path(tmp) / "run.log").read_text(encoding="utf-8")
                self.assertIn(success, log_text)
                for text in ("启动信息", "警告信息", "错误信息", "调试信息", "普通日志"):
                    self.assertNotIn(text, log_text)
                self.assertEqual(
                    ui,
                    ["启动信息", "警告信息", "错误信息", "调试信息", success, "普通日志"],
                )
            finally:
                for handler in logger.py_logger.handlers[:]:
                    handler.flush()
                    handler.close()
                    logger.py_logger.removeHandler(handler)


class TestDetailVision(unittest.TestCase):
    def test_all_fields_from_box(self):
        frame, items = make_detail("爱哭包", "枕星", "浩气盟")
        info = vision.parse_detail_box(frame, items)
        self.assertTrue(info.found)
        self.assertEqual(info.name, "爱哭包")
        self.assertEqual(info.guild, "枕星")
        self.assertEqual(info.camp, "浩气盟")
        self.assertEqual(info.level, "50")
        self.assertEqual(len(info.items), 4)

    def test_no_guild_evil_camp_can_invite(self):
        frame, items = make_detail("某某", "", "恶人谷")
        info = vision.parse_detail_box(frame, items)
        self.assertEqual(info.name, "某某")
        self.assertEqual(info.guild, "")
        can, reason = vision.judge_detail_info(info)
        self.assertTrue(can, reason)

    def test_neutral_camp_can_invite(self):
        frame, items = make_detail("某某", "", "中立")
        info = vision.parse_detail_box(frame, items)
        self.assertEqual(info.camp, "中立")
        can, reason = vision.judge_detail_info(info)
        self.assertTrue(can, reason)

    def test_guild_is_skipped(self):
        frame, items = make_detail("某某", "某帮", "恶人谷")
        info = vision.parse_detail_box(frame, items)
        can, reason = vision.judge_detail_info(info)
        self.assertFalse(can)
        self.assertIn("已有帮会[某帮]", reason)

    def test_haqi_is_skipped(self):
        frame, items = make_detail("某某", "某帮", "浩气盟")
        info = vision.parse_detail_box(frame, items)
        can, reason = vision.judge_detail_info(info)
        self.assertFalse(can)
        self.assertIn("浩气盟", reason)

    def test_outside_box_text_ignored(self):
        extras = [
            ("别人（玩家）", 170, 18, 70, 18, GREEN),
            ("[假帮]", 170, 46, 50, 18, WHITE),
            ("浩气盟", 170, 98, 50, 18, ORANGE),
            ("[假帮2]", 90, 46, 50, 18, WHITE),
        ]
        frame, items = make_detail("爱哭包", "", "恶人谷", extras=extras)
        info = vision.parse_detail_box(frame, items)
        self.assertEqual(info.name, "爱哭包")
        self.assertEqual(info.guild, "")
        self.assertEqual(info.camp, "恶人谷")
        self.assertEqual({it.text for it in info.items}, {"爱哭包（玩家）", "50级", "恶人谷"})

    def test_merged_outside_text_in_name_and_extra_tip_line(self):
        # 真实失败样本：名字行 OCR 把框外绿色场景文字合并进来，等级与阵营间多一行提示
        frame, items = make_detail(
            "",
            guild="问界",
            camp="",
            name_text="平饱包（玩家大犬木*",
            extras=[
                ("该玩家开启了阵营模式", 50, 95, 131, 11, OTHER),
                ("浩气盟", 49, 110, 39, 14, ORANGE),
            ],
        )
        info = vision.parse_detail_box(frame, items)
        self.assertTrue(info.found)
        self.assertEqual(info.name, "平饱包")
        self.assertEqual(info.guild, "问界")
        self.assertEqual(info.camp, "浩气盟")
        can, reason = vision.judge_detail_info(info)
        self.assertFalse(can)
        self.assertIn("浩气盟", reason)

    def test_wrong_color_guild_ignored(self):
        frame, items = make_detail("某某", "", "恶人谷", guild_text="[某帮]", guild_color=GREEN)
        info = vision.parse_detail_box(frame, items)
        self.assertEqual(info.guild, "")
        can, _ = vision.judge_detail_info(info)
        self.assertTrue(can)

    def test_missing_brackets_fallback_guild(self):
        frame, items = make_detail("某某", "", "恶人谷", guild_text="某帮", guild_color=WHITE)
        info = vision.parse_detail_box(frame, items)
        self.assertEqual(info.guild, "某帮")
        can, reason = vision.judge_detail_info(info)
        self.assertFalse(can)
        self.assertIn("已有帮会[某帮]", reason)

    def test_name_without_parentheses_still_recognized(self):
        frame, items = make_detail("", "", "恶人谷", name_text="某某玩家", name_color=GREEN)
        info = vision.parse_detail_box(frame, items)
        self.assertEqual(info.name, "某某")

    def test_describe_items_reports_colors(self):
        frame, items = make_detail("爱哭包", "枕星", "浩气盟")
        desc = vision.describe_items(frame, items)
        self.assertIn("爱哭包（玩家）[green]", desc)
        self.assertIn("[枕星][white]", desc)
        self.assertIn("50级[orange]", desc)
        self.assertIn("浩气盟[orange]", desc)

    def test_dim_bleed_through_green_not_name(self):
        frame, items = make_detail(
            "", name_text="场景玩家（玩家）", name_color=DIM_GREEN, camp="恶人谷"
        )
        info = vision.parse_detail_box(frame, items)
        self.assertEqual(info.name, "")

    def test_color_band_recovery_recovers_missing_name_and_camp(self):
        frame, items = make_detail(name="测试", camp="恶人谷")
        level_item = next(it for it in items if it.text == "50级")

        def fake_ocr(img):
            nonzero = img.reshape(-1, 3)
            nonzero = nonzero[nonzero.sum(axis=1) > 0]
            if len(nonzero) == 0:
                return []
            _b, g, r = (float(v) for v in nonzero.mean(axis=0))
            if g > r and g > 50:
                return [TextItem("测试（玩家）", [(0, 0), (10, 0), (10, 10), (0, 10)])]
            if r > 50:
                return [TextItem("恶人谷", [(0, 0), (10, 0), (10, 10), (0, 10)])]
            return []

        info = vision.parse_detail_box(frame, [level_item], ocr_func=fake_ocr)
        self.assertTrue(info.found)
        self.assertEqual(info.name, "测试")
        self.assertEqual(info.camp, "恶人谷")
        self.assertEqual(info.level, "50")
        can, reason = vision.judge_detail_info(info)
        self.assertTrue(can, reason)

    def test_color_band_recovery_keeps_primary_name_finds_camp(self):
        frame, items = make_detail(name="东门凡阳", camp="中立")
        primary = [it for it in items if it.text != "中立"]

        def fake_ocr(img):
            nonzero = img.reshape(-1, 3)
            nonzero = nonzero[nonzero.sum(axis=1) > 0]
            if len(nonzero) == 0:
                return []
            _b, g, r = (float(v) for v in nonzero.mean(axis=0))
            if r > 50 and r > g:
                return [TextItem("中立", [(0, 0), (10, 0), (10, 10), (0, 10)])]
            return []

        info = vision.parse_detail_box(frame, primary, ocr_func=fake_ocr)
        self.assertEqual(info.name, "东门凡阳")
        self.assertEqual(info.camp, "中立")

    def test_wrong_color_camp_ignored(self):
        frame, items = make_detail("某某", "", "浩气盟", camp_color=WHITE)
        info = vision.parse_detail_box(frame, items)
        self.assertEqual(info.camp, "")
        can, reason = vision.judge_detail_info(info)
        self.assertTrue(can, reason)

    def test_name_requires_player_suffix(self):
        frame, items = make_detail("", "", "恶人谷", name_text="某某", name_color=GREEN)
        info = vision.parse_detail_box(frame, items)
        self.assertEqual(info.name, "")

    def test_empty_frame_allows_invite_by_rule(self):
        frame = np.zeros((179, 251, 3), dtype=np.uint8)
        info = vision.parse_detail_box(frame, [])
        can, reason = vision.judge_detail_info(info)
        self.assertTrue(can, reason)
        self.assertIn("未识别到有效详情框", reason)


class TestEngine(unittest.TestCase):
    def setUp(self):
        self._grab = capture.grab_region
        self._wins = capture.list_game_windows
        self._fg = capture.foreground_hwnd
        self.frame = np.zeros((179, 251, 3), dtype=np.uint8)
        capture.grab_region = lambda rect: self.frame
        capture.list_game_windows = lambda *a, **k: []
        capture.foreground_hwnd = lambda: 0
        self.counter_path = ROOT / "data" / f"test_counts_{id(self)}.json"
        self.counter = InviteCounter(self.counter_path)
        self.counter.clear()

    def tearDown(self):
        capture.grab_region = self._grab
        capture.list_game_windows = self._wins
        capture.foreground_hwnd = self._fg
        self.counter_path.unlink(missing_ok=True)

    def _settings(self):
        return Settings(
            name_point=[300, 400],
            invite_point=[360, 460],
            submenu_point=[480, 470],
            speed_ms=0,
            max_invites=3,
        )

    def _engine(self, ocr, ctl, logger=None, **overrides):
        settings = self._settings()
        for key, value in overrides.items():
            setattr(settings, key, value)
        return RecruitEngine(
            settings,
            logger or FakeLogger(),
            ocr,
            input_ctl=ctl,
            counter=self.counter,
        )

    def _use_detail(self, **kwargs):
        self.frame, items = make_detail(**kwargs)
        return items

    def test_eligible_role_full_sequence_and_logs(self):
        logger = FakeLogger()
        ocr = FakeOCR(self._use_detail(name="某某", camp="恶人谷"))
        ctl = RecordingInput()
        engine = self._engine(ocr, ctl, logger)
        engine._process_one()
        self.assertEqual(engine.stats.processed, 1)
        self.assertEqual(engine.stats.invited, 1)
        self.assertEqual(engine.stats.skipped, 0)
        self.assertEqual(self.counter.count("某某"), 1)
        self.assertEqual(
            ctl.actions,
            [
                ("left_click", 300, 400),
                ("right_click", 300, 400),
                ("move", 360, 460),
                ("move", 480, 470),
                ("left_click", 480, 470),
                ("scroll", 300, 400, -240),
            ],
        )
        self.assertTrue(any("已邀请当前角色【某某】入帮（点击位置 480,470）" in m for m in logger.texts))
        self.assertTrue(any("【某某】累计已邀请 1/3 次" in m for m in logger.texts))
        self.assertEqual(
            logger.file_messages,
            ["已邀请当前角色【某某】入帮（点击位置 480,470）"],
        )

    def test_guild_role_skipped_with_role_and_guild_names(self):
        logger = FakeLogger()
        ocr = FakeOCR(self._use_detail(name="某某", guild="某帮", camp="恶人谷"))
        ctl = RecordingInput()
        engine = self._engine(ocr, ctl, logger)
        engine._process_one()
        self.assertEqual(engine.stats.skipped, 1)
        self.assertEqual(engine.stats.invited, 0)
        self.assertEqual(
            ctl.actions,
            [("left_click", 300, 400), ("scroll", 300, 400, -240)],
        )
        self.assertTrue(any("跳过当前角色【某某】：已有帮会[某帮]" in m for m in logger.texts))
        self.assertEqual(logger.file_messages, [])

    def test_haqi_role_skipped_with_name(self):
        logger = FakeLogger()
        ocr = FakeOCR(self._use_detail(name="某某", guild="某帮", camp="浩气盟"))
        ctl = RecordingInput()
        engine = self._engine(ocr, ctl, logger)
        engine._process_one()
        self.assertEqual(engine.stats.skipped, 1)
        self.assertEqual(engine.stats.invited, 0)
        self.assertTrue(any("跳过当前角色【某某】：阵营为浩气盟" in m for m in logger.texts))

    def test_unreadable_detail_still_invites(self):
        logger = FakeLogger()
        self.frame = np.zeros((179, 251, 3), dtype=np.uint8)
        ocr = FakeOCR([])
        ctl = RecordingInput()
        engine = self._engine(ocr, ctl, logger)
        engine._process_one()
        self.assertEqual(engine.stats.skipped, 0)
        self.assertEqual(engine.stats.invited, 1)
        self.assertTrue(any("已邀请当前角色【未识别角色】入帮（点击位置 480,470）" in m for m in logger.texts))

    def test_consecutive_same_role_is_skipped(self):
        logger = FakeLogger()
        ocr = FakeOCR(self._use_detail(name="某某", camp="恶人谷"))
        ctl = RecordingInput()
        engine = self._engine(ocr, ctl, logger)
        engine._process_one()
        ctl.actions.clear()
        engine._process_one()
        self.assertEqual(engine.stats.invited, 1)
        self.assertEqual(engine.stats.skipped, 1)
        self.assertEqual(
            ctl.actions,
            [("left_click", 300, 400), ("scroll", 300, 400, -240)],
        )
        self.assertTrue(any("与上一次邀请对象相同" in m for m in logger.texts))

    def test_max_three_invites_then_excluded(self):
        logger = FakeLogger()
        ocr = FakeOCR(self._use_detail(name="某某", camp="恶人谷"))
        ctl = RecordingInput()
        engine = self._engine(ocr, ctl, logger)
        for _ in range(3):
            engine._last_invited_name = ""
            engine._process_one()
        self.assertEqual(self.counter.count("某某"), 3)
        self.assertEqual(engine.stats.invited, 3)

        ctl.actions.clear()
        engine._last_invited_name = ""
        engine._process_one()
        self.assertEqual(engine.stats.invited, 3)
        self.assertEqual(engine.stats.skipped, 1)
        self.assertEqual(
            ctl.actions,
            [("left_click", 300, 400), ("scroll", 300, 400, -240)],
        )
        self.assertTrue(any("已达到邀请上限（3/3）" in m for m in logger.texts))

    def test_stop_after_name_click_prevents_further_mouse_moves(self):
        logger = FakeLogger()
        ocr = FakeOCR(self._use_detail(name="某某", camp="恶人谷"))
        ctl = RecordingInput()
        engine = self._engine(ocr, ctl, logger, speed_ms=1000)
        original_click = ctl.left_click

        def click_and_stop(x, y):
            original_click(x, y)
            engine._stop.set()

        ctl.left_click = click_and_stop
        engine._process_one()
        self.assertEqual(ctl.actions, [("left_click", 300, 400)])
        self.assertEqual(engine.stats.invited, 0)
        self.assertEqual(engine.stats.skipped, 0)

    def test_stopped_engine_does_not_run_process(self):
        ocr = FakeOCR(self._use_detail(name="某某", camp="恶人谷"))
        ctl = RecordingInput()
        engine = self._engine(ocr, ctl)
        engine._stop.set()
        engine._process_one()
        self.assertEqual(ctl.actions, [])

    def test_speed_ms_applies_to_all_waits(self):
        logger = FakeLogger()
        ocr = FakeOCR(self._use_detail(name="某某", camp="恶人谷"))
        ctl = RecordingInput()
        engine = self._engine(
            ocr, ctl, logger, speed_ms=60, scroll_back_threshold=100
        )
        waits: list[int] = []
        engine._wait = lambda ms: waits.append(ms) or True
        engine._process_one()
        self.assertEqual(waits, [60, 60, 60, 60, 60, 60])
        self.assertEqual(engine.stats.invited, 1)

    def test_speed_ms_zero_is_default_no_wait(self):
        logger = FakeLogger()
        ocr = FakeOCR(self._use_detail(name="某某", camp="恶人谷"))
        ctl = RecordingInput()
        engine = self._engine(ocr, ctl, logger)
        waits: list[int] = []
        engine._wait = lambda ms: waits.append(ms) or True
        engine._process_one()
        self.assertEqual(waits, [0, 0, 0, 0, 0, 0])

    def test_auto_rollback_after_threshold(self):
        logger = FakeLogger()
        ocr = FakeOCR(self._use_detail(name="某某", guild="某帮", camp="恶人谷"))
        ctl = RecordingInput()
        engine = self._engine(ocr, ctl, logger, scroll_back_threshold=3)
        for _ in range(3):
            engine._process_one()
        scrolls = [action for action in ctl.actions if action[0] == "scroll"]
        self.assertEqual(
            scrolls,
            [
                ("scroll", 300, 400, -240),  # 第 1 个角色后向下
                ("scroll", 300, 400, -240),  # 第 2 个角色后向下
                ("scroll", 300, 400, 240),   # 第 3 个角色后回滚
                ("scroll", 300, 400, 240),
            ],
        )
        self.assertTrue(any("自动回滚到列表第一个位置" in m for m in logger.texts))
        self.assertEqual(engine._since_rollback, 0)
        self.assertEqual(engine._down_steps, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
