"""摆位计算：为稿件点选一档整体偏移。

约束（坐标均为从背面看的格坐标）：
1. 覆盖已有背面点：已压的每个背面格都必须落在"稿件点+偏移"集合内；
2. 避开正面点：落位后的点集与正面实压点无交集；
3. 不出纸边：落位后的点全部在纸面范围内。
"""
from __future__ import annotations

from typing import Optional

Grid = set[tuple[int, int]]
Offset = tuple[int, int]  # (d_row, d_col)


def _placed(doc: Grid, off: Offset) -> Grid:
    dr, dc = off
    return {(r + dr, c + dc) for r, c in doc}


def _is_valid(doc: Grid, back: Grid, front: Grid, rows: int, cols: int, off: Offset) -> bool:
    placed = _placed(doc, off)
    if not back <= placed:  # 必须覆盖已有背面点
        return False
    if placed & front:  # 必须避开正面点
        return False
    return all(1 <= r <= rows and 1 <= c <= cols for r, c in placed)  # 不出纸边


def _candidates(doc: Grid, back: Grid, rows: int, cols: int) -> list[Offset]:
    """枚举全部可能有效的偏移（完备且确定顺序）。

    - 已有背面点非空：有效偏移必满足 b = d + off（对任一已压格 b 都成立），
      取最小的 b，用 o = b - d 枚举，候选集完备；
    - 尚无背面点：枚举所有能让稿件落在纸面范围内的偏移。
    """
    if back:
        if not doc:
            return []
        b1 = min(back)
        return sorted({(b1[0] - dr, b1[1] - dc) for dr, dc in doc})
    if not doc:
        return [(0, 0)]
    min_r = min(r for r, _ in doc)
    max_r = max(r for r, _ in doc)
    min_c = min(c for _, c in doc)
    max_c = max(c for _, c in doc)
    return [
        (dr, dc)
        for dr in range(1 - min_r, rows - max_r + 1)
        for dc in range(1 - min_c, cols - max_c + 1)
    ]


def find_offset(
    doc: Grid,
    back: Grid,
    front: Grid,
    rows: int,
    cols: int,
    suggested: Optional[Offset] = None,
) -> Optional[tuple[Offset, str]]:
    """返回 (偏移, 来源)；无解返回 None。

    提交的偏移合法则优先采用（source='requested'），
    否则按 (d_row, d_col) 升序自动选第一档合法偏移（source='auto'）。
    """
    if suggested is not None and _is_valid(doc, back, front, rows, cols, suggested):
        return suggested, "requested"
    for cand in _candidates(doc, back, rows, cols):
        if _is_valid(doc, back, front, rows, cols, cand):
            return cand, "auto"
    return None
