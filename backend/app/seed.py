import json
from pathlib import Path

from app.db import 连接, 预置目录
from app.modules import 教索栈
from app.modules.维护冻录写 import maint_freeze_gate as 冻闸

空桩说明 = {
    "半截录点回滚": "空桩待实装",
    "回放幂等键": "空桩待实装",
    "双臂互斥": "空桩待实装",
    "急停禁回放": "空桩待实装",
    "跨区串点禁": "空桩待实装",
    "录点世代钉": "空桩待实装",
    "满链拒录": "空桩待实装",
    "回放超时作废": "空桩待实装",
    "轨迹哈希对拍": "空桩待实装",
    "只读链禁改": "空桩待实装",
    "序空洞搁置": "空桩待实装",
    "忙点删点拒": "空桩待实装",
    "邻臂禁借点": "空桩待实装",
    "回放半截收口": "空桩待实装",
    "维护冻录写": "已实装：maint_freeze_gate（MAINT_FREEZE_OPEN / MFZ）",
    "录点容量闸": "空桩待实装",
    "急停封印写": "空桩待实装",
    "围栏迁区": "空桩待实装",
    "悬空点收口": "空桩待实装",
    "录放热切": "空桩待实装",
    "传感掩码继承": "空桩待实装",
    "同票核证": "空桩待实装",
}


def _预置臂入册(c) -> None:
    """把 fixtures/预置臂.json 的臂（臂甲主臂、臂乙辅臂）补进关节态，供邻臂票隔离。"""
    p = Path(预置目录) / "预置臂.json"
    if not p.exists():
        return
    try:
        臂表 = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return
    import hashlib

    for 臂 in 臂表:
        臂号 = 臂.get("臂号")
        if not 臂号:
            continue
        摘要 = hashlib.sha256(f"arm-{臂号}".encode("utf-8")).hexdigest()[:16]
        c.execute(
            "INSERT OR IGNORE INTO 关节态(臂号,当前摘要,更新时) VALUES(?,?,?)",
            (臂号, 摘要, 0.0),
        )


def 初始化库() -> None:
    c = 连接()
    try:
        教索栈.初始化(c)
        冻闸.初始化(c)
        for 名, 说明 in 空桩说明.items():
            c.execute(
                "INSERT OR IGNORE INTO 空桩(名,说明,态) VALUES(?,?,?)",
                (名, 说明, "空" if 名 != "维护冻录写" else "实装"),
            )
            if 名 == "维护冻录写":
                c.execute(
                    "UPDATE 空桩 SET 说明=?, 态=? WHERE 名=?",
                    ("maint_freeze_gate 已贯通：冻下拒录 MAINT_FREEZE_OPEN，MFZ 冻证可核", "实装", 名),
                )
        if c.execute("SELECT COUNT(*) FROM 急停栓").fetchone()[0] == 0:
            教索栈.清场归零(c)
        else:
            c.commit()
        # seed 冻结令已开：维护主管对臂甲签发 MFZ-臂甲-0001（世代 1）
        冻闸.种子冻结令(c)
        _预置臂入册(c)
        c.commit()
    finally:
        c.close()
