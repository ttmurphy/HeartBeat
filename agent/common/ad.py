"""自动刷体力期间的广告关闭与无广告截图工具。"""

from __future__ import annotations

import random
import time

import numpy as np
from maa.context import Context


AD_CLOSE_NODE = "AutoStaminaCloseAd"
AD_CLOSE_RETRY_COUNT = 3
AD_CLOSE_WAIT_SECONDS = 0.5
AD_CLICK_REGION = (142, 1168, 422, 112)


def _log(message: str) -> None:
    """输出统一广告处理日志，方便确认弹窗是否被自动关闭。"""

    print(f"[GlobalAd] {message}", flush=True)


def capture_screen(context: Context) -> np.ndarray:
    """同步获取一张 720×1280 基准截图，供无需广告探测的高频流程复用。"""

    job = context.tasker.controller.post_screencap().wait()
    if not job.succeeded:
        raise RuntimeError("failed to capture screen")
    image = job.get()
    if image is None or image.size == 0:
        raise RuntimeError("captured an empty screen")
    return image


def _close_ad(context: Context, image: np.ndarray) -> bool:
    """识别广告关闭按钮，命中后点击用户指定的底部安全区域。"""

    detail = context.run_recognition(AD_CLOSE_NODE, image)
    if detail is None or not detail.hit:
        return False
    x, y, width, height = AD_CLICK_REGION
    point = (
        random.randint(x, x + width - 1),
        random.randint(y, y + height - 1),
    )
    job = context.tasker.controller.post_click(*point).wait()
    if not job.succeeded:
        raise RuntimeError(f"failed to skip ad at {point}")
    _log(f"detected close icon and clicked skip region at {point}")
    return True


def screenshot_without_ad(context: Context) -> np.ndarray:
    """截图前置处理广告；关闭后重新截图，最多连续处理三个弹窗。"""

    latest = capture_screen(context)
    for _ in range(AD_CLOSE_RETRY_COUNT):
        if context.tasker.stopping or not context.tasker.running:
            return latest
        if not _close_ad(context, latest):
            return latest
        time.sleep(AD_CLOSE_WAIT_SECONDS)
        latest = capture_screen(context)
    return latest
