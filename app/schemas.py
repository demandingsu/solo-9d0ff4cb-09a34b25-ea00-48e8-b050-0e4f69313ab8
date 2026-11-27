"""请求/响应模型。所有纸面坐标均为"从背面看"的格坐标，1 起。"""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field


class Point(BaseModel):
    """稿件（文档）内坐标，可为任意整数，靠整体偏移落到纸面格上。"""

    row: int
    col: int


class GridPoint(BaseModel):
    """纸面格坐标（从背面看），行列均从 1 开始。"""

    row: int = Field(ge=1)
    col: int = Field(ge=1)


class PaperRange(BaseModel):
    """纸面范围：有效格为 row∈[1,rows]、col∈[1,cols]。"""

    rows: int = Field(gt=0)
    cols: int = Field(gt=0)


class Offset(BaseModel):
    """整体偏移：纸面格 = 稿件点 + 偏移。"""

    row: int = 0
    col: int = 0


class PlacementIn(BaseModel):
    """提交纸面范围、稿件点位和可选整体偏移，请求计算补点清单。"""

    paper_range: PaperRange
    doc_points: list[Point] = Field(default_factory=list)
    offset: Optional[Offset] = None


class DotsIn(BaseModel):
    """直接登记某一面实际压下的点（如正面点入账）。"""

    side: Literal["front", "back"]
    points: list[GridPoint] = Field(min_length=1)


class ReportIn(BaseModel):
    """凭清单号回报实际压下的稿件点（按清单条目编号）。"""

    items: list[int] = Field(min_length=1)


class ItemOut(BaseModel):
    item_no: int
    doc: Point
    back: GridPoint


class PlacementOut(BaseModel):
    list_id: int
    paper_no: str
    status: Literal["active"] = "active"
    offset: Offset
    offset_source: Literal["requested", "auto"]
    paper_range: PaperRange
    superseded_list_ids: list[int]
    item_count: int
    items: list[ItemOut]


class CurrentListOut(BaseModel):
    status: Literal["none", "active", "invalidated"]
    message: str
    list_id: Optional[int] = None
    paper_no: Optional[str] = None
    offset: Optional[Offset] = None
    pending_items: Optional[list[ItemOut]] = None
    pressed_item_count: Optional[int] = None
    unexpected_back_dots: Optional[list[GridPoint]] = None


class ReportOut(BaseModel):
    list_id: int
    paper_no: str
    list_status: str
    offset_used: Offset
    recorded_items: list[int]
    already_recorded_items: list[int]


class DotsOut(BaseModel):
    paper_no: str
    side: Literal["front", "back"]
    recorded: int
    already_present: int
    totals: dict[str, int]


class PaperDotsOut(BaseModel):
    paper_no: str
    front: list[GridPoint]
    back: list[GridPoint]


class ListDetailOut(BaseModel):
    list_id: int
    paper_no: str
    status: str
    offset: Offset
    paper_range: PaperRange
    items: list[dict]
