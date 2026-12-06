"""四测之四：被盗/邻臂/篡改/旧票冻结证一律拒，邻臂冻结票禁串，混写双真相即错。

场景：
- 臂甲持 MFZ-臂甲-0001（世代 1，开），臂乙另持 MFZ-臂乙-0001（世代 1，开）；
- 拿臂乙票去核/写臂甲 → MAINT_FREEZE_TICKET_REJECTED（邻臂票禁串），且不增活点；
- 篡改票印、伪造不存在证号、重放已解冻旧票 → 核验红拒；
- 写口显式呈递被盗票时同样红拒；臂乙冻结不影响臂甲解冻后写入（双向隔离）；
- 人为混写会话账世代造成双真相 → 核账冲突，写口 fail-closed（MAINT_FREEZE_DUAL_TRUTH）。
"""
from __future__ import annotations

from app.modules.维护冻录写 import maint_freeze_gate as 冻闸


def _双臂双冻(db, freeze_rec_ok):
    冻闸.载入冻证(db, freeze_rec_ok)  # 臂甲 MFZ-臂甲-0001 G1 开
    乙 = {
        "证号": "MFZ-臂乙-0001",
        "臂号": "臂乙",
        "世代": 1,
        "签发人": 冻闸.主管,
        "态": "开",
    }
    乙["票印"] = 冻闸.票印(乙["臂号"], 乙["世代"], 乙["证号"], 乙["签发人"])
    冻闸.载入冻证(db, 乙)
    return 乙


def test_邻臂冻结票禁串_核证(db, freeze_rec_ok):
    c = db
    乙 = _双臂双冻(c, freeze_rec_ok)
    # 臂乙的票拿去核臂甲 → 拒
    v = 冻闸.核验冻证(c, 乙["证号"], "臂甲")
    assert v["有效"] is False
    assert v["错码"] == "MAINT_FREEZE_TICKET_REJECTED"
    assert "邻臂串票" in v["原因"]
    # 臂甲自己的票核臂甲 → 有效
    assert 冻闸.核验冻证(c, freeze_rec_ok["证号"], "臂甲")["有效"] is True
    # 臂乙自己的票核臂乙 → 有效
    assert 冻闸.核验冻证(c, 乙["证号"], "臂乙")["有效"] is True


def test_邻臂票串写口被拒且不涨活点(db, freeze_rec_ok):
    c = db
    乙 = _双臂双冻(c, freeze_rec_ok)
    before = c.execute("SELECT COUNT(*) FROM 录点链").fetchone()[0]
    # 臂甲冻着，却呈递臂乙的被盗/邻臂票点录 → 票拒（比冻开更具体），整票退
    r = 冻闸.点录(c, "臂甲", 证号=乙["证号"], 来源="stolen")
    assert r["ok"] is False
    assert r["错码"] == "MAINT_FREEZE_TICKET_REJECTED"
    assert c.execute("SELECT COUNT(*) FROM 录点链").fetchone()[0] == before
    # 不带票走真相口径：臂甲仍冻 → MAINT_FREEZE_OPEN
    r2 = 冻闸.点录(c, "臂甲")
    assert r2["ok"] is False and r2["错码"] == "MAINT_FREEZE_OPEN"


def test_篡改与伪造与重放旧票皆拒(db, freeze_rec_ok):
    c = db
    _双臂双冻(c, freeze_rec_ok)
    # 伪造不存在的证号
    assert 冻闸.核验冻证(c, "MFZ-臂甲-9999", "臂甲")["错码"] == "MAINT_FREEZE_TICKET_REJECTED"
    # 篡改票印
    c.execute("UPDATE 冻令 SET 票印='deadbeefdeadbeef' WHERE 证号=?", (freeze_rec_ok["证号"],))
    c.commit()
    v = 冻闸.核验冻证(c, freeze_rec_ok["证号"], "臂甲")
    assert v["有效"] is False and v["错码"] == "MAINT_FREEZE_TICKET_REJECTED"
    assert "篡改" in v["原因"]
    # 重放已解冻旧票：先把臂甲解冻（需先修复票印——直接恢复）
    c.execute(
        "UPDATE 冻令 SET 票印=? WHERE 证号=?",
        (冻闸.票印("臂甲", 1, "MFZ-臂甲-0001", 冻闸.主管), freeze_rec_ok["证号"]),
    )
    c.commit()
    assert 冻闸.解冻签放(c, "臂甲")["ok"] is True
    v2 = 冻闸.核验冻证(c, freeze_rec_ok["证号"], "臂甲")
    assert v2["有效"] is False and v2["错码"] == "MAINT_FREEZE_TICKET_REJECTED"
    assert "解冻" in v2["原因"]


def test_邻臂冻结互不连坐_双向隔离(db, freeze_rec_ok):
    c = db
    _双臂双冻(c, freeze_rec_ok)
    # 臂甲解冻，臂乙仍冻：臂甲可写，臂乙必红
    assert 冻闸.解冻签放(c, "臂甲")["ok"] is True
    ra = 冻闸.点录(c, "臂甲")
    assert ra["ok"] is True
    rb = 冻闸.点录(c, "臂乙")
    assert rb["ok"] is False and rb["错码"] == "MAINT_FREEZE_OPEN"
    # 教索核两行各说各话
    况 = {r["臂号"]: r for r in 冻闸.教索核冻况(c)["臂表"]}
    assert 况["臂甲"]["冻结证有无"] == "有" and 况["臂甲"]["冻录灯"] == "可录绿"
    assert 况["臂乙"]["冻结证有无"] == "有" and 况["臂乙"]["冻结世代"] == 1
    assert 况["臂乙"]["冻录灯"] == "冻红" and 况["臂乙"]["活点数"] == 0


def test_混写双真相_核账报冲突写口failclosed(db, freeze_rec_ok):
    c = db
    冻闸.载入冻证(db, freeze_rec_ok)
    # 混写：会话账持冻世代被改成 99，与冻令世代 1 对不上（双真相）
    c.execute("UPDATE 维护会话账 SET 持冻世代=99 WHERE 会话号='会-MFZ-臂甲-0001'")
    c.commit()
    k = 冻闸.核账(c, "臂甲")
    assert k["一致"] is False
    assert any("世代不符" in x for x in k["冲突"])
    况 = 冻闸.教索核冻况(c)
    assert 况["核账一致"] is False
    甲 = next(r for r in 况["臂表"] if r["臂号"] == "臂甲")
    assert 甲["核账一致"] is False and 甲["冻录灯"] == "冻红"
    # 写口 fail-closed，错码双真相，且不落点
    r = 冻闸.点录(c, "臂甲")
    assert r["ok"] is False and r["错码"] == "MAINT_FREEZE_DUAL_TRUTH"
    assert c.execute("SELECT COUNT(*) FROM 录点链").fetchone()[0] == 0
