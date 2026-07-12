"""体力倍率文本解析工具。"""

from __future__ import annotations

import re
import unicodedata


MULTIPLIER_PATTERN = re.compile(r"[xX×]\s*(\d+)")


def parse_multiplier(text: str) -> int | None:
    """从 OCR 文本中解析 X1、x3 或 ×5 格式的正整数倍率。"""

    normalized = unicodedata.normalize("NFKC", text)
    match = MULTIPLIER_PATTERN.search(normalized)
    if match is None:
        return None
    value = int(match.group(1))
    return value if value > 0 else None
