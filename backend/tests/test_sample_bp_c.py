"""争用失败测：两路并发抽同一笔，不能双写正式成功或互相覆盖主计数。

寅号夹具键在 sample-bp-v1 稳定哈希下落在第 7 桶（一成口径内），
因此不需要随机 monkeypatch 也能复现“一成采样”。
"""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from app import db, seed
from app.factory import create_app
from app.services import 入队, sample_bp


@pytest.fixture()
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(db, "库路径", tmp_path / "sample_bp_c.db")
    seed.初始化库()
    application = create_app()
    application.config.update(TESTING=True)
    return application


def _login_client(app):
    c = app.test_client()
    r = c.post("/api/登录", json={"账号": "admin", "密码": "123456"})
    assert r.status_code == 200
    return c


def _counts(eid: str):
    conn = db.连接()
    try:
        main = conn.execute("SELECT COUNT(*) AS c FROM 事件 WHERE 状态='已投递'").fetchone()["c"]
        formal = conn.execute(
            "SELECT COUNT(*) AS c FROM 投递尝试 WHERE 事件号=? AND 状态='成功'", (eid,)
        ).fetchone()["c"]
        shadow = conn.execute(
            "SELECT COUNT(*) AS c FROM 采样旁路 WHERE 事件号=?", (eid,)
        ).fetchone()["c"]
        return main, formal, shadow
    finally:
        conn.close()


def test_寅号键确实落在一成采样桶():
    from app.services import 夹具
    fx = 夹具.读取("寅号夹具键")
    assert fx["采样键"] == sample_bp.寅号夹具键
    assert sample_bp.寅号夹具键 == "寅号夹具键"
    assert sample_bp.稳定桶(sample_bp.寅号夹具键) == 7
    assert sample_bp.应采样(采样键=sample_bp.寅号夹具键, 比例=0.1) is True


def test_丙_并发双投递同一笔主计数不互相覆盖(app):
    eid = 入队.建事件({
        "事件号": "EVT-SAMPLE-BP-C-RACE",
        "事件类型": "invoice.paid",
        "端点键": "ep-partner",
        "载荷摘要": "race-delivery",
    })["事件号"]
    before, _, _ = _counts(eid)
    barrier = threading.Barrier(2)

    def worker():
        client = _login_client(app)
        barrier.wait()
        return client.post("/api/投递", json={
            "事件号": eid,
            "采样键": sample_bp.寅号夹具键,
        })

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: worker(), range(2)))

    statuses = sorted(r.status_code for r in responses)
    assert statuses == [200, 400], [r.get_data(as_text=True) for r in responses]
    success = next(r for r in responses if r.status_code == 200).get_json()
    assert success["状态"] == "成功"

    main, formal, shadow = _counts(eid)
    assert main == before + 1
    assert formal == 1
    assert shadow == 1


def test_路_并发双抽同一笔旁路唯一且主计数不动(app):
    eid = 入队.建事件({
        "事件号": "EVT-SAMPLE-BP-C-SHADOW-RACE",
        "事件类型": "invoice.paid",
        "端点键": "ep-billing",
        "载荷摘要": "race-sample",
    })["事件号"]
    delivered = app.test_client()
    # test_client 尚未登录会被拦；这里直接走服务造一笔正式成功且不自动采样。
    from app.services import 投递
    投递.投递一次(eid, 采样=False)
    before, formal_before, shadow_before = _counts(eid)
    assert formal_before == 1 and shadow_before == 0

    barrier = threading.Barrier(2)

    def worker():
        client = _login_client(app)
        barrier.wait()
        return client.post("/api/sample-bp", json={"事件号": eid})

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: worker(), range(2)))

    assert all(r.status_code == 200 for r in responses), [r.get_data(as_text=True) for r in responses]
    bodies = [r.get_json() for r in responses]
    assert len({b["采样号"] for b in bodies}) == 1
    assert sorted(bool(b.get("新建")) for b in bodies) == [False, True]

    main, formal, shadow = _counts(eid)
    assert main == before
    assert formal == 1
    assert shadow == 1
