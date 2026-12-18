"""OCR 适配层。

默认使用 RapidOCR（本地 ONNX 模型，无需联网）；任何识别失败都转化为
可处理的异常或空结果，不让监视线程崩溃。
"""
from __future__ import annotations

from typing import Optional

import numpy as np

from .models import TextItem


class OCRUnavailable(RuntimeError):
    pass


class OCRBackend:
    def __init__(self, backend: str = "auto"):
        self.requested = backend
        self.engine = None
        self.name = "none"
        self.error: Optional[str] = None
        if backend == "none":
            return
        try:
            from rapidocr_onnxruntime import RapidOCR  # type: ignore

            self.engine = RapidOCR()
            self.name = "rapidocr"
        except Exception as exc:  # 依赖缺失/模型损坏时仍允许启动 UI
            self.error = str(exc)
            if backend == "rapidocr":
                raise OCRUnavailable(f"RapidOCR 初始化失败：{exc}") from exc

    @property
    def available(self) -> bool:
        return self.engine is not None

    def recognize(self, image_bgr: np.ndarray) -> list[TextItem]:
        if self.engine is None:
            return []
        try:
            result, _elapse = self.engine(image_bgr)
        except Exception as exc:
            raise RuntimeError(f"OCR 识别失败：{exc}") from exc
        if not result:
            return []
        items: list[TextItem] = []
        for entry in result:
            try:
                box, text, score = entry[0], str(entry[1]), float(entry[2])
                if not text.strip():
                    continue
                items.append(TextItem(text=text.strip(), box=box, score=score))
            except (IndexError, TypeError, ValueError):
                continue
        return items
