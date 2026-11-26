"""采样旁路（sample-bp）。

工程形态（抽样前择定）：独立旁路账册 + 只读归档视图 + 旁路/主状态双写两轨。

这里的行是“抄本/影子”：
- 只写入 ``采样旁路``，绝不写 ``事件.状态='已投递'``；
- 绝不向正式 ``投递尝试`` 补记成功；
- 互证的已投递数仍只从主状态/正式读集合取；
- 关闭采样只停止新增，不删除历史旁路行。
"""
from __future__ import annotations

import hashlib
import sqlite3
import uuid
from typing import Any

from app.db import 连接
from app.services.时间 import 此刻

DEFAULT_RATE = 0.1
SAMPLE_SALT = "sample-bp-v1"
YIN_FIXTURE_KEY = "寅号夹具键"
# 中文别名，便于按题面直接引用。
寅号夹具键 = YIN_FIXTURE_KEY
骨签 = "采样不得让主状态多记成功"
主状态提示 = "页面写采样旁路，主状态未加成功"
工程形态 = "独立旁路账册；只读归档；旁路/主状态双写两轨"

_TRUE = {"1", "true", "yes", "on", "开", "启用", "是"}
_FALSE = {"0", "false", "no", "off", "关", "停用", "否"}


def _as_bool(value: Any, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    text = str(value).strip().lower()
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    return default


def 解析比例(value: Any, default: float = DEFAULT_RATE) -> float:
    if value is None or value == "":
        return default
    if isinstance(value, str):
        text = value.strip()
        if text.endswith("%"):
            return max(0.0, min(1.0, float(text[:-1]) / 100.0))
        value = text
    rate = float(value)
    # 允许调用方传 10 表示 10%，但规范口径是 0.1。
    if rate > 1.0:
        rate /= 100.0
    return max(0.0, min(1.0, rate))


def 比例文本(rate: float | None = None) -> str:
    rate = DEFAULT_RATE if rate is None else rate
    percent = rate * 100
    if abs(percent - round(percent)) < 1e-9:
        return f"{int(round(percent))}%"
    return f"{percent:.1f}".rstrip("0").rstrip(".") + "%"


def 配置() -> dict[str, Any]:
    conn = 连接()
    try:
        rows = conn.execute("SELECT 键,值 FROM 签名规").fetchall()
        rules = {r["键"]: r["值"] for r in rows}
        enabled = _as_bool(rules.get("采样开关", "开"), True)
        rate = 解析比例(rules.get("采样比例", str(DEFAULT_RATE)))
        return {
            "启用": enabled,
            "开关": "开" if enabled else "关",
            "比例": rate,
            "采样比例": rate,
            "比例文本": 比例文本(rate),
            "采样比例文本": 比例文本(rate),
            "工程形态": rules.get("采样工程形态", 工程形态),
            "骨签": 骨签,
            "提示": 主状态提示,
            "主状态未加成功": True,
        }
    finally:
        conn.close()


def 改配置(body: dict[str, Any] | None = None) -> dict[str, Any]:
    body = body or {}
    current = 配置()
    enabled = current["启用"]
    if any(k in body for k in ("启用", "采样启用", "开启", "开关", "采样开关")):
        raw = next(body.get(k) for k in ("启用", "采样启用", "开启", "开关", "采样开关") if k in body)
        if isinstance(raw, str):
            enabled = _as_bool(raw, current["启用"])
        else:
            enabled = bool(raw)
    rate = current["比例"]
    for key in ("比例", "采样比例", "rate", "sample_rate"):
        if key in body:
            rate = 解析比例(body[key])
            break

    conn = 连接()
    try:
        for key, value in {
            "采样开关": "开" if enabled else "关",
            "采样比例": str(rate),
            "采样工程形态": 工程形态,
        }.items():
            conn.execute(
                "INSERT INTO 签名规(键,值) VALUES (?,?) "
                "ON CONFLICT(键) DO UPDATE SET 值=excluded.值",
                (key, value),
            )
        conn.commit()
    finally:
        conn.close()
    return 配置()


def 稳定桶(采样键: str | None = None, 事件号: str | None = None) -> int:
    key = str(采样键 or 事件号 or "")
    raw = f"{SAMPLE_SALT}:{key}".encode("utf-8")
    return int(hashlib.sha256(raw).hexdigest(), 16) % 100


def 应采样(
    事件号: str | None = None,
    比例: Any = None,
    强制: bool = False,
    *,
    采样键: str | None = None,
    启用: bool | None = None,
    **_aliases: Any,
) -> bool:
    """按一成稳定哈希抽样；采样关闭时，即使强制也不新增抄本。"""
    if 启用 is False:
        return False
    if 比例 is None or 启用 is None:
        try:
            cfg = 配置()
        except sqlite3.OperationalError:
            # 允许在尚未初始化库的纯函数测试中直接给定比例。
            cfg = {"启用": True, "比例": DEFAULT_RATE}
        if 启用 is None:
            启用 = cfg["启用"]
        if 比例 is None:
            比例 = cfg["比例"]
    if 启用 is False:
        return False
    rate = 解析比例(比例)
    if 强制 or _as_bool(_aliases.get("force") or _aliases.get("forced"), False):
        return True
    if rate <= 0:
        return False
    if rate >= 1:
        return True
    return 稳定桶(采样键=采样键, 事件号=事件号) < rate * 100


def 决定(body: dict[str, Any] | None = None, 事件号: str | None = None) -> bool:
    """从 /api/投递 请求体兼容各种可能的采样字段名。"""
    body = body or {}
    forced = bool(
        body.get("强制采样")
        or body.get("采样") is True
        or body.get("抽样") is True
        or body.get("force_sample")
        or body.get("sample") is True
    )
    disabled = body.get("采样") is False or body.get("sample") is False
    if disabled:
        return False
    key = body.get("采样键") or body.get("sample_key") or body.get("key")
    rate = body.get("采样比例") or body.get("比例")
    return 应采样(事件号=事件号, 比例=rate, 强制=forced, 采样键=key)


def _dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def 统计(conn: sqlite3.Connection | None = None) -> dict[str, Any]:
    close = conn is None
    conn = conn or 连接()
    try:
        total = conn.execute("SELECT COUNT(*) AS c FROM 采样旁路").fetchone()["c"]
        success = conn.execute(
            "SELECT COUNT(*) AS c FROM 采样旁路 WHERE 状态='成功' AND 是否影子=1"
        ).fetchone()["c"]
        return {
            "采样旁路数": total,
            "采样总数": total,
            "采样影子成功数": success,
            "影子成功数": success,
            "sample_bp_count": total,
            "shadow_success_count": success,
        }
    finally:
        if close:
            conn.close()


def _with_english_aliases(row: dict[str, Any]) -> dict[str, Any]:
    row.update({
        "sample_id": row.get("采样号"),
        "sample_key": row.get("采样键"),
        "event_id": row.get("事件号"),
        "attempt_id": row.get("尝试号"),
        "endpoint_key": row.get("端点键"),
        "track": row.get("轨道", "采样旁路"),
        "is_shadow": row.get("是否影子", 1),
        "counted_in_main": row.get("主状态计入", 0),
        "rate": row.get("采样比例", DEFAULT_RATE),
        "sampled_at": row.get("采样时"),
    })
    return row


def 采样列表(事件号: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
    conn = 连接()
    try:
        if 事件号:
            rows = conn.execute(
                "SELECT * FROM 采样旁路 WHERE 事件号=? ORDER BY 采样时 DESC, rowid DESC LIMIT ?",
                (事件号, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM 采样旁路 ORDER BY 采样时 DESC, rowid DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [_with_english_aliases(dict(r)) for r in rows]
    finally:
        conn.close()


def 抄录成功(
    conn: sqlite3.Connection,
    *,
    事件号: str,
    尝试号: str,
    端点键: str,
    签名摘要: str = "",
    投递时: str | None = None,
    采样键: str = "",
    来源: str = "投递",
    响应码: int = 200,
    说明: str = "投递成功（采样影子）",
    rate: float | None = None,
) -> dict[str, Any]:
    """在当前事务内抄写成功结果；不更新事件主状态。"""
    t = 此刻()
    cfg = 配置() if rate is None else {"比例": 解析比例(rate), "比例文本": 比例文本(解析比例(rate))}
    rate_value = float(cfg["比例"])
    rate_text = cfg["比例文本"]

    old = conn.execute("SELECT * FROM 采样旁路 WHERE 事件号=?", (事件号,)).fetchone()
    if old:
        out = dict(old)
        out.update({"新建": False, "已抄录": True, "提示": 主状态提示})
        return _with_english_aliases(out)

    采样号 = f"SMP-{uuid.uuid4().hex[:10]}"
    conn.execute(
        """
        INSERT INTO 采样旁路(
          采样号,采样键,事件号,尝试号,端点键,签名摘要,状态,轨道,是否影子,主状态计入,
          响应码,说明,投递时,采样时,采样比例,比例文本,来源
        ) VALUES (?,?,?,?,?,?, '成功','采样旁路',1,0,?,?,?,?,?,?,?)
        """,
        (
            采样号, 采样键 or 事件号, 事件号, 尝试号, 端点键, 签名摘要,
            响应码, 说明, 投递时 or t, t, rate_value, rate_text, 来源,
        ),
    )
    row = conn.execute("SELECT * FROM 采样旁路 WHERE 采样号=?", (采样号,)).fetchone()
    out = dict(row)
    out.update({"新建": True, "已抄录": True, "提示": 主状态提示, "主状态未加成功": True})
    return _with_english_aliases(out)


def 采样一次(事件号: str, *, 采样键: str | None = None, 来源: str = "手动抽样") -> dict[str, Any]:
    """把已有正式成功尝试抄到旁路。并发同事件由 UNIQUE(事件号) 幂等收口。"""
    conn = 连接()
    try:
        conn.execute("BEGIN IMMEDIATE")
        event = conn.execute("SELECT * FROM 事件 WHERE 事件号=?", (事件号,)).fetchone()
        if not event:
            raise ValueError("无此事件")

        old = conn.execute("SELECT * FROM 采样旁路 WHERE 事件号=?", (事件号,)).fetchone()
        if old:
            conn.commit()
            out = dict(old)
            out.update({"新建": False, "提示": 主状态提示, "主状态未加成功": True})
            return _with_english_aliases(out)

        attempt = conn.execute(
            "SELECT * FROM 投递尝试 WHERE 事件号=? AND 状态='成功' "
            "ORDER BY 投递时 DESC, rowid DESC LIMIT 1",
            (事件号,),
        ).fetchone()
        if not attempt:
            # 不允许通过采样接口凭空制造一笔正式成功。
            raise ValueError("主状态尚无正式成功，不能抄入采样旁路")

        cfg = 配置()
        out = 抄录成功(
            conn,
            事件号=事件号,
            尝试号=attempt["尝试号"],
            端点键=attempt["端点键"],
            签名摘要=attempt["签名摘要"],
            投递时=attempt["投递时"],
            采样键=采样键 or "",
            来源=来源,
            响应码=attempt["响应码"],
            说明="手动抽样抄写，不计主状态",
            rate=cfg["比例"],
        )
        conn.execute(
            "INSERT INTO 操作留痕(时刻,操作,事件号,详情) VALUES (?,?,?,?)",
            (此刻(), "采样旁路抄写", 事件号, out["采样号"]),
        )
        conn.commit()
        out["提示"] = 主状态提示
        out["主状态未加成功"] = True
        return _with_english_aliases(out)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def 跑一批(body: dict[str, Any] | None = None) -> dict[str, Any]:
    """按一成稳定口径扫描已有正式成功，并把命中的抄到旁路。"""
    body = body or {}
    cfg = 配置()
    rate = cfg["比例"] if body.get("比例") is None else 解析比例(body.get("比例"))
    forced = bool(body.get("强制") or body.get("强制采样") or rate >= 1)
    only_eid = body.get("事件号") or body.get("eid")

    conn = 连接()
    try:
        sql = (
            "SELECT e.事件号 AS 事件号 FROM 事件 e "
            "WHERE e.状态='已投递' "
            "AND EXISTS (SELECT 1 FROM 投递尝试 a WHERE a.事件号=e.事件号 AND a.状态='成功')"
        )
        params: tuple[Any, ...] = ()
        if only_eid:
            sql += " AND e.事件号=?"
            params = (only_eid,)
        sql += " ORDER BY e.更新时 DESC LIMIT ?"
        params = params + (int(body.get("限制") or body.get("limit") or 500),)
        ids = [r["事件号"] for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()

    copied = []
    skipped = 0
    for eid in ids:
        if forced or 应采样(事件号=eid, 比例=rate):
            row = 采样一次(eid, 采样键=body.get("采样键"), 来源="批量抽样")
            if row.get("新建"):
                copied.append(row)
        else:
            skipped += 1
    return {
        "扫描数": len(ids),
        "新增抄本数": len(copied),
        "跳过数": skipped,
        "比例": rate,
        "比例文本": 比例文本(rate),
        "抄本": copied,
        "提示": 主状态提示,
        "骨签": 骨签,
    }


# 英文调用名别名，方便 test_sample_bp_*.py 按文件名直觉导入。
should_sample = 应采样
sample_once = 采样一次
run_sample_batch = 跑一批
copy_success = 抄录成功
list_samples = 采样列表
get_config = 配置
update_config = 改配置
stable_bucket = 稳定桶
sample_one_tenth = 应采样
SAMPLE_BONE = 骨签
