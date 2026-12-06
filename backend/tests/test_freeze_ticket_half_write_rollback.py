"""四测之三：半写冻结证拉起后，活点退回冻前，残证清干净。

夹具 freeze_rec_torn 描述一张砍半的 MFZ 冻证（冻令半写、会话账缺失、票印残缺、
挂一条 ``点-残-...`` 活点）。流程：冻前灌 2 点（水位 2）→ 注入半写证（活点涨到 3）
→ ``收口半写`` 清残回滚 → 活点退回 2、残表/半写令清空、验收件单放 → 残证再核为红、
库恢复可写。对应 scripts/freeze_ticket_half_write.py 的脚本化清残。
"""
from __future__ import annotations

import json
from pathlib import Path

from app.modules import 教索栈
from app.modules.维护冻录写 import maint_freeze_gate as 冻闸


def test_夹具freeze_rec_torn是半写形态(freeze_rec_torn):
    assert freeze_rec_torn["证号"].startswith("MFZ-")
    assert freeze_rec_torn["残态"] == "半写"
    assert "维护会话账" in freeze_rec_torn["缺"]
    assert freeze_rec_torn["残留点"]
    assert freeze_rec_torn["票印"] != 冻闸.票印(
        freeze_rec_torn["臂号"],
        freeze_rec_torn["世代"],
        freeze_rec_torn["证号"],
        freeze_rec_torn["签发人"],
    )


def test_半写冻证拉起_活点退回冻前(db, freeze_rec_torn, tmp_path):
    c = db
    # 冻前合法水位：2 个活点
    pre = 教索栈.灌一撮录点(c, 2)
    assert pre["ok"] and len(pre["行"]) == 2
    冻前水位 = c.execute(
        "SELECT COUNT(*) FROM 录点链 WHERE 臂号='臂甲' AND 态='活'"
    ).fetchone()[0]
    assert 冻前水位 == 2

    # 半写冻结证被拉起：残证落库 + 一条无支撑残活点
    inj = 冻闸.注入半写冻证(c, freeze_rec_torn)
    assert inj["ok"] is True
    assert inj["活点"] == 3
    assert c.execute("SELECT COUNT(*) FROM 冻证残").fetchone()[0] == 1
    assert c.execute("SELECT 态 FROM 冻令 WHERE 证号=?", (freeze_rec_torn["证号"],)).fetchone()["态"] == "半写"

    # 清残收口：整票回退
    rec = 冻闸.收口半写(c, 目录=tmp_path)
    assert rec["ok"] is True
    assert rec["回退点"] == ["点-残-MFZ-臂甲-0002-0"]
    assert rec["清除残证"] == ["MFZ-臂甲-0002"]
    assert rec["活点"]["臂甲"] == 冻前水位 == 2

    # 录点链只剩冻前两点，残点删除
    活点 = c.execute(
        "SELECT COUNT(*) FROM 录点链 WHERE 臂号='臂甲' AND 态='活'"
    ).fetchone()[0]
    assert 活点 == 2
    assert c.execute("SELECT COUNT(*) FROM 录点链 WHERE 点号 LIKE '点-残-%'").fetchone()[0] == 0
    assert c.execute("SELECT COUNT(*) FROM 冻证残").fetchone()[0] == 0
    assert c.execute("SELECT COUNT(*) FROM 冻令 WHERE 态='半写'").fetchone()[0] == 0
    # 核账恢复一致（没有残留双真相）
    assert 冻闸.核账(c)["一致"] is True

    # 验收证据单放冻证验收目录
    件 = Path(rec["验收件"])
    assert 件.exists() and 件.parent == tmp_path
    证据 = json.loads(件.read_text(encoding="utf-8"))
    assert 证据["类"] == "半写清残"
    assert freeze_rec_torn["证号"] in 证据["证号集"]
    assert "点-残-MFZ-臂甲-0002-0" in 证据["回退点"]


def test_残证再核为红_清残后恢复可写(db, freeze_rec_torn):
    c = db
    教索栈.灌一撮录点(c, 1)
    冻闸.注入半写冻证(c, freeze_rec_torn)
    冻闸.收口半写(c)

    # 无冻证（残证已清）再核 → 红拒
    v = 冻闸.核验冻证(c, freeze_rec_torn["证号"])
    assert v["有效"] is False
    assert v["错码"] == "MAINT_FREEZE_TICKET_REJECTED"

    # 清残后底座干净，录点恢复绿灯可写
    assert 冻闸.冻录灯(c, "臂甲") == "可录绿"
    w = 冻闸.点录(c, "臂甲")
    assert w["ok"] is True
    assert c.execute("SELECT COUNT(*) FROM 录点链 WHERE 态='活'").fetchone()[0] == 2
