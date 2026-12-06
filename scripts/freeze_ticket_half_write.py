#!/usr/bin/env python3
"""freeze_ticket_half_write.py —— 半写冻结证【清残】脚本。

现场点验链中的“半写”一步：
  1. 冻前合法灌点，记下活点水位（默认 2）；
  2. 载入夹具 fixtures/freeze_rec_torn.json（freeze_rec_torn：砍半的 MFZ 冻证），
     调用 maint_freeze_gate.注入半写冻证 把半写证拉起——冻令半写、冻证残留痕、
     并多出一条 ``点-残-...`` 残活点（活点 2 → 3）；
  3. 调用 收口半写 清残：删半写冻令/冻证残/残点，活点退回冻前水位，
     半写证据封存到单放的 ``冻证验收/`` 目录；
  4. 复核：残证再核为红（无冻证）、核账一致、清残后写口恢复绿灯可写。

用法：
  python3 scripts/freeze_ticket_half_write.py [--fixture fixtures/freeze_rec_torn.json]
退出码 0 = 清残与回滚全部符合预期；1 = 校验失败。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.modules import 教索栈  # noqa: E402
from app.modules.维护冻录写 import maint_freeze_gate as 冻闸  # noqa: E402


def 开连接(db路径: Path) -> sqlite3.Connection:
    c = sqlite3.connect(str(db路径), timeout=15.0)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA busy_timeout=15000")
    return c


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="半写冻结证清残与活点回滚")
    ap.add_argument("--fixture", type=str, default=str(ROOT / "fixtures" / "freeze_rec_torn.json"))
    ap.add_argument("--db", type=str, default="")
    ap.add_argument("--冻前点数", type=int, default=2)
    args = ap.parse_args(argv)

    夹具路径 = Path(args.fixture)
    if not 夹具路径.is_absolute():
        夹具路径 = ROOT / 夹具路径
    torn = json.loads(夹具路径.read_text(encoding="utf-8"))
    print(f"[half] 载入半写夹具：{夹具路径}")
    print(f"[half] 残证 {torn['证号']} 臂={torn['臂号']} 世代={torn.get('世代')} 缺={torn.get('缺')}")

    db路径 = Path(args.db) if args.db else Path("/tmp") / "teachcord-mfz-half-write.db"
    if db路径.exists():
        db路径.unlink()
    c = 开连接(db路径)
    失败: list[str] = []
    try:
        教索栈.初始化(c)
        冻闸.初始化(c)
        c.execute("INSERT INTO 关节态(臂号,当前摘要,更新时) VALUES('臂甲','home-甲',0.0)")
        c.commit()

        # 1) 冻前水位
        pre = 教索栈.灌一撮录点(c, args.冻前点数)
        冻前水位 = 冻闸._活点(c, torn["臂号"])
        print(f"[half] 冻前合法录点 {len(pre['行'])} 条，活点水位={冻前水位}")
        if 冻前水位 != args.冻前点数:
            失败.append(f"冻前水位 {冻前水位} != {args.冻前点数}")

        # 2) 半写冻证拉起
        inj = 冻闸.注入半写冻证(c, torn)
        拉起后 = 冻闸._活点(c, torn["臂号"])
        print(f"[half] 半写证拉起：注入残点 {inj['注入残点']}，活点 {冻前水位} → {拉起后}")
        if 拉起后 <= 冻前水位:
            失败.append("半写注入后活点未上涨，场景不成立")
        if c.execute("SELECT COUNT(*) FROM 冻证残").fetchone()[0] != 1:
            失败.append("冻证残表未留下残痕")

        # 3) 清残回滚（验收件单放 冻证验收/）
        t0 = time.time()
        rec = 冻闸.收口半写(c, 目录=冻闸.验收目录())
        清后 = 冻闸._活点(c, torn["臂号"])
        print(f"[half] 收口清残：回退点 {rec['回退点']}，清除残证 {rec['清除残证']}")
        print(f"[half] 活点退回：{拉起后} → {清后}（冻前 {冻前水位}）；验收件 {rec['验收件']}（{round(time.time()-t0,3)}s）")

        if rec["回退点"] != [p["点号"] for p in torn.get("残留点", []) if p.get("点号")]:
            失败.append(f"回退点与夹具残留点不符：{rec['回退点']}")
        if 清后 != 冻前水位:
            失败.append(f"活点 {清后} 未退回冻前水位 {冻前水位}")
        if c.execute("SELECT COUNT(*) FROM 冻证残").fetchone()[0] != 0:
            失败.append("冻证残表未清空")
        if c.execute("SELECT COUNT(*) FROM 冻令 WHERE 态='半写'").fetchone()[0] != 0:
            失败.append("半写冻令未清除")
        if c.execute("SELECT COUNT(*) FROM 录点链 WHERE 点号 LIKE '点-残-%'").fetchone()[0] != 0:
            失败.append("残活点未删除干净")
        if not rec["核账"]["一致"]:
            失败.append(f"清残后核账仍冲突：{rec['核账']['冲突']}")
        if not rec["验收件"] or not Path(rec["验收件"]).exists():
            失败.append("冻证验收目录未写出清残证据件")

        # 4) 残证再核为红 + 恢复可写
        v = 冻闸.核验冻证(c, torn["证号"])
        print(f"[half] 残证再核：有效={v['有效']} 错码={v['错码']} 原因={v['原因']}")
        if v["有效"] or v["错码"] != 冻闸.错码_票拒:
            失败.append("已清残证应核为 MAINT_FREEZE_TICKET_REJECTED")
        灯 = 冻闸.冻录灯(c, torn["臂号"])
        w = 冻闸.点录(c, torn["臂号"], 来源="half-清残后复核")
        print(f"[half] 清残后冻录灯={灯}，复核点录 ok={w['ok']} 点号={w.get('点号')}")
        if 灯 != 冻闸.灯_可录绿 or not w["ok"]:
            失败.append("清残后写口未恢复绿灯可写")

    finally:
        c.close()

    if 失败:
        print("[half] ❌ 清残校验失败：")
        for x in 失败:
            print("  -", x)
        return 1
    print("[half] ✅ 半写清残通过：活点退回冻前、残证残点清空、证据单放、残证再核红、写口恢复绿。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
