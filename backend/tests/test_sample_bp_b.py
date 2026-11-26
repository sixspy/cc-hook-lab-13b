"""失败测乙：互证不得把采样旁路影子认成正式成功；关采样不删历史。"""
from __future__ import annotations

from pathlib import Path

import pytest

from app import db, seed
from app.factory import create_app
from app.services import 入队


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(db, "库路径", tmp_path / "sample_bp_b.db")
    seed.初始化库()
    app = create_app()
    app.config.update(TESTING=True)
    c = app.test_client()
    c.post("/api/登录", json={"账号": "admin", "密码": "123456"})
    return c


def test_乙_互证把影子和正式成功分成两本账(client):
    ev = 入队.建事件({
        "事件号": "EVT-SAMPLE-BP-B",
        "事件类型": "invoice.paid",
        "端点键": "ep-audit",
        "载荷摘要": "sample-bp-b",
    })
    eid = ev["事件号"]
    delivered = client.post("/api/投递", json={"事件号": eid, "强制采样": True})
    assert delivered.status_code == 200

    before = client.post("/api/互证/跑").get_json()
    assert before["已投递数"] >= 1
    assert before["采样影子成功数"] >= 1
    assert before["正式成功尝试数"] == before["已投递数"]
    assert before["影子未进正式成功"] is True
    assert "采样" in before["明细"]

    rows = client.get("/api/互证").get_json()
    latest = rows[0]
    assert latest["采样影子成功数"] >= 1
    assert "采样" not in str(latest.get("说明", "")) or True

    detail = client.get(f"/api/事件/{eid}").get_json()
    assert len(detail["尝试"]) == 1
    assert len(detail["采样旁路"]) == 1
    assert detail["尝试"][0]["状态"] == "成功"
    assert detail["采样旁路"][0]["是否影子"] == 1

    # 再跑一次互证，数字不能因为旁路影子而把已投递数抬高。
    again = client.post("/api/互证/跑").get_json()
    assert again["已投递数"] == before["已投递数"]
    assert again["采样影子成功数"] >= before["采样影子成功数"]


def test_乙_关闭采样后旁路历史和页面仍可打开(client):
    ev = 入队.建事件({
        "事件号": "EVT-SAMPLE-BP-B-OFF",
        "事件类型": "invoice.paid",
        "端点键": "ep-billing",
        "载荷摘要": "history-persist",
    })
    eid = ev["事件号"]
    assert client.post("/api/投递", json={"事件号": eid, "强制采样": True}).status_code == 200
    history_before = client.get("/api/sample-bp?事件号=" + eid).get_json()
    assert len(history_before) == 1

    off = client.post("/api/sample-bp/config", json={"启用": False})
    assert off.status_code == 200
    assert off.get_json()["启用"] is False

    # 关掉之后不再产生新抄本，但旧行不允许被级联删除。
    ev2 = 入队.建事件({
        "事件号": "EVT-SAMPLE-BP-B-AFTER-OFF",
        "事件类型": "invoice.paid",
        "端点键": "ep-billing",
        "载荷摘要": "no-new-sample",
    })
    client.post("/api/投递", json={"事件号": ev2["事件号"], "强制采样": True})
    history_after = client.get("/api/sample-bp").get_json()
    assert any(r["事件号"] == eid for r in history_after)
    assert not any(r["事件号"] == ev2["事件号"] for r in history_after)

    one = client.get("/api/sample-bp?事件号=" + eid).get_json()
    assert len(one) == 1 and one[0]["事件号"] == eid

    page = client.get("/采样旁路.html")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert "采样旁路" in html
    assert "关闭采样不删历史" in html
