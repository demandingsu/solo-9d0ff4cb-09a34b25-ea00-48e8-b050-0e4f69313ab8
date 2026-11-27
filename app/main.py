"""盲文样张补点交接 API。

换稿后在同一张纸上补完背面：按纸号保存正反面实压点（从背面看的格坐标），
提交纸面范围/稿件点位/可选整体偏移后自动选档，产出带编号的补点清单；
凭清单号回报实压点入账；查现行清单时做一致性核对。
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import asynccontextmanager
from typing import Iterator

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import RedirectResponse

from . import db
from .logic import find_offset
from .schemas import (
    CurrentListOut,
    DotsIn,
    DotsOut,
    GridPoint,
    ItemOut,
    ListDetailOut,
    PaperDotsOut,
    PlacementIn,
    PlacementOut,
    Point,
    ReportIn,
    ReportOut,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    yield


app = FastAPI(
    title="盲文样张补点交接 API",
    version="1.0.0",
    description=(
        "按纸号管理正反面实压点（一律使用从背面看的格坐标）。\n\n"
        "流程：登记正面点 → 提交稿件求补点清单 → 按清单补压 → 凭清单号回报实压点 → "
        "换稿后重新提交，新清单取代旧清单（旧清单的回报仍按原偏移入账）。"
    ),
    lifespan=lifespan,
)


def get_conn() -> Iterator[sqlite3.Connection]:
    conn = db.connect()
    try:
        yield conn
    finally:
        conn.close()


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse(url="/docs")


@app.get("/healthz", include_in_schema=False)
def healthz():
    return {"status": "ok"}


# ---------------------------------------------------------------- 实压点登记/查询


@app.post(
    "/papers/{paper_no}/dots",
    response_model=DotsOut,
    summary="登记某一面实际压下的点（幂等，每格只记一次）",
)
def add_dots(paper_no: str, body: DotsIn, conn: sqlite3.Connection = Depends(get_conn)):
    recorded = already = 0
    with db.txn(conn) as c:
        db.ensure_paper(c, paper_no)
        for p in body.points:
            cur = c.execute(
                "INSERT OR IGNORE INTO dots(paper_no, side, row, col, source)"
                " VALUES (?, ?, ?, ?, 'manual')",
                (paper_no, body.side, p.row, p.col),
            )
            if cur.rowcount:
                recorded += 1
            else:
                already += 1
    return DotsOut(
        paper_no=paper_no,
        side=body.side,
        recorded=recorded,
        already_present=already,
        totals={
            "front": len(db.get_dots(conn, paper_no, "front")),
            "back": len(db.get_dots(conn, paper_no, "back")),
        },
    )


@app.get(
    "/papers/{paper_no}/dots",
    response_model=PaperDotsOut,
    summary="查看一张纸的正反面实压点",
)
def get_paper_dots(paper_no: str, conn: sqlite3.Connection = Depends(get_conn)):
    exists = conn.execute(
        "SELECT 1 FROM papers WHERE paper_no = ?", (paper_no,)
    ).fetchone()
    if not exists:
        raise HTTPException(404, detail={"code": "paper_not_found", "message": f"纸号 {paper_no} 不存在"})
    to_points = lambda s: [GridPoint(row=r, col=c) for r, c in sorted(db.get_dots(conn, paper_no, s))]
    return PaperDotsOut(paper_no=paper_no, front=to_points("front"), back=to_points("back"))


# ---------------------------------------------------------------- 摆位 / 补点清单


@app.post(
    "/papers/{paper_no}/placements",
    response_model=PlacementOut,
    status_code=201,
    summary="提交纸面范围+稿件点位(+可选偏移)，生成补点清单；新清单取代现行清单",
    responses={409: {"description": "无合法偏移，需换纸"}},
)
def create_placement(paper_no: str, body: PlacementIn, conn: sqlite3.Connection = Depends(get_conn)):
    rows, cols = body.paper_range.rows, body.paper_range.cols
    doc = {(p.row, p.col) for p in body.doc_points}  # 稿件点按集合处理，重复点自动去重
    back = db.get_dots(conn, paper_no, "back")
    front = db.get_dots(conn, paper_no, "front")
    suggested = (body.offset.row, body.offset.col) if body.offset else None

    found = find_offset(doc, back, front, rows, cols, suggested)
    if found is None:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "no_valid_offset",
                "message": "需换纸：找不到同时覆盖已有背面点、避开正面点且不出纸边的偏移",
            },
        )
    (dr, dc), source = found

    placed = {(r + dr, c + dc) for r, c in doc}
    supplement = sorted(placed - back)  # 已压的背面点不必再补

    with db.txn(conn) as c:
        db.ensure_paper(c, paper_no)
        superseded = [
            r["list_id"]
            for r in c.execute(
                "SELECT list_id FROM lists WHERE paper_no = ? AND status = 'active'", (paper_no,)
            ).fetchall()
        ]
        c.execute(  # 换稿后以新清单为准
            "UPDATE lists SET status = 'superseded' WHERE paper_no = ? AND status = 'active'",
            (paper_no,),
        )
        cur = c.execute(
            "INSERT INTO lists(paper_no, status, rows, cols, offset_row, offset_col, doc_points)"
            " VALUES (?, 'active', ?, ?, ?, ?, ?)",
            (paper_no, rows, cols, dr, dc, json.dumps(sorted(doc))),
        )
        list_id = cur.lastrowid
        items = []
        for i, (br, bc) in enumerate(supplement, start=1):
            c.execute(
                "INSERT INTO list_items(list_id, item_no, doc_row, doc_col, back_row, back_col)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (list_id, i, br - dr, bc - dc, br, bc),
            )
            items.append(ItemOut(item_no=i, doc=Point(row=br - dr, col=bc - dc), back=GridPoint(row=br, col=bc)))

    return PlacementOut(
        list_id=list_id,
        paper_no=paper_no,
        offset={"row": dr, "col": dc},
        offset_source=source,
        paper_range=body.paper_range,
        superseded_list_ids=superseded,
        item_count=len(items),
        items=items,
    )


@app.get(
    "/papers/{paper_no}/lists/current",
    response_model=CurrentListOut,
    summary="查现行清单：只列未压的补点；若实压超出当前摆位则停用清单并提示重算",
)
def get_current_list(paper_no: str, conn: sqlite3.Connection = Depends(get_conn)):
    lst = conn.execute(
        "SELECT * FROM lists WHERE paper_no = ? AND status = 'active'"
        " ORDER BY list_id DESC LIMIT 1",
        (paper_no,),
    ).fetchone()
    if lst is None:
        return CurrentListOut(status="none", message="无现行清单", paper_no=paper_no)

    doc = {tuple(p) for p in json.loads(lst["doc_points"])}
    dr, dc = lst["offset_row"], lst["offset_col"]
    placed = {(r + dr, c + dc) for r, c in doc}
    back = db.get_dots(conn, paper_no, "back")

    unexpected = sorted(back - placed)
    if unexpected:
        with db.txn(conn) as c:  # 实压出了当前摆位未包含的背面点 → 停用清单
            c.execute("UPDATE lists SET status = 'invalidated' WHERE list_id = ?", (lst["list_id"],))
        return CurrentListOut(
            status="invalidated",
            message="实压背面点超出当前摆位，清单已停用，请重新提交稿件计算（需重算）",
            list_id=lst["list_id"],
            paper_no=paper_no,
            unexpected_back_dots=[GridPoint(row=r, col=c) for r, c in unexpected],
        )

    rows = conn.execute(
        "SELECT * FROM list_items WHERE list_id = ? ORDER BY item_no", (lst["list_id"],)
    ).fetchall()
    pending, pressed = [], 0
    for it in rows:
        if (it["back_row"], it["back_col"]) in back:  # 已压的补点不再列出
            pressed += 1
        else:
            pending.append(
                ItemOut(
                    item_no=it["item_no"],
                    doc=Point(row=it["doc_row"], col=it["doc_col"]),
                    back=GridPoint(row=it["back_row"], col=it["back_col"]),
                )
            )
    return CurrentListOut(
        status="active",
        message="现行清单",
        list_id=lst["list_id"],
        paper_no=paper_no,
        offset={"row": dr, "col": dc},
        pending_items=pending,
        pressed_item_count=pressed,
    )


@app.get(
    "/lists/{list_id}",
    response_model=ListDetailOut,
    summary="查看某张清单的全部条目及实压状态",
)
def get_list(list_id: int, conn: sqlite3.Connection = Depends(get_conn)):
    lst = conn.execute("SELECT * FROM lists WHERE list_id = ?", (list_id,)).fetchone()
    if lst is None:
        raise HTTPException(404, detail={"code": "list_not_found", "message": f"清单 {list_id} 不存在"})
    back = db.get_dots(conn, lst["paper_no"], "back")
    items = [
        {
            "item_no": it["item_no"],
            "doc": {"row": it["doc_row"], "col": it["doc_col"]},
            "back": {"row": it["back_row"], "col": it["back_col"]},
            "pressed": (it["back_row"], it["back_col"]) in back,
            "reported": bool(it["reported"]),
        }
        for it in conn.execute(
            "SELECT * FROM list_items WHERE list_id = ? ORDER BY item_no", (list_id,)
        ).fetchall()
    ]
    return ListDetailOut(
        list_id=list_id,
        paper_no=lst["paper_no"],
        status=lst["status"],
        offset={"row": lst["offset_row"], "col": lst["offset_col"]},
        paper_range={"rows": lst["rows"], "cols": lst["cols"]},
        items=items,
    )


# ---------------------------------------------------------------- 回报实压


@app.post(
    "/lists/{list_id}/reports",
    response_model=ReportOut,
    summary="凭清单号回报实际压下的稿件点（按条目编号；旧清单按原偏移入账）",
    responses={422: {"description": "回报超出当次补点清单，已退回"}},
)
def report_items(list_id: int, body: ReportIn, conn: sqlite3.Connection = Depends(get_conn)):
    lst = conn.execute("SELECT * FROM lists WHERE list_id = ?", (list_id,)).fetchone()
    if lst is None:
        raise HTTPException(404, detail={"code": "list_not_found", "message": f"清单 {list_id} 不存在"})

    valid = {
        it["item_no"]: it
        for it in conn.execute("SELECT * FROM list_items WHERE list_id = ?", (list_id,)).fetchall()
    }
    requested = list(dict.fromkeys(body.items))  # 去重保序
    invalid = [n for n in requested if n not in valid]
    if invalid:  # 超出当次补点清单 → 整单退回，一个都不入账
        raise HTTPException(
            status_code=422,
            detail={
                "code": "items_out_of_list",
                "message": "回报超出当次补点清单，已整单退回",
                "list_id": list_id,
                "invalid_items": invalid,
            },
        )

    recorded, already = [], []
    with db.txn(conn) as c:
        for n in requested:
            it = valid[n]
            cur = c.execute(  # 按清单落好的背面格入账；每个背面格只记一次
                "INSERT OR IGNORE INTO dots(paper_no, side, row, col, source)"
                " VALUES (?, 'back', ?, ?, ?)",
                (lst["paper_no"], it["back_row"], it["back_col"], f"list:{list_id}"),
            )
            (recorded if cur.rowcount else already).append(n)
            c.execute(
                "UPDATE list_items SET reported = 1, reported_at = datetime('now')"
                " WHERE list_id = ? AND item_no = ?",
                (list_id, n),
            )

    return ReportOut(
        list_id=list_id,
        paper_no=lst["paper_no"],
        list_status=lst["status"],
        offset_used={"row": lst["offset_row"], "col": lst["offset_col"]},
        recorded_items=recorded,
        already_recorded_items=already,
    )
