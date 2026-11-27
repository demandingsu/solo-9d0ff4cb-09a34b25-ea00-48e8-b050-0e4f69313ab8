"""SQLite 存取层。按纸号保存正反面实压点，坐标一律为"从背面看"的格坐标。"""
from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from typing import Iterator

DEFAULT_DB_PATH = os.path.join("data", "app.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS papers (
    paper_no   TEXT PRIMARY KEY,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 实压点：每张纸每个面每个格只记一次（主键去重）
CREATE TABLE IF NOT EXISTS dots (
    paper_no   TEXT NOT NULL REFERENCES papers(paper_no),
    side       TEXT NOT NULL CHECK (side IN ('front', 'back')),
    row        INTEGER NOT NULL,
    col        INTEGER NOT NULL,
    source     TEXT NOT NULL DEFAULT 'manual',  -- 'manual' 或 'list:<清单号>'
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (paper_no, side, row, col)
);

-- 补点清单：一次摆位（稿件 + 偏移 + 纸面范围）产生一张清单
CREATE TABLE IF NOT EXISTS lists (
    list_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    paper_no   TEXT NOT NULL REFERENCES papers(paper_no),
    status     TEXT NOT NULL CHECK (status IN ('active', 'superseded', 'invalidated')),
    rows       INTEGER NOT NULL,          -- 提交时的纸面范围
    cols       INTEGER NOT NULL,
    offset_row INTEGER NOT NULL,          -- 所选整体偏移（入账即按此偏移）
    offset_col INTEGER NOT NULL,
    doc_points TEXT NOT NULL,             -- 稿件点位 JSON [[row, col], ...]
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 清单条目：带编号的稿件补点；back_* 为按清单偏移落好的纸面格
CREATE TABLE IF NOT EXISTS list_items (
    list_id     INTEGER NOT NULL REFERENCES lists(list_id),
    item_no     INTEGER NOT NULL,
    doc_row     INTEGER NOT NULL,
    doc_col     INTEGER NOT NULL,
    back_row    INTEGER NOT NULL,
    back_col    INTEGER NOT NULL,
    reported    INTEGER NOT NULL DEFAULT 0,
    reported_at TEXT,
    PRIMARY KEY (list_id, item_no),
    UNIQUE (list_id, back_row, back_col)
);
"""


def db_path() -> str:
    return os.environ.get("DB_PATH", DEFAULT_DB_PATH)


def connect() -> sqlite3.Connection:
    path = db_path()
    if path != ":memory:":
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    conn = sqlite3.connect(path, isolation_level=None)  # 手动事务
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def init_db() -> None:
    conn = connect()
    try:
        if db_path() != ":memory:":
            conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
    finally:
        conn.close()


@contextmanager
def txn(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """显式事务：全部成功才提交，任一失败整体回滚。"""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except Exception:
        conn.rollback()
        raise
    conn.commit()


def ensure_paper(conn: sqlite3.Connection, paper_no: str) -> None:
    conn.execute("INSERT OR IGNORE INTO papers(paper_no) VALUES (?)", (paper_no,))


def get_dots(conn: sqlite3.Connection, paper_no: str, side: str) -> set[tuple[int, int]]:
    rows = conn.execute(
        "SELECT row, col FROM dots WHERE paper_no = ? AND side = ?", (paper_no, side)
    ).fetchall()
    return {(r["row"], r["col"]) for r in rows}
