"""失败测甲：抽样只能抄写到 sample_bp 旁路，主状态成功数不得 +1。"""
from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from app import db, seed
from app.factory import create_app
from app.services import 入队, sample_bp


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "sample_bp_a.db"
    monkeypatch.setattr(db, "库路径", db_path)
    seed.初始化库()
    app = create_app()
    app.config.update(TESTING=True)
    c = app.test_client()
    assert c.post("/api/登录", json={"账号": "admin", "密码": "123456"}).status_code == 200
    return c


def _main_success_count() -> int:
    with db.连接() as conn:
        return conn.execute("SELECT COUNT(*) AS c FROM 事件 WHERE 状态='已投递'").fetchone()["c"]


def _formal_success_count(eid: str) -> int:
    with db.连接() as conn:
        return conn.execute(
            "SELECT COUNT(*) AS c FROM 投递尝试 WHERE 事件号=? AND 状态='成功'",
            (eid,),
        ).fetchone()["c"]


def _bypass_count(eid: str) -> int:
    with db.连接() as conn:
        return conn.execute(
            "SELECT COUNT(*) AS c FROM 采样旁路 WHERE 事件号=? AND 是否影子=1 AND 主状态计入=0",
            (eid,),
        ).fetchone()["c"]


def test_甲_抽样后主管线仍只有一笔正式成功(client):
    before = _main_success_count()
    ev = 入队.建事件({
        "事件号": "EVT-SAMPLE-BP-A",
        "事件类型": "invoice.paid",
        "端点键": "ep-billing",
        "载荷摘要": "sample-bp-a",
    })
    eid = ev["事件号"]

    # 显式指定这一笔进入一成采样，避免随机哈希让失败测不稳定。
    r = client.post("/api/投递", json={"事件号": eid, "强制采样": True})
    assert r.status_code == 200, r.get_data(as_text=True)
    body = r.get_json()
    assert body["状态"] == "成功"
    assert body["采样"]["已抄录"] is True
    assert body["采样"]["轨道"] == "采样旁路"
    assert "主状态未加成功" in body["采样"]["提示"]

    assert _formal_success_count(eid) == 1
    assert _bypass_count(eid) == 1
    # 骨签：旁路抄写本身不能让主状态成功数比一次正式投递多出第二笔。
    assert _main_success_count() == before + 1

    overview = client.get("/api/概览").get_json()
    assert overview["已投递"] == before + 1
    assert overview["主成功数"] == before + 1
    assert overview["采样旁路数"] >= 1
    assert overview["采样比例文本"] == "10%"

    bypass = client.get("/api/sample-bp").get_json()
    assert any(row["事件号"] == eid and row["轨道"] == "采样旁路" for row in bypass)
    formal = client.get("/api/投递").get_json()
    assert all(not (row.get("是否影子") or row.get("轨道") == "采样旁路") for row in formal)


def test_甲_卡片写出比例和主计数且页面明确主状态未加成功(client):
    page = client.get("/").get_data(as_text=True)
    assert "采样旁路" in page
    assert "采样比例" in page
    assert "主成功计数" in page
    assert "主状态未加成功" in page
    assert "采样不得让主状态多记成功" in page

    # 寅号夹具键是本卷固定复现键；默认口径必须是一成。
    assert sample_bp.寅号夹具键 == "寅号夹具键"
    cfg = sample_bp.配置()
    assert cfg["比例"] == pytest.approx(0.1)
    assert cfg["比例文本"] == "10%"
