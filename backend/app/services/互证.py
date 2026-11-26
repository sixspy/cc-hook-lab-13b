from __future__ import annotations
from app.db import 连接
from app.services.时间 import 此刻
from app.services import sample_bp


def 跑一次() -> dict:
    t = 此刻()
    conn = 连接()
    try:
        总 = conn.execute("SELECT COUNT(*) AS c FROM 事件").fetchone()["c"]
        已 = conn.execute("SELECT COUNT(*) AS c FROM 事件 WHERE 状态='已投递'").fetchone()["c"]
        死 = conn.execute("SELECT COUNT(*) AS c FROM 事件 WHERE 状态='死信'").fetchone()["c"]
        待 = conn.execute("SELECT COUNT(*) AS c FROM 事件 WHERE 状态 IN ('待投','投递中')").fetchone()["c"]
        匣 = conn.execute("SELECT COUNT(*) AS c FROM 死信 WHERE 状态='待处置'").fetchone()["c"]

        正式成功尝试 = conn.execute(
            "SELECT COUNT(*) AS c FROM 投递尝试 WHERE 状态='成功' AND COALESCE(是否影子,0)=0"
        ).fetchone()["c"]
        正式表影子成功 = conn.execute(
            "SELECT COUNT(*) AS c FROM 投递尝试 "
            "WHERE 状态='成功' AND (COALESCE(是否影子,0)=1 OR 轨道='采样旁路')"
        ).fetchone()["c"]
        采样总数 = conn.execute("SELECT COUNT(*) AS c FROM 采样旁路").fetchone()["c"]
        采样成功 = conn.execute(
            "SELECT COUNT(*) AS c FROM 采样旁路 WHERE 状态='成功' AND 是否影子=1 AND 主状态计入=0"
        ).fetchone()["c"]

        死信对齐 = 死 == 匣
        水位对齐 = 已 + 死 + 待 <= 总
        账实对齐 = 正式成功尝试 == 已
        影子不进正式 = 正式表影子成功 == 0 and 账实对齐
        对齐 = 1 if (死信对齐 and 水位对齐 and 影子不进正式) else 0
        if 对齐:
            说明 = "事件/投递/死信口径对齐；采样旁路影子未计入正式成功"
        elif not 影子不进正式:
            说明 = "采样影子误入正式成功账，口径撕裂"
        elif not 账实对齐:
            说明 = "正式成功尝试数与主状态已投递数不一致"
        else:
            说明 = "死信匣与事件死信数不一致或水位异常"

        conn.execute(
            """
            INSERT INTO 互证批次(
              时刻,事件总数,已投递数,死信数,待投数,是否对齐,说明,
              采样旁路数,采样影子成功数,主成功数
            ) VALUES (?,?,?,?,?,?,?,?,?,?)
            """,
            (t, 总, 已, 死, 待, 对齐, 说明, 采样总数, 采样成功, 已),
        )
        conn.commit()
        return {
            "时刻": t,
            "事件总数": 总,
            "已投递数": 已,
            "主成功数": 已,
            "主状态成功数": 已,
            "main_success_count": 已,
            "正式成功尝试数": 正式成功尝试,
            "死信数": 死,
            "待投数": 待,
            "死信匣待处置": 匣,
            "采样旁路数": 采样总数,
            "采样影子成功数": 采样成功,
            "影子成功数": 采样成功,
            "正式表影子成功数": 正式表影子成功,
            "影子未进正式成功": bool(影子不进正式),
            "shadow_not_formal": bool(影子不进正式),
            "是否对齐": bool(对齐),
            "是否全部对齐": bool(对齐),
            "说明": 说明,
            "明细": {
                "总": 总,
                "已": 已,
                "死": 死,
                "待": 待,
                "匣": 匣,
                "正式成功尝试": 正式成功尝试,
                "采样": {
                    "旁路数": 采样总数,
                    "影子成功": 采样成功,
                    "正式表影子成功": 正式表影子成功,
                    "未进正式成功": bool(影子不进正式),
                },
            },
        }
    finally:
        conn.close()
