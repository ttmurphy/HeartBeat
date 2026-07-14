"""寻找宝藏事件的同步 Maa CustomAction 实现。"""

from __future__ import annotations

import random
import time
from typing import Iterable

import numpy as np
from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_action import CustomAction

from agent.common.ad import capture_screen
from agent.treasure.utils import (
    OTHER_REWARD_SEQUENCE,
    GridCell,
    build_grid,
    map_unopened_cells,
    newly_claimed,
    normalize_box,
    orthogonal_neighbors,
)


CLAIMED_NODES = {
    "high": "TreasureRegularHighClaimed",
    "medium": "TreasureRegularMediumClaimed",
    "low": "TreasureRegularLowClaimed",
}
UNCLAIMED_NODES = {
    "high": "TreasureRegularHighUnclaimed",
    "medium": "TreasureRegularMediumUnclaimed",
    "low": "TreasureRegularLowUnclaimed",
}
TREASURE_REGION = (40, 654, 634, 557)
STABLE_INTERVAL_SECONDS = 0.1
STABLE_REQUIRED_FRAMES = 2
STABLE_DIFFERENCE_THRESHOLD = 2.0
STABLE_TIMEOUT_SECONDS = 2.0
MAX_RANDOM_ATTEMPTS_PER_CELL = 2
SearchResult = tuple[bool, np.ndarray, set[str], set[str]]


class TreasureEventCompleted(Exception):
    """表示宝藏事件已完成，应立即结束 Agent 并交给 Pipeline 处理当前页面。"""


def _log(message: str) -> None:
    """输出带事件前缀的日志，便于 Maa Client 终端定位问题。"""

    print(f"[TreasureEvent] {message}", flush=True)


def _is_stopping(context: Context) -> bool:
    """检查宿主是否正在停止任务，避免自定义循环阻塞退出。"""

    return context.tasker.stopping or not context.tasker.running


def _screenshot(context: Context) -> np.ndarray:
    """直接获取 720×1280 基准截图，避免事件内部每帧重复探测广告。"""

    return capture_screen(context)


def _recognition_detail(context: Context, node_name: str, image: np.ndarray):
    """在同一截图上运行指定识别节点并返回完整结果。"""

    return context.run_recognition(node_name, image)


def _recognition_hit(context: Context, node_name: str, image: np.ndarray) -> bool:
    """返回指定 Pipeline 识别节点是否命中。"""

    detail = _recognition_detail(context, node_name, image)
    return detail is not None and detail.hit


def _completion_reason(context: Context, image: np.ndarray) -> str | None:
    """一次 IPC 识别普通结算、宝石大盗弹窗或已恢复的体力条。"""

    return "completion screen" if _recognition_hit(context, "TreasureEventCompleted", image) else None


def _recognition_boxes(
    context: Context,
    node_name: str,
    image: np.ndarray,
) -> list[tuple[int, int, int, int]]:
    """取得模板匹配过滤后的全部矩形框，用于建立格子映射。"""

    detail = _recognition_detail(context, node_name, image)
    if detail is None or not detail.hit:
        return []
    results = detail.filtered_results or detail.all_results
    return [normalize_box(result.box) for result in results if result.box is not None]


def _reward_state(
    context: Context,
    image: np.ndarray,
    previous_claimed: set[str] | None = None,
    previous_unclaimed: set[str] | None = None,
) -> tuple[set[str], set[str]]:
    """复用不可逆奖励状态，只识别尚可能变化的模板以减少 IPC 次数。"""

    claimed = set(previous_claimed or ())
    unclaimed = set(previous_unclaimed or ())
    for name in CLAIMED_NODES:
        if name in claimed:
            continue
        if name in unclaimed:
            if _recognition_hit(context, CLAIMED_NODES[name], image):
                unclaimed.remove(name)
                claimed.add(name)
            continue
        if _recognition_hit(context, UNCLAIMED_NODES[name], image):
            unclaimed.add(name)
        elif _recognition_hit(context, CLAIMED_NODES[name], image):
            claimed.add(name)
    return claimed, unclaimed


def _crop_region(image: np.ndarray, region: tuple[int, int, int, int]) -> np.ndarray:
    """按 Maa 的 [x, y, width, height] 格式裁剪截图区域。"""

    x, y, width, height = region
    return image[y : y + height, x : x + width]


