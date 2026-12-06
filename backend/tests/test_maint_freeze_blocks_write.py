"""四测之一：维护冻结令有效时，录点写口必须红拒（MAINT_FREEZE_OPEN）。

覆盖口径：
- 夹具 freeze_rec_ok 是可核冻结证（MFZ 前缀 + 臂号 + 冻结世代 + 证号 + 票印）；
- 冻结令下 ``maint_freeze_gate.点录`` 与主链 ``教索栈.灌一撮录点`` 两个写口都必须失败；
- 拒写不得在录点链留下任何活点（无证/冻下活点上涨即错）；
- 冻录灯只能是 ``冻红``，禁止冻态画可录；
- 教索核列齐 臂号 / 冻结证有无 / 活点数 / 冻结世代，且 MFZ 号与臂号同屏同行。
"""
from __future__ import annotations

from app.modules import 教索栈
from app.modules.维护冻录写 import maint_freeze_gate as 冻闸


def test_fixture_freeze_rec_ok_可核(freeze_rec_ok):
    assert freeze_rec_ok["证号"].startswith(冻闸.前缀 + "-")
    assert freeze_rec_ok["臂号"] == "臂甲"
    assert int(freeze_rec_ok["世代"]) == 1
    assert freeze_rec_ok["票印"] == 冻闸.票印(
        freeze_rec_ok["臂号"],
        freeze_rec_ok["世代"],
        freeze_rec_ok["证号"],
        freeze_rec_ok["签发人"],
    )


def test_冻结令已开_冻录灯只画冻红(ok_gate, freeze_rec_ok):
    c = ok_gate
    snap = 冻闸.冻态快照(c, "臂甲")
    assert snap["开"] is True
    assert snap["证号"] == freeze_rec_ok["证号"]
    assert snap["世代"] == 1
    assert 冻闸.冻录灯(c, "臂甲") == 冻闸.灯_冻红
    # 冻态绝不允许被画成可录绿
    assert 冻闸.冻录灯(c, "臂甲") != 冻闸.灯_可录绿


def test_点录写口冻下必红且错码钉死(ok_gate):
    c = ok_gate
    before = c.execute("SELECT COUNT(*) FROM 录点链").fetchone()[0]
    r = 冻闸.点录(c, "臂甲", 来源="test-点录")
    assert r["ok"] is False
    assert r["错码"] == "MAINT_FREEZE_OPEN"
    assert r["冻录灯"] == "冻红"
    after = c.execute("SELECT COUNT(*) FROM 录点链").fetchone()[0]
    assert before == after == 0  # 整票退：没有半条活点落库


def test_主链灌录点同口被冻闸咬下(ok_gate):
    """录点链主写（教索栈.灌一撮录点 / /api/灌一撮录点）同样必须失败。"""
    c = ok_gate
    r = 教索栈.灌一撮录点(c, 3)
    assert r["ok"] is False
    assert r["错码"] == "MAINT_FREEZE_OPEN"
    assert c.execute("SELECT COUNT(*) FROM 录点链 WHERE 态='活'").fetchone()[0] == 0
    # 教索主链的教索核视图也带出冻录灯与冻结证
    核 = 教索栈.教索核(c)
    assert 核["冻录灯"] == "冻红"
    assert 核["冻结证"] == "MFZ-臂甲-0001"
    assert 核["冻结世代"] == 1


def test_冻结证三要素可核(ok_gate, freeze_rec_ok):
    c = ok_gate
    t = 冻闸.读冻证(c, freeze_rec_ok["证号"])
    assert t is not None
    assert t["臂号"] == "臂甲"
    assert t["冻结世代"] == 1
    assert t["证号"] == "MFZ-臂甲-0001"
    assert t["票印有效"] is True
    v = 冻闸.核验冻证(c, freeze_rec_ok["证号"], "臂甲")
    assert v["有效"] is True and v["错码"] is None
    assert v["冻结世代"] == 1 and v["臂号"] == "臂甲"


def test_教索核列齐四列且MFZ与臂号同屏(ok_gate):
    c = ok_gate
    况 = 冻闸.教索核冻况(c)
    甲 = next(r for r in 况["臂表"] if r["臂号"] == "臂甲")
    # 题目点名的四列
    assert "臂号" in 甲
    assert "冻结证有无" in 甲 and 甲["冻结证有无"] == "有"
    assert "活点数" in 甲 and 甲["活点数"] == 0
    assert "冻结世代" in 甲 and 甲["冻结世代"] == 1
    # MFZ 号与臂号同屏同行
    assert 甲["MFZ号"].startswith("MFZ-")
    assert 甲["证号"] == "MFZ-臂甲-0001"
    assert 甲["臂号"] in 甲["MFZ号"]
    assert 甲["冻录灯"] == "冻红" and 甲["可录"] is False


def test_红拒留冻写账且全部带错码(ok_gate):
    c = ok_gate
    for _ in range(5):
        r = 冻闸.点录(c, "臂甲")
        assert r["错码"] == "MAINT_FREEZE_OPEN"
    账 = c.execute("SELECT 结果,错码,冻态,COUNT(*) n FROM 冻写账 GROUP BY 结果,错码,冻态").fetchall()
    assert len(账) == 1
    row = 账[0]
    assert row["结果"] == "拒" and row["错码"] == "MAINT_FREEZE_OPEN" and row["冻态"] == "开"
    assert row["n"] == 5
    assert c.execute("SELECT COUNT(*) FROM 录点链").fetchone()[0] == 0


def test_无闸底座保持原写路径(db):
    """未建冻闸表的底座库（如旧 test_主链 场景）不受影响，灌点照常。"""
    c = db
    c.execute("DROP TABLE 冻令")  # 模拟闸未建
    # 注意：其余冻表仍在但 闸已建 只看 冻令
    assert 冻闸.闸已建(c) is False
    r = 教索栈.灌一撮录点(c, 2)
    assert r["ok"] is True and len(r["行"]) == 2
