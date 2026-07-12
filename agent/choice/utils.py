"""抉择事件题库文本规范化和模糊匹配工具。"""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from typing import Any, Iterable


def normalize_text(text: str) -> str:
    """统一全半角并移除空白、标点，降低 OCR 格式差异对题库匹配的影响。"""

    normalized = unicodedata.normalize("NFKC", text)
    return re.sub(r"[\W_]+", "", normalized, flags=re.UNICODE).lower()


def find_question(
    question: str,
    entries: Iterable[dict[str, Any]],
    minimum_score: float = 0.82,
) -> tuple[dict[str, Any] | None, float]:
    """优先精确匹配规范化题目，否则返回达到阈值的最佳模糊匹配。"""

    normalized_question = normalize_text(question)
    best_entry: dict[str, Any] | None = None
    best_score = 0.0

    for entry in entries:
        candidate = normalize_text(str(entry.get("question", "")))
        if not candidate:
            continue
        score = SequenceMatcher(None, normalized_question, candidate).ratio()
        if score > best_score:
            best_entry = entry
            best_score = score
        if score == 1.0:
            break

    if best_score < minimum_score:
        return None, best_score
    return best_entry, best_score


def correct_option(entry: dict[str, Any]) -> int:
    """读取并校验旧格式题库中的正确选项编号。"""

    option = int(entry.get("correct_option", 0))
    if option not in (1, 2):
        raise ValueError("correct_option must be 1 or 2")
    return option


def match_answer_option(
    correct_answer: str,
    option1: str,
    option2: str,
    minimum_score: float = 0.82,
    minimum_margin: float = 0.08,
) -> tuple[int | None, tuple[float, float]]:
    """将答案文本与两个 OCR 选项比较，结果不可靠时拒绝猜测。"""

    answer = normalize_text(correct_answer)
    options = (normalize_text(option1), normalize_text(option2))
    if not answer or not all(options):
        return None, (0.0, 0.0)

    # 规范化后完全一致时直接采用，避免短文本被模糊分数干扰。
    exact_matches = [index + 1 for index, option in enumerate(options) if option == answer]
    if len(exact_matches) == 1:
        scores = tuple(1.0 if option == answer else SequenceMatcher(None, answer, option).ratio() for option in options)
        return exact_matches[0], scores

    scores = tuple(SequenceMatcher(None, answer, option).ratio() for option in options)
    best_index = 0 if scores[0] >= scores[1] else 1
    margin = abs(scores[0] - scores[1])
    if scores[best_index] >= minimum_score and margin >= minimum_margin:
        return best_index + 1, scores

    # 短选项错一个汉字时分数可能只有 0.75；仅在另一项明显不相似时接受，避免盲猜。
    if scores[best_index] >= 0.70 and margin >= 0.25:
        return best_index + 1, scores
    return None, scores
