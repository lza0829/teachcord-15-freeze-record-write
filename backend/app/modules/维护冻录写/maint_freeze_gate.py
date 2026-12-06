"""维护冻录闸门（模块名 maint_freeze_gate）。

任务口径（teachcord 第 15 题：维护冻结令下的录点写口）：

- 冻结令有效时，录点写必须失败，错码固定 ``MAINT_FREEZE_OPEN``。
- 冻结证三要素可核：臂号、冻结世代、证号（``MFZ`` 前缀），另带票印防篡改。
- 冻结证口径**择一贯通**：本模块采用
  ``口径 = "维护会话账持冻令世代"`` —— 维护会话账是写口唯一 operative 真相，
  冻令（MFZ 冻结证）是它引用的凭证权威；冻录灯由 ``冻态快照`` 派生，
  不另立灯态表、写口不私藏第二张票。会话账与冻令一旦同票不符（混写双真相），
  ``核账`` 报冲突，写口 fail-closed，错码 ``MAINT_FREEZE_DUAL_TRUTH``。
- 冻结翻转与录点写在同一个 ``BEGIN IMMEDIATE`` 整票事务内判定+落库，
  对撞时整票退（拒写只留红账，不放任何录点）。
- 半写冻证由 ``注入半写冻证`` 造残、``收口半写`` 清残并把活点退回冻前水位；
  邻臂 MFZ 票禁串（``核验冻证`` 带臂号即拒）；解冻后冻录灯回绿、可录水位回翻。

边界：只咬维护冻结令下的录点写口；不碰急停禁录、力矩闩、围栏迁区。

注意：本模块【不要】加 ``from __future__ import annotations``——``build_router()``
内的 Pydantic 体模型是闭包局部类，FastAPI 解析端点注解时只查函数 ``__globals__``，
字符串前向引用无法解析到这些局部类，会把请求体误判成必填 query（422）。
去掉 future 注解后，端点定义时即在闭包作用域取到真实模型类。

核心逻辑只依赖标准库 + 传入的 sqlite3 连接（与 ``app.modules.教索栈`` 同风格），
FastAPI 路由在 ``build_router()`` 内惰性导入，保证无 fastapi 时测试/脚本仍可导入。
"""

import hashlib
import json
import os
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Callable

# ---------------------------------------------------------------------------
# 固定口径与错码 / 前缀
# ---------------------------------------------------------------------------

口径 = "维护会话账持冻令世代"
前缀 = "MFZ"
默认臂 = "臂甲"
邻臂 = "臂乙"
主管 = "维护主管"

错码_冻开 = "MAINT_FREEZE_OPEN"
错码_票拒 = "MAINT_FREEZE_TICKET_REJECTED"
错码_双真 = "MAINT_FREEZE_DUAL_TRUTH"
错码_无令 = "MAINT_FREEZE_NO_ORDER"

灯_冻红 = "冻红"
灯_可录绿 = "可录绿"

态_开 = "开"
态_解冻 = "解冻"
态_半写 = "半写"
态_持冻 = "持冻"
态_已解冻 = "已解冻"

种子证号 = "MFZ-臂甲-0001"
种子世代 = 1

DDL = """
CREATE TABLE IF NOT EXISTS 冻令 (
  证号 TEXT PRIMARY KEY,
  臂号 TEXT NOT NULL,
  世代 INTEGER NOT NULL,
  签发人 TEXT NOT NULL,
  态 TEXT NOT NULL,
  票印 TEXT NOT NULL,
  签发时 REAL NOT NULL,
  解冻时 REAL
);
CREATE TABLE IF NOT EXISTS 维护会话账 (
  会话号 TEXT PRIMARY KEY,
  臂号 TEXT NOT NULL,
  冻证号 TEXT NOT NULL,
  持冻世代 INTEGER NOT NULL,
  态 TEXT NOT NULL,
  开立时 REAL NOT NULL,
  解冻时 REAL,
  解冻签放人 TEXT,
  导出时 REAL,
  导出路 TEXT
);
CREATE TABLE IF NOT EXISTS 冻写账 (
  账行号 INTEGER PRIMARY KEY AUTOINCREMENT,
  臂号 TEXT NOT NULL,
  证号 TEXT,
  世代 INTEGER NOT NULL DEFAULT 0,
  尝试时 REAL NOT NULL,
  线程 TEXT,
  来源 TEXT,
  条数 INTEGER NOT NULL DEFAULT 1,
  结果 TEXT NOT NULL,
  错码 TEXT,
  冻态 TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS 冻证残 (
  残号 TEXT PRIMARY KEY,
  证号 TEXT NOT NULL,
  臂号 TEXT NOT NULL,
  世代 INTEGER,
  残态 TEXT NOT NULL,
  残留摘要 TEXT,
  发现时 REAL NOT NULL
);
"""


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

