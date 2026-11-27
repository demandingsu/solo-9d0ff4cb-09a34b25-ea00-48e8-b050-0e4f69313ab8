"""关键操作自测：摆位选档、需换纸、清单更替、回报入账、现行清单核对。"""
import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "test.db"))
    with TestClient(app) as c:
        yield c


def add_dots(client, paper, side, points):
    r = client.post(f"/papers/{paper}/dots", json={"side": side, "points": points})
    assert r.status_code == 200, r.text
    return r.json()


def place(client, paper, doc, rows=6, cols=6, offset=None):
    body = {"paper_range": {"rows": rows, "cols": cols}, "doc_points": doc}
    if offset is not None:
        body["offset"] = offset
    return client.post(f"/papers/{paper}/placements", json=body)


# ---------------------------------------------------------------- 摆位选档


def test_offset_covers_back_avoids_front_stays_in_bounds(client):
    add_dots(client, "P1", "back", [{"row": 2, "col": 3}])
    add_dots(client, "P1", "front", [{"row": 3, "col": 4}])
    r = place(client, "P1", [{"row": 1, "col": 1}, {"row": 2, "col": 2}])
    assert r.status_code == 201, r.text
    out = r.json()
    # 唯一可行：偏移 (0,1) → 落位 {(1,2),(2,3)}，覆盖 (2,3)、避开 (3,4)、不出界
    assert out["offset"] == {"row": 0, "col": 1}
    assert out["offset_source"] == "auto"
    assert out["item_count"] == 1
    assert out["items"] == [
        {"item_no": 1, "doc": {"row": 1, "col": 1}, "back": {"row": 1, "col": 2}}
    ]


def test_requested_offset_used_when_valid(client):
    r = place(client, "P2", [{"row": 1, "col": 1}], offset={"row": 2, "col": 3})
    assert r.status_code == 201
    assert r.json()["offset"] == {"row": 2, "col": 3}
    assert r.json()["offset_source"] == "requested"


def test_invalid_requested_offset_falls_back_to_auto(client):
    add_dots(client, "P3", "front", [{"row": 3, "col": 3}])
    r = place(client, "P3", [{"row": 1, "col": 1}], offset={"row": 2, "col": 2})
    assert r.status_code == 201
    out = r.json()
    assert out["offset_source"] == "auto"
    assert out["offset"] != {"row": 2, "col": 2}
    placed = {(it["back"]["row"], it["back"]["col"]) for it in out["items"]}
    assert (3, 3) not in placed


def test_no_valid_offset_returns_need_new_paper(client):
    add_dots(client, "P4", "back", [{"row": 1, "col": 1}])
    add_dots(client, "P4", "front", [{"row": 1, "col": 2}])
    # 稿件两点必须覆盖 (1,1)，唯一候选偏移 (0,0) 会让另一点压到正面点 (1,2)
    r = place(client, "P4", [{"row": 1, "col": 1}, {"row": 1, "col": 2}], rows=2, cols=2)
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "no_valid_offset"
    assert "需换纸" in r.json()["detail"]["message"]


def test_doc_wider_than_paper_never_fits(client):
    r = place(client, "P5", [{"row": 1, "col": 1}, {"row": 1, "col": 5}], rows=3, cols=3)
    assert r.status_code == 409
    assert "需换纸" in r.json()["detail"]["message"]


def test_offset_never_goes_out_of_bounds(client):
    r = place(client, "P6", [{"row": 1, "col": 1}], rows=2, cols=2, offset={"row": 5, "col": 5})
    assert r.status_code == 201
    for it in r.json()["items"]:
        assert 1 <= it["back"]["row"] <= 2 and 1 <= it["back"]["col"] <= 2


# ---------------------------------------------------------------- 回报入账


def _setup_list(client, paper="P10"):
    place(client, paper, [{"row": 1, "col": 1}, {"row": 1, "col": 2}])
    cur = client.get(f"/papers/{paper}/lists/current").json()
    assert cur["status"] == "active"
    return cur["list_id"]


