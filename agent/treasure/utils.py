"""寻找宝藏事件中与 Maa SDK 无关的网格和状态计算工具。"""

from __future__ import annotations

from dataclasses import dataclass
from math import dist
from typing import Any, Iterable


OTHER_REWARD_SEQUENCE = ((2, 3), (1, 1), (1, 4), (3, 1), (3, 4))
GRID_ROW_COUNT = 3
GRID_COLUMN_COUNT = 4

# 720×1280 基准画面中的宝藏格中心；用于任务重入时从部分未开启格恢复完整网格。
GRID_X_CENTERS = (150, 290, 430, 570)
GRID_Y_CENTERS = (783, 937, 1092)


@dataclass(frozen=True)
class GridCell:
    """一个宝藏格的逻辑行列与实际屏幕中心坐标。"""

    row: int
    column: int
    x: int
    y: int


def normalize_box(box: Any) -> tuple[int, int, int, int]:
    """兼容 Maa SDK 返回的 Rect 对象以及 list/tuple 矩形框。"""

    if all(hasattr(box, attribute) for attribute in ("x", "y", "w", "h")):
        return int(box.x), int(box.y), int(box.w), int(box.h)

    values = list(box)
    if len(values) != 4:
        raise ValueError(f"expected a four-value recognition box, got {values!r}")
    return tuple(int(value) for value in values)


def box_center(box: tuple[int, int, int, int]) -> tuple[int, int]:
    """将 Maa 返回的矩形框转换为可点击的中心坐标。"""

    x, y, width, height = box
    return round(x + width / 2), round(y + height / 2)


def deduplicate_boxes(
    boxes: Iterable[tuple[int, int, int, int]],
    minimum_center_distance: float = 30,
) -> list[tuple[int, int, int, int]]:
    """按中心距离合并模板匹配产生的重复结果框。"""

    unique: list[tuple[int, int, int, int]] = []
    for box in sorted(boxes, key=lambda item: (item[1], item[0])):
        center = box_center(box)
        if all(dist(center, box_center(existing)) >= minimum_center_distance for existing in unique):
            unique.append(box)
    return unique


def _canonical_grid() -> dict[tuple[int, int], GridCell]:
    """创建固定分辨率下的完整 3×4 网格。"""

    return {
        (row, column): GridCell(row, column, x, y)
        for row, y in enumerate(GRID_Y_CENTERS, start=1)
        for column, x in enumerate(GRID_X_CENTERS, start=1)
    }


def build_grid(boxes: Iterable[tuple[int, int, int, int]]) -> dict[tuple[int, int], GridCell]:
    """从完整首屏或任务重入后的部分未开启格建立稳定的 3×4 网格。"""

    unique = deduplicate_boxes(boxes)
    if not unique:
        raise ValueError("no unopened treasure box was recognized")

    if len(unique) == GRID_ROW_COUNT * GRID_COLUMN_COUNT:
        centers = sorted((box_center(box) for box in unique), key=lambda point: (point[1], point[0]))
        grid: dict[tuple[int, int], GridCell] = {}
        for row_index in range(GRID_ROW_COUNT):
            row = sorted(
                centers[row_index * GRID_COLUMN_COUNT : (row_index + 1) * GRID_COLUMN_COUNT],
                key=lambda point: point[0],
            )
            if max(point[1] for point in row) - min(point[1] for point in row) > 60:
                raise ValueError(f"treasure row {row_index + 1} is not horizontally aligned")
            for column_index, (x, y) in enumerate(row, start=1):
                grid[(row_index + 1, column_index)] = GridCell(row_index + 1, column_index, x, y)
        return grid

    # 宝藏页仍存在时 Pipeline 可能再次调用 Agent，此时用基准坐标补全已打开的格子。
    grid = _canonical_grid()
    mapped = map_unopened_cells(grid, unique)
    if len(mapped) != len(unique):
        raise ValueError(
            f"failed to map partial treasure grid: recognized {len(unique)}, mapped {len(mapped)}"
        )
    return grid


def map_unopened_cells(
    grid: dict[tuple[int, int], GridCell],
    boxes: Iterable[tuple[int, int, int, int]],
    maximum_distance: float = 85,
) -> dict[tuple[int, int], tuple[int, int]]:
    """把当前仍未开启的模板结果关联回固定逻辑网格。"""

    result: dict[tuple[int, int], tuple[int, int]] = {}
    for box in deduplicate_boxes(boxes):
        center = box_center(box)
        nearest_key, nearest_cell = min(
            grid.items(),
            key=lambda item: dist(center, (item[1].x, item[1].y)),
        )
        if dist(center, (nearest_cell.x, nearest_cell.y)) <= maximum_distance:
            result[nearest_key] = center
    return result


def orthogonal_neighbors(
    center: tuple[int, int],
    row_count: int = GRID_ROW_COUNT,
    column_count: int = GRID_COLUMN_COUNT,
) -> tuple[tuple[int, int], ...]:
    """按上、左、下、右生成高级奖励邻格，并自动裁掉边缘外坐标。"""

    row, column = center
    candidates = (
        (row - 1, column),
        (row, column - 1),
        (row + 1, column),
        (row, column + 1),
    )
    return tuple(
        key
        for key in candidates
        if 1 <= key[0] <= row_count and 1 <= key[1] <= column_count
    )


def newly_claimed(baseline: set[str], current: set[str]) -> set[str]:
    """返回相对点击前状态新增的奖励类型。"""

    return current - baseline
