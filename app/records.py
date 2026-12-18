"""邀请次数记录：按角色名持久化累计邀请次数。"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

from .config import DATA_DIR

COUNTS_PATH = DATA_DIR / "invite_counts.json"


class InviteCounter:
    def __init__(self, path: Path = COUNTS_PATH):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._counts: dict[str, int] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self._counts = {
                    str(k): int(v) for k, v in raw.items() if str(k).strip() and isinstance(v, (int, float))
                }
        except Exception:
            self._counts = {}

    def _save(self) -> None:
        payload = json.dumps(self._counts, ensure_ascii=False, indent=2)
        fd, tmp = tempfile.mkstemp(prefix="counts-", suffix=".json", dir=str(self.path.parent))
        try:
            with open(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
            Path(tmp).replace(self.path)
        finally:
            Path(tmp).unlink(missing_ok=True)

    def count(self, name: str) -> int:
        key = (name or "").strip()
        if not key:
            return 0
        return int(self._counts.get(key, 0))

    def increment(self, name: str) -> int:
        key = (name or "").strip()
        if not key:
            return 0
        self._counts[key] = int(self._counts.get(key, 0)) + 1
        self._save()
        return self._counts[key]

    def clear(self) -> None:
        self._counts.clear()
        self._save()

    def all_counts(self) -> dict[str, int]:
        return dict(self._counts)