def test_report_records_back_dots_once(client):
    list_id = _setup_list(client)
    r1 = client.post(f"/lists/{list_id}/reports", json={"items": [1, 2]})
    assert r1.status_code == 200
    assert sorted(r1.json()["recorded_items"]) == [1, 2]

    r2 = client.post(f"/lists/{list_id}/reports", json={"items": [1, 2]})
    assert r2.status_code == 200
    assert r2.json()["recorded_items"] == []
    assert sorted(r2.json()["already_recorded_items"]) == [1, 2]

    dots = client.get("/papers/P10/dots").json()
    assert len(dots["back"]) == 2  # 每个背面格只记一次


def test_report_beyond_list_is_rejected_atomically(client):
    list_id = _setup_list(client)
    r = client.post(f"/lists/{list_id}/reports", json={"items": [1, 99]})
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert detail["code"] == "items_out_of_list"
    assert detail["invalid_items"] == [99]
    # 整单退回：合法条目 1 也未入账
    assert client.get("/papers/P10/dots").json()["back"] == []


def test_report_unknown_list_404(client):
    assert client.post("/lists/999/reports", json={"items": [1]}).status_code == 404


# ---------------------------------------------------------------- 换稿与旧清单


def test_new_list_supersedes_and_old_report_uses_original_offset(client):
    r1 = place(client, "P11", [{"row": 1, "col": 1}], offset={"row": 0, "col": 0})
    list1 = r1.json()["list_id"]
    r2 = place(client, "P11", [{"row": 1, "col": 1}], offset={"row": 1, "col": 1})
    list2 = r2.json()["list_id"]
    assert r2.json()["superseded_list_ids"] == [list1]

    cur = client.get("/papers/P11/lists/current").json()
    assert cur["list_id"] == list2  # 换稿后以新清单为准

    # 旧清单的回报仍按原偏移 (0,0) 入账 → 背面格 (1,1)
    r = client.post(f"/lists/{list1}/reports", json={"items": [1]})
    assert r.status_code == 200
    assert r.json()["offset_used"] == {"row": 0, "col": 0}
    assert r.json()["list_status"] == "superseded"
    backs = client.get("/papers/P11/dots").json()["back"]
    assert {"row": 1, "col": 1} in backs


# ---------------------------------------------------------------- 查现行清单


def test_current_list_hides_pressed_items(client):
    list_id = _setup_list(client, "P12")
    client.post(f"/lists/{list_id}/reports", json={"items": [1]})
    cur = client.get("/papers/P12/lists/current").json()
    assert cur["status"] == "active"
    assert [it["item_no"] for it in cur["pending_items"]] == [2]  # 已压的不再列出
    assert cur["pressed_item_count"] == 1


def test_current_list_invalidated_when_back_dots_outside_placement(client):
    _setup_list(client, "P13")
    # 实压出一个当前摆位未包含的背面点（如旧清单迟到回报/手工登记）
    add_dots(client, "P13", "back", [{"row": 6, "col": 6}])
    cur = client.get("/papers/P13/lists/current").json()
    assert cur["status"] == "invalidated"
    assert "重算" in cur["message"]
    assert cur["unexpected_back_dots"] == [{"row": 6, "col": 6}]
    # 停用后再查：无现行清单
    assert client.get("/papers/P13/lists/current").json()["status"] == "none"


def test_current_list_none_for_fresh_paper(client):
    assert client.get("/papers/NOPE/lists/current").json()["status"] == "none"


# ---------------------------------------------------------------- 其他


def test_get_dots_unknown_paper_404(client):
    assert client.get("/papers/GHOST/dots").status_code == 404


def test_docs_and_openapi_served(client):
    assert client.get("/docs").status_code == 200
    assert client.get("/openapi.json").status_code == 200
