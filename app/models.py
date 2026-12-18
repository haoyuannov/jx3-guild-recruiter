"""跨模块共享的数据结构。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence


@dataclass
class TextItem:
    """OCR 识别结果：文本、四边形框（区域坐标）、置信度。"""

    text: str
    box: Sequence[tuple[float, float]]
    score: float = 1.0

    @property
    def rect(self) -> tuple[int, int, int, int]:
        xs = [float(p[0]) for p in self.box]
        ys = [float(p[1]) for p in self.box]
        x, y = int(min(xs)), int(min(ys))
        return x, y, max(1, int(max(xs) - x)), max(1, int(max(ys) - y))

    @property
    def center(self) -> tuple[int, int]:
        x, y, w, h = self.rect
        return x + w // 2, y + h // 2
