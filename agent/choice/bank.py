"""抉择事件题库的读取、去重和安全写入工具。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from agent.choice.utils import normalize_text


QUESTION_BANK_PATH = Path(__file__).with_name("questions.json")


def load_question_bank(path: Path = QUESTION_BANK_PATH) -> list[dict[str, Any]]:
    """读取题库，并只返回 questions 数组中的对象条目。"""

    with path.open("r", encoding="utf-8") as file:
        data = json.load(file)
    questions = data.get("questions", [])
    if not isinstance(questions, list):
        raise ValueError(f"{path}: questions must be an array")
    return [entry for entry in questions if isinstance(entry, dict)]


def append_unknown_question(
    question: str,
    option1: str,
    option2: str,
    path: Path = QUESTION_BANK_PATH,
) -> bool:
    """将未知题目和选项追加到题库；规范化题目重复时不再写入。"""

    question = question.strip()
    options = [option1.strip(), option2.strip()]
    if not question or not all(options):
        raise ValueError("question and both options are required before recording")

    with path.open("r", encoding="utf-8") as file:
        data = json.load(file)
    if not isinstance(data, dict):
        raise ValueError(f"{path}: root value must be an object")

    questions = data.get("questions")
    if not isinstance(questions, list):
        raise ValueError(f"{path}: questions must be an array")

    normalized_question = normalize_text(question)
    for entry in questions:
        if isinstance(entry, dict) and normalize_text(str(entry.get("question", ""))) == normalized_question:
            return False

    questions.append(
        {
            "question": question,
            "options": options,
            "correct_answer": "",
        }
    )

    # 先写入同目录临时文件，再原子替换题库，避免进程中断留下半截 JSON。
    temporary_path = path.with_name(f"{path.name}.tmp")
    with temporary_path.open("w", encoding="utf-8", newline="\n") as file:
        json.dump(data, file, ensure_ascii=False, indent=4)
        file.write("\n")
    temporary_path.replace(path)
    return True
