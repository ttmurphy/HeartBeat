"""动态设置当前页面可用最大体力倍率的 Maa CustomAction。"""

from __future__ import annotations

import random
import time

import numpy as np
from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_action import CustomAction

from agent.common.ad import screenshot_without_ad
from agent.stamina.utils import parse_multiplier


MULTIPLIER_POINT = (427, 1133)
CLICK_DELAY_RANGE = (1.0, 1.5)
OCR_RETRY_COUNT = 3
MAX_DISCOVERY_CLICKS = 10
MAX_RESTORE_CLICKS = 10


def _log(message: str) -> None:
    """输出带倍率模块前缀的日志，方便实机排查。"""

    print(f"[StaminaMultiple] {message}", flush=True)


def _is_stopping(context: Context) -> bool:
    """检查宿主任务是否正在停止。"""

    return context.tasker.stopping or not context.tasker.running


def _screenshot(context: Context) -> np.ndarray:
    """获取已自动关闭随机广告的 720×1280 基准截图。"""

    return screenshot_without_ad(context)


def _read_multiplier(context: Context) -> int | None:
    """调用公共 OCR 节点读取倍率，短暂重试以避开点击动画。"""

    for _ in range(OCR_RETRY_COUNT):
        if _is_stopping(context):
            return None
        detail = context.run_recognition("AutoStaminaMultipleOCR", _screenshot(context))
        if detail is not None:
            results = detail.filtered_results or detail.all_results or []
            texts = [str(getattr(result, "text", "")).strip() for result in results]
            for text in texts:
                value = parse_multiplier(text)
                if value is not None:
                    _log(f"OCR text={text!r}, multiplier={value}")
                    return value
            if texts:
                _log(f"unparsed OCR texts={texts!r}")
        time.sleep(0.2)
    return None


def _click_multiplier(context: Context) -> bool:
    """点击倍率按钮并等待 1–1.5 秒，使数值和动画稳定。"""

    job = context.tasker.controller.post_click(*MULTIPLIER_POINT).wait()
    if not job.succeeded:
        return False
    time.sleep(random.uniform(*CLICK_DELAY_RANGE))
    return True


def _restore_multiplier(context: Context, current: int, target: int) -> bool:
    """倍率回绕后继续点击，直到恢复到本轮观测到的最大值。"""

    _log(f"restore multiplier from X{current} to observed maximum X{target}")
    for _ in range(MAX_RESTORE_CLICKS):
        if _is_stopping(context):
            return False
        if current == target:
            return True
        if not _click_multiplier(context):
            return False
        next_value = _read_multiplier(context)
        if next_value is None:
            return False
        current = next_value
    return current == target


@AgentServer.custom_action("set_max_stamina_multiple")
class SetMaxStaminaMultiple(CustomAction):
    """发现当前倍率循环的最大值，并确保最终停留在该倍率。"""

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        """通过数值回绕或点击后不变化判断动态最大倍率。"""

        try:
            current = _read_multiplier(context)
            if current is None:
                raise RuntimeError("unable to read initial stamina multiplier")
            observed = {current}

            for _ in range(MAX_DISCOVERY_CLICKS):
                if _is_stopping(context):
                    return False
                if not _click_multiplier(context):
                    raise RuntimeError("failed to click stamina multiplier")
                next_value = _read_multiplier(context)
                if next_value is None:
                    raise RuntimeError("unable to read stamina multiplier after click")

                # 最大值按钮可能保持不变，也可能在下一次点击时回绕到较小倍率。
                if next_value == current:
                    _log(f"multiplier stopped changing at X{current}")
                    return True
                if next_value < current:
                    maximum = max(observed)
                    _log(f"multiplier wrapped from X{current} to X{next_value}; maximum is X{maximum}")
                    return _restore_multiplier(context, next_value, maximum)

                observed.add(next_value)
                current = next_value

            raise RuntimeError(f"multiplier cycle was not found; observed={sorted(observed)}")
        except Exception as error:
            _log(f"handler failed: {error}")
            return False
