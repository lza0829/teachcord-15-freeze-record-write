"""四测之二：解冻签放后录点恢复可写，冻录灯回绿，可录水位可回翻，世代续进。

链路口径：冻下拒录 → 解冻签放 → 点录/批量灌点成功（绿）→ 再下冻令世代 +1 再红
→ 再解冻回绿；并导出维护会话账（冻证验收目录单放）。
"""
from __future__ import annotations

from pathlib import Path

from app.modules import 教索栈
from app.modules.维护冻录写 import maint_freeze_gate as 冻闸


def test_解冻签放后点录转绿可写(ok_gate, tmp_path):
    c = ok_gate
    assert 冻闸.点录(c, "臂甲")["错码"] == "MAINT_FREEZE_OPEN"

    t = 冻闸.解冻签放(c, "臂甲", 签放人="维护主管")
    assert t["ok"] is True
    assert t["态"] == "解冻"
    assert t["签放人"] == "维护主管"
    assert t["冻录灯"] == 冻闸.灯_可录绿

    snap = 冻闸.冻态快照(c, "臂甲")
    assert snap["开"] is False and snap["灯"] == "可录绿"
    assert 冻闸.冻录灯(c, "臂甲") == "可录绿"

    w = 冻闸.点录(c, "臂甲", 来源="test-解冻后点录")
    assert w["ok"] is True and w["冻录灯"] == "可录绿" and w["错码"] is None
    assert c.execute("SELECT COUNT(*) FROM 录点链 WHERE 态='活'").fetchone()[0] == 1


def test_解冻后主链批量灌点恢复(ok_gate):
    c = ok_gate
    冻闸.解冻签放(c, "臂甲")
    r = 教索栈.灌一撮录点(c, 3)
    assert r["ok"] is True
    assert len(r["行"]) == 3
    assert c.execute("SELECT COUNT(*) FROM 录点链 WHERE 臂号='臂甲' AND 态='活'").fetchone()[0] == 3
    # 冻写账里放行留痕的冻态快照必须是“解冻”
    放 = c.execute("SELECT 冻态, COUNT(*) n FROM 冻写账 WHERE 结果='放' GROUP BY 冻态").fetchall()
    assert [r["冻态"] for r in 放] == ["解冻"]


def test_可录水位红绿绿红回翻且世代续进(ok_gate):
    c = ok_gate
    水位 = lambda: c.execute(
        "SELECT COUNT(*) FROM 录点链 WHERE 臂号='臂甲' AND 态='活'"
    ).fetchone()[0]

    # 初始冻红、水位 0
    assert 冻闸.冻录灯(c, "臂甲") == "冻红" and 水位() == 0
    # 解冻 → 绿，水位可上涨（回翻）
    冻闸.解冻签放(c, "臂甲")
    assert 冻闸.冻录灯(c, "臂甲") == "可录绿"
    assert 冻闸.点录(c, "臂甲")["ok"] is True
    assert 水位() == 1
    # 再下冻令 → 新世代 2、新 MFZ 号，灯再红，写再拒
    f2 = 冻闸.下冻令(c, "臂甲", 签发人="维护主管")
    assert f2["ok"] is True and f2["世代"] == 2
    assert f2["证号"].startswith("MFZ-臂甲-") and f2["证号"] != "MFZ-臂甲-0001"
    assert 冻闸.冻录灯(c, "臂甲") == "冻红"
    r = 冻闸.点录(c, "臂甲")
    assert r["ok"] is False and r["错码"] == "MAINT_FREEZE_OPEN"
    assert 水位() == 1  # 冻下不得上涨
    # 再解冻 → 绿，水位继续可回翻上涨
    t2 = 冻闸.解冻签放(c, "臂甲")
    assert t2["世代"] == 2 and t2["冻录灯"] == "可录绿"
    assert 冻闸.点录(c, "臂甲")["ok"] is True
    assert 水位() == 2


def test_会话账记录持冻世代与签放并可导出(ok_gate, tmp_path):
    c = ok_gate
    冻闸.解冻签放(c, "臂甲", 签放人="维护主管")
    导出 = 冻闸.导出会话账(c, 目录=tmp_path)
    assert 导出["ok"] is True
    件 = Path(导出["件"])
    assert 件.parent == tmp_path and 件.exists()
    import json

    报告 = json.loads(件.read_text(encoding="utf-8"))
    assert 报告["口径"] == "维护会话账持冻令世代"
    assert 报告["前缀"] == "MFZ"
    assert 报告["核账"]["一致"] is True
    账 = [x for x in 报告["维护会话账"] if x["臂号"] == "臂甲"]
    assert 账 and 账[0]["持冻世代"] == 1 and 账[0]["态"] == "已解冻"
    assert 账[0]["解冻签放人"] == "维护主管"
    令 = [x for x in 报告["冻令冻结证"] if x["证号"] == "MFZ-臂甲-0001"][0]
    assert 令["臂号"] == "臂甲" and 令["世代"] == 1 and 令["态"] == "解冻"
    # 验收索引单放在同一目录
    assert (tmp_path / "验收索引.json").exists()


def test_无有效冻令时解冻返回明确错码(db):
    c = db
    r = 冻闸.解冻签放(c, "臂甲")
    assert r["ok"] is False
    assert r["错码"] == "MAINT_FREEZE_NO_ORDER"