def _wait_for_stable_screen(context: Context) -> np.ndarray:
    """等待宝藏区域连续两帧稳定，最长等待两秒。"""

    latest = _screenshot(context)
    previous = _crop_region(latest, TREASURE_REGION).astype(np.int16)
    stable_frames = 0
    deadline = time.monotonic() + STABLE_TIMEOUT_SECONDS

    while time.monotonic() < deadline:
        if _is_stopping(context):
            return latest
        time.sleep(STABLE_INTERVAL_SECONDS)
        latest = _screenshot(context)
        current = _crop_region(latest, TREASURE_REGION).astype(np.int16)
        difference = float(np.mean(np.abs(current - previous)))
        stable_frames = stable_frames + 1 if difference <= STABLE_DIFFERENCE_THRESHOLD else 0
        if stable_frames >= STABLE_REQUIRED_FRAMES:
            return latest
        previous = current
    return latest


def _click(context: Context, point: tuple[int, int]) -> bool:
    """同步点击指定坐标并返回控制器动作是否成功。"""

    job = context.tasker.controller.post_click(*point).wait()
    return job.succeeded


def _log_state(claimed: set[str], unclaimed: set[str], unopened_count: int) -> None:
    """记录奖励状态与剩余未开启格数量，方便实机调试。"""

    _log(
        "claimed=%s unclaimed=%s unopened=%d"
        % (sorted(claimed), sorted(unclaimed), unopened_count)
    )


def _available_cells(
    context: Context,
    image: np.ndarray,
    grid: dict[tuple[int, int], GridCell],
) -> dict[tuple[int, int], tuple[int, int]]:
    """返回当前仍可点击的逻辑格及其最新识别中心。"""

    boxes = _recognition_boxes(context, "TreasureUnopened", image)
    return map_unopened_cells(grid, boxes)


def _click_cell(
    context: Context,
    grid: dict[tuple[int, int], GridCell],
    key: tuple[int, int],
    image: np.ndarray,
    claimed: set[str],
    unclaimed: set[str],
    available_cells: dict[tuple[int, int], tuple[int, int]] | None = None,
) -> tuple[np.ndarray, set[str], set[str]] | None:
    """重新确认格子仍未开启后点击，并返回稳定画面的奖励状态。"""

    available = available_cells if available_cells is not None else _available_cells(context, image, grid)
    point = available.get(key)
    if point is None:
        _log(f"skip opened or missing cell {key}")
        return None
    _log(f"click cell {key} at {point}")
    if not _click(context, point):
        raise RuntimeError(f"failed to click treasure cell {key}")
    latest = _wait_for_stable_screen(context)
    # 完成画面不再包含奖励状态和宝藏格，必须先于后续统计识别。
    completion_reason = _completion_reason(context, latest)
    if completion_reason is not None:
        raise TreasureEventCompleted(completion_reason)
    current_claimed, current_unclaimed = _reward_state(context, latest, claimed, unclaimed)
    _log_state(current_claimed, current_unclaimed, max(0, len(available) - 1))
    return latest, current_claimed, current_unclaimed


def _try_high_sequence(
    context: Context,
    grid: dict[tuple[int, int], GridCell],
    high_cell: tuple[int, int],
    baseline: set[str],
    image: np.ndarray,
    claimed: set[str],
    unclaimed: set[str],
) -> SearchResult:
    """围绕当前高级奖励点击正交邻格；边缘和角落会自动减少无效坐标。"""

    sequence = orthogonal_neighbors(high_cell)
    _log(f"use high reward sequence around {high_cell}: {sequence}")
    latest = image
    current_claimed = set(claimed)
    current_unclaimed = set(unclaimed)
    for key in sequence:
        if _is_stopping(context):
            return False, latest, current_claimed, current_unclaimed
        result = _click_cell(
            context,
            grid,
            key,
            latest,
            current_claimed,
            current_unclaimed,
        )
        if result is None:
            continue
        latest, current_claimed, current_unclaimed = result
        added = newly_claimed(baseline, current_claimed)
        if added:
            _log(f"new reward claimed after high sequence: {sorted(added)}")
            return True, latest, current_claimed, current_unclaimed
    return False, latest, current_claimed, current_unclaimed


def _try_search_sequence(
    context: Context,
    grid: dict[tuple[int, int], GridCell],
    baseline: set[str],
    sequence: Iterable[tuple[int, int]],
    image: np.ndarray,
    claimed: set[str],
    unclaimed: set[str],
) -> SearchResult:
    """按普通序列寻找奖励；任一候选开出高级时立即切换其邻格序列。"""

    latest = image
    current_claimed = set(claimed)
    current_unclaimed = set(unclaimed)
    for key in sequence:
        if _is_stopping(context):
            return False, latest, current_claimed, current_unclaimed
        result = _click_cell(
            context,
            grid,
            key,
            latest,
            current_claimed,
            current_unclaimed,
        )
        if result is None:
            continue
        latest, current_claimed, current_unclaimed = result
        added = newly_claimed(baseline, current_claimed)
        if "high" in added:
            return _try_high_sequence(
                context,
                grid,
                key,
                current_claimed,
                latest,
                current_claimed,
                current_unclaimed,
            )
        if added:
            _log(f"new reward claimed: {sorted(added)}")
            return True, latest, current_claimed, current_unclaimed
    return False, latest, current_claimed, current_unclaimed


