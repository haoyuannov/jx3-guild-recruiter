"""角色详情识别：只解析右下角详情背景框内的三个字段。

字段规则（严格按位置、颜色、格式）：
- 等级：橙色 "XX级"，作为详情框的定位锚点；
- 角色名：等级上方、绿色、格式为 "名字(玩家)" / "名字（玩家）"；
- 帮会名：等级上方、白色、方括号 []（兼容全角/【】）框住的文字；
- 阵营名：等级下方、橙色、恶人谷 / 浩气盟 / 中立。
背景框外的所有文字不参与解析与返回。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, Sequence

import cv2
import numpy as np

from .models import TextItem

LEVEL_RE = re.compile(r"^(\d{1,3})级$")
# 角色名只匹配开头“名字 + （玩家”：OCR 可能把右侧框外的场景文字合并进同一行，不能要求整行到“玩家”结束
NAME_PREFIX_RE = re.compile(r"^(.{1,20}?)[（(【\[〈《]?\s*玩家")
GUILD_RE = re.compile(r"[\[［【「『〔]\s*([^\[\]［］【】「」『』〔〕]{1,16}?)\s*[\]］】」』〕]")
CAMPS = ("恶人谷", "浩气盟", "中立")
BRACKET_CHARS = re.compile(r"[\[\]［］【】「」『』〔〕|｜]")


def _normalize(text: str) -> str:
    return re.sub(r"\s+", "", str(text or ""))


@dataclass
class DetailInfo:
    name: str = ""
    guild: str = ""
    camp: str = ""
    level: str = ""
    found: bool = False
    items: list[TextItem] = field(default_factory=list)


def _classify_patch(patch_bgr: np.ndarray) -> tuple[str, tuple[int, int, int]]:
    """按像素主色分类 BGR 小图，返回 (颜色类别, RGB)。"""
    if patch_bgr is None or patch_bgr.size == 0:
        return "unknown", (0, 0, 0)
    rgb = patch_bgr.astype(np.float32).reshape(-1, 3)[:, ::-1]
    lum = rgb.max(axis=1)
    mask = lum >= 95
    if int(mask.sum()) < 4:
        return "unknown", (0, 0, 0)
    values = rgb[mask]
    bright = values.max(axis=1)
    k = max(4, int(len(values) * 0.35))
    idx = np.argpartition(bright, -k)[-k:]
    core = values[idx]
    r, g, b = (float(v) for v in np.median(core, axis=0))
    maxc, minc = max(r, g, b), min(r, g, b)
    if maxc < 95:
        return "unknown", (int(r), int(g), int(b))
    # 面板正文颜色饱和、亮度高；半透明背景透出的场景文字偏灰/偏亮被排除
    # 橙色：R>=175，B<=70，且 R-G>=45（排除黄色提示行“该玩家开启了阵营模式”）
    if r >= 175 and 70 <= g <= 190 and b <= 70 and (r - g) >= 45:
        return "orange", (int(r), int(g), int(b))
    # 绿色：面板绿字红通道接近 0（R<=45），区别于场景里偏浅的绿色名字
    if r <= 45 and g >= 110 and (g - r) >= 70 and (g - b) >= 45:
        return "green", (int(r), int(g), int(b))
    # 白色：高亮、低饱和
    if minc >= 175 and (maxc - minc) <= 30:
        return "white", (int(r), int(g), int(b))
    return "other", (int(r), int(g), int(b))


def _text_color(frame_bgr: np.ndarray, item: TextItem) -> tuple[str, tuple[int, int, int]]:
    """取 OCR 框内文字主色；优先采样左侧 70%，避免框右侧混入的场景文字干扰。"""
    if frame_bgr is None or getattr(frame_bgr, "size", 0) == 0:
        return "unknown", (0, 0, 0)
    h, w = frame_bgr.shape[:2]
    x, y, bw, bh = item.rect
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(w, x + bw), min(h, y + bh)
    if x1 <= x0 or y1 <= y0:
        return "unknown", (0, 0, 0)
    patch = frame_bgr[y0:y1, x0:x1]
    if patch.shape[1] >= 28:
        left_width = max(8, int(patch.shape[1] * 0.7))
        color, rgb = _classify_patch(patch[:, :left_width])
        if color != "unknown":
            return color, rgb
    return _classify_patch(patch)


def _x_aligned(item: TextItem, level: TextItem, tolerance: int) -> bool:
    """文本框左边与等级行基本对齐（同属详情框内的左对齐列）。"""
    return abs(item.rect[0] - level.rect[0]) <= tolerance


def _extract_guild(text: str) -> str:
    """提取帮会名；优先方括号格式，OCR 漏掉括号时按白色整行兜底。"""
    match = GUILD_RE.search(text)
    if match:
        return match.group(1).strip()
    cleaned = BRACKET_CHARS.sub("", text).strip()
    if not (1 <= len(cleaned) <= 16):
        return ""
    if any(word in cleaned for word in ("级", "玩家", "恶人谷", "浩气盟", "中立")):
        return ""
    return cleaned


def describe_items(frame_bgr: np.ndarray, items: Iterable[TextItem]) -> str:
    """生成 OCR 诊断文本：每行文字 + 分类颜色。"""
    parts = []
    for item in items:
        text = _normalize(item.text)
        if not text:
            continue
        color, _rgb = _text_color(frame_bgr, item)
        parts.append(f"{text}[{color}]")
    return " | ".join(parts) if parts else "（无）"


def _parse_primary(
    frame_bgr: np.ndarray,
    items: Sequence[TextItem],
    exclude_faction: str = "浩气盟",
) -> DetailInfo:
    """从原始 OCR 结果中按颜色/位置/格式解析角色名、帮会名、阵营名。"""
    classified: list[tuple[TextItem, str, str]] = []
    for item in items:
        text = _normalize(item.text)
        if not text:
            continue
        color, _rgb = _text_color(frame_bgr, item)
        if color in ("green", "white", "orange"):
            classified.append((item, color, text))

    level_candidates = []
    for item, color, text in classified:
        if color != "orange":
            continue
        level_match = LEVEL_RE.fullmatch(text)
        if level_match:
            level_candidates.append((item, level_match.group(1)))
    if not level_candidates:
        return DetailInfo()

    best: tuple[int, DetailInfo] | None = None

    for level_item, level_text in level_candidates:
        lx, ly, lw, lh = level_item.rect
        line_h = max(12, lh, lw // 3)
        h_tol = max(45, int(line_h * 2.6))

        # 角色名：绿色 + 开头“名字(玩家)”，位于等级上方且水平对齐
        names = []
        for item, color, text in classified:
            if color != "green":
                continue
            match = NAME_PREFIX_RE.match(text)
            if not match:
                continue
            role_name = match.group(1).strip(" ·-|[]［］【】()（）〈〉《》")
            if not role_name:
                continue
            ix, iy, iw, ih = item.rect
            if not (iy + ih <= ly + line_h * 0.4):
                continue
            if ly - (iy + ih) > line_h * 4.0:
                continue
            if not _x_aligned(item, level_item, h_tol):
                continue
            names.append((ly - (iy + ih), role_name, item))
        name_entry = min(names, key=lambda entry: entry[0]) if names else None

        # 帮会名：白色，位于等级上方、名字下方（方括号格式；OCR 漏括号时按白色整行兜底）
        guilds = []
        for item, color, text in classified:
            if color != "white":
                continue
            guild_name = _extract_guild(text)
            if not guild_name:
                continue
            ix, iy, iw, ih = item.rect
            if not (iy + ih <= ly + line_h * 0.3):
                continue
            if ly - (iy + ih) > line_h * 2.2:
                continue
            if not _x_aligned(item, level_item, h_tol):
                continue
            if name_entry is not None and item.rect[1] < name_entry[2].rect[1]:
                continue
            guilds.append((ly - (iy + ih), guild_name, item))
        guild_entry = min(guilds, key=lambda entry: entry[0]) if guilds else None

        # 阵营名：橙色 + 等级下方，必须是已知阵营
        camps = []
        for item, color, text in classified:
            if color != "orange" or text not in CAMPS:
                continue
            ix, iy, iw, ih = item.rect
            if not (iy >= ly + lh * 0.5):
                continue
            # 等级与阵营之间可能夹着“该玩家开启了阵营模式”等提示行
            if iy - (ly + lh) > line_h * 3.0:
                continue
            if not _x_aligned(item, level_item, h_tol):
                continue
            camps.append((iy - (ly + lh), text, item))
        camp_entry = min(camps, key=lambda entry: entry[0]) if camps else None

        if name_entry is None and camp_entry is None:
            continue

        # 详情框一致性校验：宽高不能像横跨屏幕的杂项文本
        chosen_items = [level_item]
        if name_entry:
            chosen_items.append(name_entry[2])
        if guild_entry:
            chosen_items.append(guild_entry[2])
        if camp_entry:
            chosen_items.append(camp_entry[2])
        left = min(it.rect[0] for it in chosen_items)
        right = max(it.rect[0] + it.rect[2] for it in chosen_items)
        top = min(it.rect[1] for it in chosen_items)
        bottom = max(it.rect[1] + it.rect[3] for it in chosen_items)
        max_width = 230
        if frame_bgr is not None and getattr(frame_bgr, "ndim", 0) >= 2:
            max_width = max(230, int(frame_bgr.shape[1] * 0.98))
        if right - left > max_width or bottom - top > 140:
            continue
        # 名字必须在等级上方，阵营必须在等级下方
        if name_entry and name_entry[2].rect[1] > ly:
            continue
        if camp_entry and camp_entry[2].rect[1] < ly:
            continue

        score = 0
        if name_entry:
            score += 2
        if camp_entry:
            score += 2
        if guild_entry:
            score += 1
        chosen_items.sort(key=lambda it: (it.rect[1], it.rect[0]))
        info = DetailInfo(
            name=name_entry[1] if name_entry else "",
            guild=guild_entry[1] if guild_entry else "",
            camp=camp_entry[1] if camp_entry else "",
            level=level_text,
            found=True,
            items=chosen_items,
        )
        if best is None or score > best[0]:
            best = (score, info)

    return best[1] if best else DetailInfo()


def judge_detail_info(info: DetailInfo, exclude_faction: str = "浩气盟") -> tuple[bool, str]:
    """判定是否邀请。只依据详情框内解析出的阵营与帮会字段。"""
    faction = exclude_faction.strip()
    if info.camp and faction and info.camp == faction:
        return False, f"阵营为{info.camp}"
    if info.guild:
        return False, f"已有帮会[{info.guild}]"
    if not info.found:
        return True, "未识别到有效详情框，按无帮会继续邀请"
    if not info.camp:
        return True, "未识别到阵营信息，按非浩气盟继续邀请"
    return True, "无帮会且非浩气盟"


# ---------- 半透明详情框：按面板颜色模板做颜色隔离与局部重识别 ----------

def _panel_masks(frame_bgr: np.ndarray) -> dict[str, np.ndarray]:
    """生成详情面板三种正文颜色的像素掩码（排除半透明背景透出的浅色场景文字）。"""
    data = frame_bgr.astype(np.int16)
    b, g, r = data[..., 0], data[..., 1], data[..., 2]
    mn = np.minimum(np.minimum(r, g), b)
    mx = np.maximum(np.maximum(r, g), b)
    green = (r <= 45) & (g >= 110) & ((g - r) >= 70) & ((g - b) >= 45)
    orange = (r >= 175) & (g >= 70) & (g <= 190) & (b <= 70) & ((r - g) >= 45)
    white = (mn >= 175) & ((mx - mn) <= 30)
    return {"green": green, "orange": orange, "white": white}


def _find_bands(
    mask: np.ndarray, x0: int, x1: int, y0: int, y1: int
) -> list[tuple[int, int, int, int]]:
    """在指定区域内按行投影找文字行带，返回 [(y0, y1, x0, x1), ...]。"""
    height, width = mask.shape[:2]
    x0, x1 = max(0, int(x0)), min(width, int(x1))
    y0, y1 = max(0, int(y0)), min(height, int(y1))
    if x1 <= x0 or y1 <= y0:
        return []
    sub = mask[y0:y1, x0:x1]
    rows = sub.sum(axis=1)
    runs: list[tuple[int, int]] = []
    start = None
    last = None
    for index, count in enumerate(rows):
        if count >= 2:
            if start is None:
                start = index
            last = index
        elif start is not None and index - last > 1:
            runs.append((start, last + 1))
            start = last = None
    if start is not None:
        runs.append((start, last + 1))

    bands: list[tuple[int, int, int, int]] = []
    for ry0, ry1 in runs:
        if ry1 - ry0 < 5:
            continue
        band = sub[ry0:ry1]
        if int(band.sum()) < 12:
            continue
        cols = band.sum(axis=0)
        xs = np.where(cols > 0)[0]
        if len(xs) == 0:
            continue
        bx0, bx1 = x0 + int(xs[0]), x0 + int(xs[-1]) + 1
        if bx1 - bx0 < 14:
            continue
        bands.append((y0 + int(ry0), y0 + int(ry1), bx0, bx1))
    return bands


def _ocr_masked_band(
    frame_bgr: np.ndarray,
    mask: np.ndarray,
    band: tuple[int, int, int, int],
    ocr_func,
    pad: int = 3,
) -> str:
    """只保留该行带内指定颜色的像素（其余置黑），放大后重新 OCR。"""
    height, width = frame_bgr.shape[:2]
    by0, by1, bx0, bx1 = band
    y0, y1 = max(0, by0 - pad), min(height, by1 + pad)
    x0, x1 = max(0, bx0 - pad), min(width, bx1 + pad)
    crop = frame_bgr[y0:y1, x0:x1]
    if crop.size == 0:
        return ""
    selected = mask[y0:y1, x0:x1]
    masked = np.zeros_like(crop)
    masked[selected] = crop[selected]
    # 放大后轻微加粗，再补黑边留白，避免 DBNet 把孤立细字漏检
    scale = 3.0 if masked.shape[0] < 40 else 2.0
    enlarged = cv2.resize(masked, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    enlarged = cv2.dilate(enlarged, np.ones((3, 3), np.uint8), iterations=1)
    enlarged = cv2.copyMakeBorder(
        enlarged, 20, 20, 20, 20, cv2.BORDER_CONSTANT, value=(0, 0, 0)
    )
    try:
        results = ocr_func(enlarged)
    except Exception:
        return ""
    return "".join(_normalize(getattr(item, "text", "")) for item in results or [])


def _synthetic_item(text: str, band: tuple[int, int, int, int]) -> TextItem:
    y0, y1, x0, x1 = band
    return TextItem(text, [(x0, y0), (x1, y0), (x1, y1), (x0, y1)])


def _recover_by_color_bands(frame_bgr, info: DetailInfo, items, ocr_func) -> DetailInfo:
    if frame_bgr is None or getattr(frame_bgr, "size", 0) == 0 or ocr_func is None:
        return info
    height, width = frame_bgr.shape[:2]

    # 等级行作为详情框锚点：优先橙色“XX级”
    level_candidates = []
    for item in items:
        match = LEVEL_RE.fullmatch(_normalize(item.text))
        if not match:
            continue
        color, _rgb = _text_color(frame_bgr, item)
        level_candidates.append((0 if color == "orange" else 1, item, match.group(1)))
    if not level_candidates:
        return info
    level_candidates.sort(key=lambda entry: entry[0])
    _prio, level_item, level_text = level_candidates[0]
    lx, ly, lw, lh = level_item.rect
    line_h = max(12, lh, lw // 3)
    x0, x1 = max(0, lx - 6), width
    masks = _panel_masks(frame_bgr)

    recovered_items: list[TextItem] = []
    name_band: tuple[int, int, int, int] | None = None

    # 1) 角色名：等级上方最亮的纯绿色文字行（同时用于补全 OCR 漏掉的字，如“令狐”→“令狐狐”）
    top = max(0, int(ly - line_h * 4.2))
    bottom = max(0, ly - 1)
    bands = _find_bands(masks["green"], x0, x1, top, bottom)
    bands.sort(key=lambda band: ly - band[1])
    for band in bands[:4]:
        raw = _ocr_masked_band(frame_bgr, masks["green"], band, ocr_func)
        if not raw:
            continue
        match = NAME_PREFIX_RE.match(raw)
        if match:
            candidate = match.group(1)
        else:
            candidate = re.split(r"[（(【\[]", raw, maxsplit=1)[0]
        candidate = candidate.strip(" ·-|[]［］【】()（）〈〉《》")
        if (
            not candidate
            or not (1 <= len(candidate) <= 20)
            or any(word in candidate for word in ("级", "恶人谷", "浩气盟", "中立"))
        ):
            continue
        # 仅当原来没名字，或局部 OCR 补回了原 OCR 连续漏掉的重复字（如 令狐→令狐狐）时才替换，
        # 避免把掩码重识别误读的括号字符（如“日”）拼进已有名字
        better = not info.name
        if info.name and len(candidate) > len(info.name) and candidate.startswith(info.name):
            tail = candidate[len(info.name):]
            better = bool(tail) and set(tail) == {info.name[-1]}
        if better:
            info.name = candidate
            name_band = band
            recovered_items.append(_synthetic_item(raw, band))
            break

    # 2) 帮会名：等级上方、名字下方的纯白色文字行（无帮会时不存在）
    if not info.guild:
        upper = max(0, int(ly - line_h * 2.4))
        if name_band is not None:
            upper = max(upper, name_band[1])
        for item in info.items:
            ix, iy, iw, ih = item.rect
            if iy + ih <= ly:
                upper = max(upper, iy + ih)
        bands = _find_bands(masks["white"], x0, x1, upper, max(0, ly - 1))
        bands.sort(key=lambda band: ly - band[1])
        for band in bands[:3]:
            raw = _ocr_masked_band(frame_bgr, masks["white"], band, ocr_func)
            guild = _extract_guild(raw)
            if guild:
                info.guild = guild
                recovered_items.append(_synthetic_item(raw, band))
                break

    # 3) 阵营名：等级下方的橙色文字行（黄色提示行已被橙色掩码排除）
    if not info.camp:
        top = min(height, ly + lh + 1)
        bottom = min(height, int(ly + lh + line_h * 4.2))
        bands = _find_bands(masks["orange"], x0, x1, top, bottom)
        bands.sort(key=lambda band: band[0] - (ly + lh))
        for band in bands[:3]:
            raw = _ocr_masked_band(frame_bgr, masks["orange"], band, ocr_func)
            if not raw:
                continue
            camp = next((name for name in CAMPS if name in raw), "")
            if camp:
                info.camp = camp
                recovered_items.append(_synthetic_item(raw, band))
                break

    if recovered_items:
        info.found = True
        info.level = info.level or level_text
        existing = list(info.items)
        if all(item is not level_item for item in existing):
            existing.append(level_item)
        info.items = sorted(existing + recovered_items, key=lambda it: (it.rect[1], it.rect[0]))
    return info


def parse_detail_box(
    frame_bgr: np.ndarray,
    items: Sequence[TextItem],
    exclude_faction: str = "浩气盟",
    ocr_func=None,
) -> DetailInfo:
    """只从详情背景框内解析字段；缺失角色名/阵营时按面板颜色掩码局部重识别补齐。"""
    info = _parse_primary(frame_bgr, items, exclude_faction)
    if ocr_func is not None:
        info = _recover_by_color_bands(frame_bgr, info, items, ocr_func)
    return info