def _now() -> float:
    return time.time()


def _摘要(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:16]


def 票印(臂号: str, 世代: int, 证号: str, 签发人: str = 主管) -> str:
    """冻结证防伪印：臂号|世代|证号|签发人 的 sha256 前 16 位。"""
    return _摘要(f"{臂号}|{世代}|{证号}|{签发人}")


def 新证号(臂号: str, 世代: int) -> str:
    return f"{前缀}-{臂号}-G{世代:02d}-{secrets.token_hex(2).upper()}"


def 验收目录() -> Path:
    """冻证验收目录单放：默认仓库根 ``冻证验收/``，可用环境变量覆盖。"""
    env = os.environ.get("冻证验收目录")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[4] / "冻证验收"


def 初始化(c: sqlite3.Connection) -> None:
    c.executescript(DDL)
    c.commit()


def 闸已建(c: sqlite3.Connection) -> bool:
    row = c.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='冻令'"
    ).fetchone()
    return row is not None


def _活点(c: sqlite3.Connection, 臂号: str) -> int:
    return c.execute(
        "SELECT COUNT(*) FROM 录点链 WHERE 臂号=? AND 态='活'", (臂号,)
    ).fetchone()[0]


def _写验收件(目录: str | Path | None, 类: str, 数据: dict, 名前缀: str | None = None) -> Path:
    d = Path(目录) if 目录 else 验收目录()
    d.mkdir(parents=True, exist_ok=True)
    名 = f"{名前缀 or 类}-{int(_now() * 1000)}-{secrets.token_hex(2)}.json"
    p = d / 名
    p.write_text(json.dumps(数据, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    索引 = d / "验收索引.json"
    items: list[dict[str, Any]] = []
    if 索引.exists():
        try:
            items = json.loads(索引.read_text(encoding="utf-8"))
            if not isinstance(items, list):
                items = []
        except Exception:
            items = []
    items.append({"件": 名, "类": 类, "时": _now()})
    索引.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def 冻证残样例() -> dict:
    """与 fixtures/freeze_rec_torn.json / pytest 夹具 freeze_rec_torn 同形的半写冻证。"""
    return {
        "证号": "MFZ-臂甲-0002",
        "臂号": 默认臂,
        "世代": 2,
        "签发人": 主管,
        "残态": "半写",
        "缺": ["维护会话账"],
        "票印": "TORN-PARTIAL",
        "残留点": [{"点号": "点-残-MFZ-臂甲-0002-0", "序": 9001}],
    }


# ---------------------------------------------------------------------------
# 核账：会话账（持冻令世代） × 冻令（MFZ 凭证） 同票核对
# ---------------------------------------------------------------------------

def _扫描冲突(c: sqlite3.Connection, 臂号: str | None = None) -> list[str]:
    冲突: list[str] = []
    sql = """
        SELECT s.rowid AS srid, s.会话号, s.臂号 AS s臂, s.冻证号, s.持冻世代, s.态 AS 账态,
               o.证号 AS 令号, o.臂号 AS 令臂, o.世代 AS 令世代, o.态 AS 令态,
               o.票印 AS 令印, o.签发人 AS 签发人
        FROM 维护会话账 s
        LEFT JOIN 冻令 o ON o.证号 = s.冻证号
    """
    params: list[Any] = []
    if 臂号:
        sql += " WHERE s.臂号=?"
        params.append(臂号)
    sql += " ORDER BY s.rowid"
    for r in c.execute(sql, params).fetchall():
        if r["令号"] is None:
            冲突.append(f"会话账 {r['会话号']} 持有的冻证 {r['冻证号']} 在冻令中缺失（双真相）")
            continue
        if r["令臂"] != r["s臂"]:
            冲突.append(
                f"臂串：会话账 {r['会话号']} 属 {r['s臂']}，冻令 {r['令号']} 属 {r['令臂']}"
            )
        if r["令世代"] != r["持冻世代"]:
            冲突.append(
                f"世代不符：会话账 {r['会话号']} 持世代 {r['持冻世代']}，冻令 {r['令号']} 世代 {r['令世代']}"
            )
        印 = 票印(r["令臂"], r["令世代"], r["令号"], r["签发人"])
        if r["令印"] != 印:
            冲突.append(f"票印不符：冻令 {r['令号']} 可能被篡改")
    # 同一臂存在两张不同的持冻票 → 混写双真相
    for r in c.execute(
        """
        SELECT 臂号, COUNT(*) AS n, COUNT(DISTINCT 冻证号) AS t
        FROM 维护会话账 WHERE 态=? GROUP BY 臂号 HAVING n > 1 AND t > 1
        """,
        (态_持冻,),
    ).fetchall():
        冲突.append(f"臂 {r['臂号']} 同时持 {r['n']} 张不同冻证（{r['t']} 个证号）：混写双真相")
    return 冲突


def 核账(c: sqlite3.Connection, 臂号: str | None = None) -> dict:
    if not 闸已建(c):
        return {"一致": True, "冲突": [], "无闸": True}
    冲突 = _扫描冲突(c, 臂号)
    return {"一致": not 冲突, "冲突": 冲突}


def 冻态快照(c: sqlite3.Connection, 臂号: str = 默认臂) -> dict:
    """写口唯一真相解析：会话账持冻世代 × 冻令同票。灯由此派生。"""
    base = {
        "臂号": 臂号,
        "开": False,
        "双真": [],
        "错码": None,
        "证号": None,
        "世代": 0,
        "会话号": None,
        "灯": 灯_可录绿,
        "冻态文": "解冻",
        "核账一致": True,
    }
    if not 闸已建(c):
        base["冻态文"] = "无闸"
        base["无闸"] = True
        return base
    冲突 = _扫描冲突(c, 臂号)
    if 冲突:
        base.update(
            开=False,
            双真=冲突,
            错码=错码_双真,
            灯=灯_冻红,
            冻态文="双真",
            核账一致=False,
        )
        return base
    row = c.execute(
        """
        SELECT s.会话号, s.冻证号, s.持冻世代, s.态 AS 账态,
               o.态 AS 令态
        FROM 维护会话账 s LEFT JOIN 冻令 o ON o.证号 = s.冻证号
        WHERE s.臂号=? ORDER BY s.rowid DESC LIMIT 1
        """,
        (臂号,),
    ).fetchone()
    if row is None:
        return base
    base["证号"] = row["冻证号"]
    base["世代"] = row["持冻世代"] or 0
    base["会话号"] = row["会话号"]
    if row["账态"] == 态_持冻 and row["令态"] == 态_开:
        base.update(开=True, 灯=灯_冻红, 冻态文=态_开)
    else:
        base.update(开=False, 灯=灯_可录绿, 冻态文="解冻")
    return base


def 冻录灯(c: sqlite3.Connection, 臂号: str = 默认臂) -> str:
    """冻录灯：冻态只能画 ``冻红``（禁录），解冻才许 ``可录绿``。"""
    return 冻态快照(c, 臂号)["灯"]


def _验票(
    c: sqlite3.Connection, 证号: str, 臂号: str | None = None
) -> tuple[bool, str | None, dict | None, str]:
    r = c.execute("SELECT * FROM 冻令 WHERE 证号=?", (证号,)).fetchone()
    if r is None:
        return False, 错码_票拒, None, "冻证不存在（无冻证）"
    if 票印(r["臂号"], r["世代"], r["证号"], r["签发人"]) != r["票印"]:
        return False, 错码_票拒, dict(r), "票印不符，冻证被篡改"
    if 臂号 and r["臂号"] != 臂号:
        return False, 错码_票拒, dict(r), f"邻臂串票：证属 {r['臂号']}，却用于 {臂号}"
    if r["态"] != 态_开:
        return False, 错码_票拒, dict(r), f"冻证态为 {r['态']}，不是有效开令（旧票/半写票）"
    s = c.execute(
        "SELECT * FROM 维护会话账 WHERE 冻证号=? ORDER BY rowid DESC LIMIT 1", (证号,)
    ).fetchone()
    if s is None or s["臂号"] != r["臂号"] or s["持冻世代"] != r["世代"] or s["态"] != 态_持冻:
        return False, 错码_双真, dict(r), "会话账未同票持冻令世代"
    return True, None, dict(r), "ok"


def 核验冻证(c: sqlite3.Connection, 证号: str, 臂号: str | None = None) -> dict:
    ok, code, 证, 因 = _验票(c, 证号, 臂号)
    return {
        "ok": ok,
        "有效": ok,
        "错码": code,
        "原因": 因,
        "证": 证,
        "证号": 证号,
        "臂号": (证 or {}).get("臂号", 臂号),
        "冻结世代": (证 or {}).get("世代"),
    }


def 读冻证(c: sqlite3.Connection, 证号: str) -> dict | None:
    r = c.execute("SELECT * FROM 冻令 WHERE 证号=?", (证号,)).fetchone()
    if r is None:
        return None
    d = dict(r)
    d["冻结世代"] = d["世代"]
    d["票印有效"] = 票印(d["臂号"], d["世代"], d["证号"], d["签发人"]) == d["票印"]
    return d


# ---------------------------------------------------------------------------
# 签发 / 解冻（冻结翻转，整票事务）
# ---------------------------------------------------------------------------

def 载入冻证(c: sqlite3.Connection, rec: dict) -> dict:
    """按夹具记录把一张冻证连同维护会话账落库（测试/seed 用）。"""
    臂号 = rec["臂号"]
    世代 = int(rec["世代"])
    证号 = rec["证号"]
    签发人 = rec.get("签发人", 主管)
    签发时 = float(rec.get("签发时") or _now())
    印 = rec.get("票印") or 票印(臂号, 世代, 证号, 签发人)
    c.execute(
        "INSERT INTO 冻令(证号,臂号,世代,签发人,态,票印,签发时) VALUES(?,?,?,?,?,?,?)",
        (证号, 臂号, 世代, 签发人, rec.get("态", 态_开), 印, 签发时),
    )
    c.execute(
        "INSERT INTO 维护会话账(会话号,臂号,冻证号,持冻世代,态,开立时) VALUES(?,?,?,?,?,?)",
        (f"会-{证号}", 臂号, 证号, 世代, 态_持冻, 签发时),
    )
    c.commit()
    return {"ok": True, "证号": 证号, "臂号": 臂号, "世代": 世代, "票印": 印, "会话号": f"会-{证号}"}


def 种子冻结令(c: sqlite3.Connection, 臂号: str = 默认臂, 证号: str = 种子证号, 世代: int = 种子世代) -> dict:
    """seed 冻结令已开：臂甲 / 世代 1 / MFZ-臂甲-0001。幂等。"""
    if not 闸已建(c):
        初始化(c)
    cur = c.execute(
        "SELECT 证号, 世代 FROM 冻令 WHERE 臂号=? AND 态=? ORDER BY rowid DESC LIMIT 1",
        (臂号, 态_开),
    ).fetchone()
    if cur is not None:
        return {"ok": True, "幂等": True, "证号": cur["证号"], "臂号": 臂号, "世代": cur["世代"], "冻录灯": 灯_冻红}
    rec = {"证号": 证号, "臂号": 臂号, "世代": 世代, "签发人": 主管, "态": 态_开}
    return 载入冻证(c, rec)


def 下冻令(
    c: sqlite3.Connection,
    臂号: str = 默认臂,
    签发人: str = 主管,
    证号: str | None = None,
    世代: int | None = None,
) -> dict:
    """维护主管签发冻结令：冻令 + 维护会话账持世代，同刻整票落库。已有有效开令则幂等返回。"""
    c.execute("BEGIN IMMEDIATE")
    try:
        snap = 冻态快照(c, 臂号)
        if snap["开"] and not snap["双真"]:
            c.commit()
            return {
                "ok": True,
                "幂等": True,
                "证号": snap["证号"],
                "臂号": 臂号,
                "世代": snap["世代"],
                "票印": None,
                "会话号": snap["会话号"],
                "态": 态_开,
                "冻录灯": 灯_冻红,
                "签发人": 签发人,
            }
        if 世代 is None:
            世代 = c.execute(
                "SELECT COALESCE(MAX(世代),0)+1 FROM 冻令 WHERE 臂号=?", (臂号,)
            ).fetchone()[0]
        if not 证号:
            证号 = 新证号(臂号, int(世代))
        印 = 票印(臂号, int(世代), 证号, 签发人)
        ts = _now()
        会话号 = f"会-{证号}"
        c.execute(
            "INSERT INTO 冻令(证号,臂号,世代,签发人,态,票印,签发时) VALUES(?,?,?,?,?,?,?)",
            (证号, 臂号, int(世代), 签发人, 态_开, 印, ts),
        )
        c.execute(
            "INSERT INTO 维护会话账(会话号,臂号,冻证号,持冻世代,态,开立时) VALUES(?,?,?,?,?,?)",
            (会话号, 臂号, 证号, int(世代), 态_持冻, ts),
        )
        c.commit()
    except Exception:
        c.rollback()
        raise
    return {
        "ok": True,
        "幂等": False,
        "证号": 证号,
        "臂号": 臂号,
        "世代": int(世代),
        "票印": 印,
        "会话号": 会话号,
        "态": 态_开,
        "冻录灯": 灯_冻红,
        "签发人": 签发人,
        "签发时": ts,
    }


def 解冻签放(c: sqlite3.Connection, 臂号: str = 默认臂, 签放人: str = 主管) -> dict:
    """解冻签放：冻令置解冻、会话账置已解冻（同票整票退），冻录灯回绿。"""
    c.execute("BEGIN IMMEDIATE")
    try:
        snap = 冻态快照(c, 臂号)
        if not snap["开"] or snap["双真"]:
            c.commit()
            return {
                "ok": False,
                "错码": 错码_无令,
                "臂号": 臂号,
                "原因": "该臂无有效冻结令可解冻" if not snap["双真"] else "核账双真相，拒绝解冻",
                "冲突": snap["双真"],
            }
        证号 = snap["证号"]
        会话号 = snap["会话号"]
        世代 = snap["世代"]
        ts = _now()
        c.execute(
            "UPDATE 冻令 SET 态=?, 解冻时=? WHERE 证号=? AND 态=?",
            (态_解冻, ts, 证号, 态_开),
        )
        c.execute(
            "UPDATE 维护会话账 SET 态=?, 解冻时=?, 解冻签放人=? WHERE 会话号=? AND 态=?",
            (态_已解冻, ts, 签放人, 会话号, 态_持冻),
        )
        c.commit()
    except Exception:
        c.rollback()
        raise
    return {
        "ok": True,
        "臂号": 臂号,
        "证号": 证号,
        "世代": 世代,
        "态": 态_解冻,
        "签放人": 签放人,
        "解冻时": ts,
        "冻录灯": 灯_可录绿,
    }


# ---------------------------------------------------------------------------
# 写口：录点主写（整票事务 + 冻写账旁听留痕）
# ---------------------------------------------------------------------------

def _写账(
    c: sqlite3.Connection,
    臂号: str,
    snap: dict,
    ts: float,
    线程: str,
    结果: str,
    错码: str | None,
    来源: str,
    条数: int,
) -> None:
    c.execute(
        """INSERT INTO 冻写账
           (臂号,证号,世代,尝试时,线程,来源,条数,结果,错码,冻态)
           VALUES(?,?,?,?,?,?,?,?,?,?)""",
        (
            臂号,
            snap.get("证号"),
            snap.get("世代", 0) or 0,
            ts,
            线程,
            来源,
            条数,
            结果,
            错码,
            snap.get("冻态文", "?"),
        ),
    )


def _拒回(臂号: str, snap: dict, code: str, 原因: str) -> dict:
    return {
        "ok": False,
        "错码": code,
        "原因": 原因,
        "臂号": 臂号,
        "证号": snap.get("证号"),
        "世代": snap.get("世代", 0),
        "冻录灯": 灯_冻红,
        "冲突": snap.get("双真") or [],
    }


def 点录(
    c: sqlite3.Connection,
    臂号: str = 默认臂,
    证号: str | None = None,
    位姿摘要: str | None = None,
    来源: str = "点录",
    线程: str | None = None,
) -> dict:
    """录点写口（单点）。冻结有效必红拒；同刻翻转与本写在同一写事务内串行，整票退。"""
    ts = _now()
    线程名 = 线程 or threading.current_thread().name
    c.execute("BEGIN IMMEDIATE")
    try:
        snap = 冻态快照(c, 臂号)
        if snap["双真"]:
            _写账(c, 臂号, snap, ts, 线程名, "拒", 错码_双真, 来源, 1)
            c.commit()
            return _拒回(臂号, snap, 错码_双真, "会话账与冻令混写双真相，写口 fail-closed")
        if 证号 is not None:
            ok, code, _证, 因 = _验票(c, 证号, 臂号)
            if not ok:
                _写账(c, 臂号, snap, ts, 线程名, "拒", code or 错码_票拒, 来源, 1)
                c.commit()
                return _拒回(臂号, snap, code or 错码_票拒, 因)
        if snap["开"]:
            _写账(c, 臂号, snap, ts, 线程名, "拒", 错码_冻开, 来源, 1)
            c.commit()
            return _拒回(臂号, snap, 错码_冻开, "维护冻结令有效，录点写口必须失败")

        # 放行：录点链主写一条活点
        点号 = f"点-MFZ-{int(ts * 1000)}-{secrets.token_hex(3)}"
        序 = c.execute(
            "SELECT COALESCE(MAX(序),0)+1 FROM 录点链 WHERE 臂号=?", (臂号,)
        ).fetchone()[0]
        摘要 = 位姿摘要 or _摘要(f"mfz-pose-{臂号}-{ts}-{secrets.token_hex(2)}")
        c.execute(
            "INSERT INTO 录点链(点号,臂号,位姿摘要,序,态) VALUES(?,?,?,?,?)",
            (点号, 臂号, 摘要, int(序), "活"),
        )
        c.execute(
            "UPDATE 关节态 SET 当前摘要=?,更新时=? WHERE 臂号=?",
            (摘要, ts, 臂号),
        )
        _写账(c, 臂号, snap, ts, 线程名, "放", None, 来源, 1)
        c.commit()
    except Exception:
        c.rollback()
        raise
    return {
        "ok": True,
        "点号": 点号,
        "臂号": 臂号,
        "序": int(序),
        "位姿摘要": 摘要,
        "证号": snap.get("证号"),
        "世代": snap.get("世代", 0),
        "冻录灯": 灯_可录绿,
        "错码": None,
    }


def 灌录点受控(c: sqlite3.Connection, 条数: int = 3, 臂号: str = 默认臂, 来源: str = "灌一撮录点") -> dict:
    """批量录点写口（教索栈.灌一撮录点 在冻闸已建时委托本函数）。整批同票，冻下整批退。"""
    n = max(1, min(int(条数), 6))
    ts = _now()
    线程名 = threading.current_thread().name
    c.execute("BEGIN IMMEDIATE")
    try:
        snap = 冻态快照(c, 臂号)
        if snap["双真"]:
            _写账(c, 臂号, snap, ts, 线程名, "拒", 错码_双真, 来源, n)
            c.commit()
            return _拒回(臂号, snap, 错码_双真, "核账双真相，批量录点整票拒")
        if snap["开"]:
            _写账(c, 臂号, snap, ts, 线程名, "拒", 错码_冻开, 来源, n)
            c.commit()
            return _拒回(臂号, snap, 错码_冻开, f"维护冻结令有效，{n} 条录点整批失败")

        base序 = c.execute(
            "SELECT COALESCE(MAX(序),0) FROM 录点链 WHERE 臂号=?", (臂号,)
        ).fetchone()[0]
        行 = []
        摘要最后 = None
        for i in range(n):
            点号 = f"点-MFZ-{int(ts * 1000)}-{i}-{secrets.token_hex(2)}"
            序 = int(base序) + i + 1
            摘要 = _摘要(f"mfz-batch-{臂号}-{ts}-{i}-{secrets.token_hex(2)}")
            c.execute(
                "INSERT INTO 录点链(点号,臂号,位姿摘要,序,态) VALUES(?,?,?,?,?)",
                (点号, 臂号, 摘要, 序, "活"),
            )
            行.append({"点号": 点号, "序": 序})
            摘要最后 = 摘要
        c.execute(
            "UPDATE 关节态 SET 当前摘要=?,更新时=? WHERE 臂号=?",
            (摘要最后, ts, 臂号),
        )
        _写账(c, 臂号, snap, ts, 线程名, "放", None, 来源, n)
        c.commit()
    except Exception:
        c.rollback()
        raise
    return {
        "ok": True,
        "行": 行,
        "臂号": 臂号,
        "条数": n,
        "证号": snap.get("证号"),
        "世代": snap.get("世代", 0),
        "冻录灯": 灯_可录绿,
    }


# ---------------------------------------------------------------------------
# 半写冻证：造残与清残回滚
# ---------------------------------------------------------------------------

def 注入半写冻证(c: sqlite3.Connection, rec: dict | None = None) -> dict:
    """模拟半写冻结证被拉起：冻令落半写态、冻证残留痕，并产生一条无冻证支撑的残活点。"""
    rec = rec or 冻证残样例()
    证号 = rec["证号"]
    臂号 = rec["臂号"]
    世代 = int(rec.get("世代", 0) or 0)
    签发人 = rec.get("签发人", 主管)
    ts = _now()
    c.execute("BEGIN IMMEDIATE")
    try:
        印 = rec.get("票印") or 票印(臂号, 世代, 证号, 签发人)
        c.execute(
            "INSERT OR REPLACE INTO 冻令(证号,臂号,世代,签发人,态,票印,签发时) VALUES(?,?,?,?,?,?,?)",
            (证号, 臂号, 世代, 签发人, 态_半写, 印, float(rec.get("签发时") or ts)),
        )
        c.execute(
            "INSERT OR REPLACE INTO 冻证残(残号,证号,臂号,世代,残态,残留摘要,发现时) VALUES(?,?,?,?,?,?,?)",
            (
                f"残-{证号}",
                证号,
                臂号,
                世代,
                态_半写,
                json.dumps({"缺": rec.get("缺", ["维护会话账"]), "夹具": "freeze_rec_torn"}, ensure_ascii=False),
                ts,
            ),
        )
        残留点 = rec.get("残留点") or [{}]
        base序 = c.execute(
            "SELECT COALESCE(MAX(序),0) FROM 录点链 WHERE 臂号=?", (臂号,)
        ).fetchone()[0]
        残点: list[str] = []
        for i, p in enumerate(残留点):
            p = p or {}
            点号 = p.get("点号") or f"点-残-{证号}-{i}"
            序 = int(p.get("序") or (base序 + i + 1))
            c.execute(
                "INSERT OR REPLACE INTO 录点链(点号,臂号,位姿摘要,序,态) VALUES(?,?,?,?,?)",
                (点号, 臂号, _摘要(f"torn-{证号}-{i}-{ts}"), 序, "活"),
            )
            残点.append(点号)
        c.commit()
    except Exception:
        c.rollback()
        raise
    return {
        "ok": True,
        "证号": 证号,
        "臂号": 臂号,
        "注入残点": 残点,
        "活点": _活点(c, 臂号),
    }


def 收口半写(c: sqlite3.Connection, 目录: str | Path | None = None) -> dict:
    """清残：删除半写冻证/残账，把残点回退，活点退回冻前水位；证据单放验收目录。"""
    ts = _now()
    c.execute("BEGIN IMMEDIATE")
    try:
        残行 = [dict(r) for r in c.execute("SELECT * FROM 冻证残").fetchall()]
        半令 = [dict(r) for r in c.execute("SELECT * FROM 冻令 WHERE 态=?", (态_半写,)).fetchall()]
        证号集 = sorted({r["证号"] for r in 残行} | {r["证号"] for r in 半令})
        回退点: list[str] = []
        for 证 in 证号集:
            for r in c.execute("SELECT 点号 FROM 录点链 WHERE 点号 LIKE ?", (f"点-残-{证}-%",)).fetchall():
                c.execute("DELETE FROM 录点链 WHERE 点号=?", (r["点号"],))
                回退点.append(r["点号"])
        for r in c.execute("SELECT 点号 FROM 录点链 WHERE 点号 LIKE '点-残-%'").fetchall():
            if r["点号"] not in 回退点:
                c.execute("DELETE FROM 录点链 WHERE 点号=?", (r["点号"],))
                回退点.append(r["点号"])
        证据 = {
            "收口时": ts,
            "类": "半写清残",
            "半写冻令": 半令,
            "冻证残账": 残行,
            "证号集": 证号集,
            "回退点": 回退点,
        }
        c.execute("DELETE FROM 冻证残")
        c.execute("DELETE FROM 冻令 WHERE 态=?", (态_半写,))
        if 证号集:
            ph = ",".join("?" * len(证号集))
            c.execute(f"DELETE FROM 维护会话账 WHERE 冻证号 IN ({ph})", 证号集)
        c.commit()
    except Exception:
        c.rollback()
        raise
    件 = None
    try:
        件 = _写验收件(目录, "半写清残", 证据)
    except Exception as e:  # 验收件落盘失败不应让清残结果失真
        证据["验收件错误"] = str(e)
    活点 = {臂: _活点(c, 臂) for 臂 in {r["臂号"] for r in 半令} | {默认臂}}
    return {
        "ok": True,
        "回退点": 回退点,
        "清除残证": 证号集,
        "验收件": str(件) if 件 else None,
        "活点": 活点,
        "核账": 核账(c),
    }


# ---------------------------------------------------------------------------
# 导出维护会话账（验收链最后一步）
# ---------------------------------------------------------------------------

def 导出会话账(c: sqlite3.Connection, 目录: str | Path | None = None) -> dict:
    核 = 核账(c)
    账 = [dict(r) for r in c.execute("SELECT * FROM 维护会话账 ORDER BY rowid").fetchall()]
    令 = [dict(r) for r in c.execute("SELECT * FROM 冻令 ORDER BY rowid").fetchall()]
    写账 = [dict(r) for r in c.execute("SELECT * FROM 冻写账 ORDER BY rowid").fetchall()]
    报告 = {
        "导出时": _now(),
        "口径": 口径,
        "前缀": 前缀,
        "核账": 核,
        "维护会话账": 账,
        "冻令冻结证": 令,
        "冻写账留痕": 写账,
    }
    件 = _写验收件(目录, "会话账导出", 报告, 名前缀="维护会话账")
    ts = _now()
    c.execute("UPDATE 维护会话账 SET 导出时=?, 导出路=? WHERE 导出时 IS NULL OR 导出时=0", (ts, str(件)))
    c.commit()
    return {
        "ok": True,
        "件": str(件),
        "目录": str(件.parent),
        "会话数": len(账),
        "冻令数": len(令),
        "写账数": len(写账),
        "核账一致": 核["一致"],
    }


# ---------------------------------------------------------------------------
# 教索核 / 总况视图（三页同刷的同一数据源）
# ---------------------------------------------------------------------------

def 教索核冻况(c: sqlite3.Connection) -> dict:
    if not 闸已建(c):
        return {"ok": True, "无闸": True, "臂表": [], "核账一致": True, "冲突": []}
    arms: set[str] = {默认臂, 邻臂}
    for t, col in (("冻令", "臂号"), ("维护会话账", "臂号"), ("关节态", "臂号")):
        try:
            for r in c.execute(f"SELECT DISTINCT {col} AS a FROM {t}").fetchall():
                arms.add(r["a"])
        except sqlite3.Error:
            pass
    臂表: list[dict[str, Any]] = []
    for 臂 in sorted(arms):
        snap = 冻态快照(c, 臂)
        行 = {
            "臂号": 臂,
            "冻结证有无": "有" if snap["证号"] else "无",
            "证号": snap["证号"] or "",
            "MFZ号": snap["证号"] or "",
            "冻结世代": snap["世代"],
            "活点数": _活点(c, 臂),
            "冻录灯": snap["灯"],
            "可录": (not snap["开"]) and (not snap["双真"]),
            "核账一致": not snap["双真"],
            "错码": snap["错码"],
        }
        臂表.append(行)
    核 = 核账(c)
    return {"ok": True, "臂表": 臂表, "核账一致": 核["一致"], "冲突": 核["冲突"]}


def 总况(c: sqlite3.Connection) -> dict:
    况 = 教索核冻况(c)
    if 闸已建(c):
        况.update(
            冻令数=c.execute("SELECT COUNT(*) FROM 冻令").fetchone()[0],
            持冻会话=c.execute("SELECT COUNT(*) FROM 维护会话账 WHERE 态=?", (态_持冻,)).fetchone()[0],
            拒写数=c.execute("SELECT COUNT(*) FROM 冻写账 WHERE 结果='拒'").fetchone()[0],
            放写数=c.execute("SELECT COUNT(*) FROM 冻写账 WHERE 结果='放'").fetchone()[0],
            残证数=c.execute("SELECT COUNT(*) FROM 冻证残").fetchone()[0],
        )
    return 况


# ---------------------------------------------------------------------------
# FastAPI 路由（惰性导入 fastapi，核心模块保持纯标准库可测）
# ---------------------------------------------------------------------------

def build_router():
    from fastapi import APIRouter, HTTPException
    from pydantic import BaseModel

    from app.db import 连接

    r = APIRouter(prefix="/api/维护冻", tags=["维护冻录"])

    class 臂体(BaseModel):
        臂号: str = 默认臂

    class 下冻体(BaseModel):
        臂号: str = 默认臂
        签发人: str = 主管
        证号: str | None = None
        世代: int | None = None

    class 解冻体(BaseModel):
        臂号: str = 默认臂
        签放人: str = 主管

    class 点录体(BaseModel):
        臂号: str = 默认臂
        证号: str | None = None
        位姿摘要: str | None = None

    class 核证体(BaseModel):
        证号: str
        臂号: str | None = None

    class 导出体(BaseModel):
        目录: str | None = None

    def _conn():
        return 连接()

    @r.get("/况")
    def _况():
        c = _conn()
        try:
            return 总况(c)
        finally:
            c.close()

    @r.get("/教索核")
    def _教索核():
        c = _conn()
        try:
            return 教索核冻况(c)
        finally:
            c.close()

    @r.get("/证列表")
    def _证列表():
        c = _conn()
        try:
            return [dict(x) for x in c.execute("SELECT * FROM 冻令 ORDER BY rowid").fetchall()]
        finally:
            c.close()

    @r.get("/账列表")
    def _账列表():
        c = _conn()
        try:
            return [dict(x) for x in c.execute("SELECT * FROM 维护会话账 ORDER BY rowid").fetchall()]
        finally:
            c.close()

    @r.get("/写账")
    def _写账():
        c = _conn()
        try:
            return [dict(x) for x in c.execute("SELECT * FROM 冻写账 ORDER BY rowid DESC LIMIT 500").fetchall()]
        finally:
            c.close()

    @r.post("/下冻令")
    def _下冻令(b: 下冻体):
        c = _conn()
        try:
            return 下冻令(c, b.臂号, b.签发人, b.证号, b.世代)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        finally:
            c.close()

    @r.post("/解冻")
    def _解冻(b: 解冻体):
        c = _conn()
        try:
            return 解冻签放(c, b.臂号, b.签放人)
        finally:
            c.close()

    @r.post("/点录")
    def _点录(b: 点录体):
        c = _conn()
        try:
            return 点录(c, b.臂号, b.证号, b.位姿摘要)
        finally:
            c.close()

    @r.post("/核证")
    def _核证(b: 核证体):
        c = _conn()
        try:
            return 核验冻证(c, b.证号, b.臂号)
        finally:
            c.close()

    @r.post("/导出账")
    def _导出账(b: 导出体):
        c = _conn()
        try:
            return 导出会话账(c, b.目录)
        finally:
            c.close()

    @r.post("/清残")
    def _清残(b: 导出体):
        c = _conn()
        try:
            return 收口半写(c, b.目录)
        finally:
            c.close()

    @r.post("/半写注入")
    def _半写注入():
        c = _conn()
        try:
            return 注入半写冻证(c)
        finally:
            c.close()

    return r


try:  # 有 fastapi 时直接暴露 router；无 fastapi 的纯测试环境仍可导入核心
    router = build_router()
except Exception:  # pragma: no cover
    router = None
