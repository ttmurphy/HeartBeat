"""抉择事件的 OCR、题库查询和选项点击 CustomAction。"""

from __future__ import annotations

import re

import numpy as np
from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_action import CustomAction

from agent.choice.bank import QUESTION_BANK_PATH, append_unknown_question, load_question_bank
from agent.choice.utils import correct_option, find_question, match_answer_option
from agent.common.ad import screenshot_without_ad
from agent.treasure.utils import normalize_box


OPTION_CENTERS = {
    1: (362, 625),
    2: (360, 732),
}


def _log(message: str) -> None:
    """输出带抉择事件前缀的日志，方便补充和排查题库。"""

    print(f"[ChoiceEvent] {message}", flush=True)


def _screenshot(context: Context) -> np.ndarray:
    """获取已自动关闭随机广告的 720×1280 基准截图。"""

    return screenshot_without_ad(context)


def _ocr_text(context: Context, node_name: str, image: np.ndarray) -> str:
    """按识别框顺序合并 OCR 结果，并移除选项左侧固定的 C1/C2 标签。"""

    detail = context.run_recognition(node_name, image)
    if detail is None or not detail.hit:
        return ""

    results = detail.filtered_results or detail.all_results
    fragments: list[tuple[int, int, str]] = []
    for result in results:
        text = str(getattr(result, "text", "")).strip()
        # OCR 可能把左侧 C1/C2 标签与选项正文识别成同一段，统一移除该前缀。
        text = re.sub(r"^[Cc][12][\s:：.、-]*", "", text).strip()
        if not text:
            continue
        x, y, _, _ = normalize_box(result.box)
        fragments.append((y, x, text))
    fragments.sort(key=lambda item: (item[0], item[1]))
    return "".join(fragment[2] for fragment in fragments)


def _click_option(context: Context, option: int) -> bool:
    """点击题库指定选项的固定中心坐标。"""

    job = context.tasker.controller.post_click(*OPTION_CENTERS[option]).wait()
    return job.succeeded


@AgentServer.custom_action("choice_event_handler")
class ChoiceEventHandler(CustomAction):
    """识别当前题目和选项，并根据用户题库点击正确答案。"""

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        """完成一次题库查询；未知题目时输出日志并交由 Pipeline 停止任务。"""

        try:
            image = _screenshot(context)
            question = _ocr_text(context, "ChoiceQuestionOCR", image)
            option1 = _ocr_text(context, "ChoiceOption1OCR", image)
            option2 = _ocr_text(context, "ChoiceOption2OCR", image)
            _log(f"question={question!r} option1={option1!r} option2={option2!r}")

            entry, score = find_question(question, load_question_bank())
            if entry is None:
                added = append_unknown_question(question, option1, option2)
                state = "已自动录入" if added else "题库中已存在"
                _log(f"未知题目{state}（最佳匹配度 {score:.3f}）")
                _log(f"请在 {QUESTION_BANK_PATH} 中填写 correct_answer 后重新运行任务")
                return False

            # 兼容旧题库的固定序号；新题库优先保存答案文字，以适应选项顺序变化。
            if "correct_option" in entry:
                option = correct_option(entry)
                _log(f"matched question with score={score:.3f}, use fixed option {option}")
            else:
                correct_answer = str(entry.get("correct_answer", "")).strip()
                if not correct_answer:
                    _log(f"当前题目已录入但 correct_answer 为空，请编辑 {QUESTION_BANK_PATH} 后重新运行任务")
                    return False
                option, answer_scores = match_answer_option(correct_answer, option1, option2)
                _log(
                    f"matched question score={score:.3f}, answer={correct_answer!r}, "
                    f"option scores=({answer_scores[0]:.3f}, {answer_scores[1]:.3f})"
                )
                if option is None:
                    _log("答案与两个选项的匹配结果不可靠，停止任务以避免误选")
                    return False

            _log(f"click option {option}")
            return _click_option(context, option)
        except Exception as error:
            _log(f"handler failed: {error}")
            return False