def _random_fill(
    context: Context,
    grid: dict[tuple[int, int], GridCell],
    baseline: set[str],
    image: np.ndarray,
    claimed: set[str],
    unclaimed: set[str],
) -> SearchResult:
    """固定序列耗尽后随机补点，高级奖励仍会动态切换邻格序列。"""

    latest = image
    current_claimed = set(claimed)
    current_unclaimed = set(unclaimed)
    attempts: dict[tuple[int, int], int] = {}
    while not _is_stopping(context):
        available = _available_cells(context, latest, grid)
        candidates = [key for key in available if attempts.get(key, 0) < MAX_RANDOM_ATTEMPTS_PER_CELL]
        if not candidates:
            _log("no clickable unopened treasure remains, but no new reward was detected")
            return False, latest, current_claimed, current_unclaimed
        key = random.choice(candidates)
        attempts[key] = attempts.get(key, 0) + 1
        result = _click_cell(
            context,
            grid,
            key,
            latest,
            current_claimed,
            current_unclaimed,
            available,
        )
        if result is None:
            continue
        latest, current_claimed, current_unclaimed = result
        added = newly_claimed(baseline, current_claimed)
        if "high" in added:
            return _try_high_sequence(
                context,
                grid,
                key,
                current_claimed,
                latest,
                current_claimed,
                current_unclaimed,
            )
        if added:
            _log(f"new reward claimed: {sorted(added)}")
            return True, latest, current_claimed, current_unclaimed
    return False, latest, current_claimed, current_unclaimed


@AgentServer.custom_action("treasure_event_handler")
class TreasureEventHandler(CustomAction):
    """处理一次寻找宝藏事件，成功后由 Pipeline 返回外层事件监听。"""

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        """执行奖励保护、动态高级邻格搜索和随机补点。"""

        try:
            image = _screenshot(context)
            # 若 Pipeline 在结算动画或主页面恢复期间重入，直接结束宝藏处理。
            completion_reason = _completion_reason(context, image)
            if completion_reason is not None:
                raise TreasureEventCompleted(completion_reason)
            initial_claimed, initial_unclaimed = _reward_state(context, image)
            if "high" not in initial_claimed and "high" not in initial_unclaimed:
                _log("出现高级宝藏奖励请自行处理后继续~")
                return False

            initial_boxes = _recognition_boxes(context, "TreasureUnopened", image)
            grid = build_grid(initial_boxes)
            available = map_unopened_cells(grid, initial_boxes)
            _log_state(initial_claimed, initial_unclaimed, len(available))

            # 首次进入优先点击 2,2；重入时中心已开启则从剩余普通序列继续。
            if (2, 2) in available:
                result = _click_cell(
                    context,
                    grid,
                    (2, 2),
                    image,
                    initial_claimed,
                    initial_unclaimed,
                    available,
                )
                if result is None:
                    return False
                image, claimed, unclaimed = result
                if "high" in newly_claimed(initial_claimed, claimed):
                    succeeded, image, claimed, unclaimed = _try_high_sequence(
                        context,
                        grid,
                        (2, 2),
                        claimed,
                        image,
                        claimed,
                        unclaimed,
                    )
                else:
                    succeeded, image, claimed, unclaimed = _try_search_sequence(
                        context,
                        grid,
                        claimed,
                        OTHER_REWARD_SEQUENCE,
                        image,
                        claimed,
                        unclaimed,
                    )
            else:
                claimed = initial_claimed
                unclaimed = initial_unclaimed
                succeeded, image, claimed, unclaimed = _try_search_sequence(
                    context,
                    grid,
                    initial_claimed,
                    OTHER_REWARD_SEQUENCE,
                    image,
                    claimed,
                    unclaimed,
                )

            if not succeeded:
                # 固定序列已返回最新状态，可直接作为随机补点基线，避免再次全量识别。
                succeeded, image, claimed, unclaimed = _random_fill(
                    context,
                    grid,
                    claimed,
                    image,
                    claimed,
                    unclaimed,
                )
            return succeeded
        except TreasureEventCompleted as completed:
            _log(f"treasure event completed by {completed}; hand off to Pipeline")
            return True
        except Exception as error:
            _log(f"handler failed: {error}")
            return False
