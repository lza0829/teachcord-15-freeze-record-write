#!/usr/bin/env python3
"""maint_freeze_race.py —— 维护冻录写口【真双线程对撞】脚本。

两个真实 OS 线程（threading.Thread，非 asyncio、非模拟）：
  写手线程：反复调用 maint_freeze_gate.点录 冲击录点写口；
  冻令线程：与写手每轮同刻对撞，交替 下冻令 / 解冻签放（每轮新世代/MFZ 票）。

每轮用 Barrier(2) 把两线程放到同一时刻释放；每个连接独立、各自开启
BEGIN IMMEDIATE 整票事务，靠 SQLite 写锁串行化“核冻态→写录点链→记冻写账”。

对撞后钉死三条不变量（冻侧只能红）：
  1. 冻写账中所有“拒”必须是 错码=MAINT_FREEZE_OPEN 且快照冻态=开；
  2. 所有“放”的快照冻态必须是 解冻，且录点链活点数 == 放账数（无证/冻下上涨即错）；
  3. 会话账×冻令核账一致（无混写双真相），线程无异常。

用法：
  python3 scripts/maint_freeze_race.py [--rounds 240]
退出码 0 = 对撞通过；1 = 发现违例（打印明细）。
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import threading
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.modules import 教索栈  # noqa: E402
from app.modules.维护冻录写 import maint_freeze_gate as 冻闸  # noqa: E402


def 开连接(db路径: Path) -> sqlite3.Connection:
    c = sqlite3.connect(str(db路径), timeout=20.0)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA busy_timeout=20000")
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA synchronous=NORMAL")
    return c


def 建场(db路径: Path) -> None:
    if db路径.exists():
        db路径.unlink()
    for 后缀 in ("-wal", "-shm"):
        p = Path(str(db路径) + 后缀)
        if p.exists():
            p.unlink()
    c = 开连接(db路径)
    try:
        教索栈.初始化(c)
        冻闸.初始化(c)
        c.execute("INSERT INTO 关节态(臂号,当前摘要,更新时) VALUES('臂甲','home-甲',0.0)")
        c.execute("INSERT INTO 关节态(臂号,当前摘要,更新时) VALUES('臂乙','home-乙',0.0)")
        c.commit()
        # seed：冻结令已开（MFZ-臂甲-0001 / 世代 1）
        冻闸.种子冻结令(c)
    finally:
        c.close()


def 跑对撞(rounds: int, db路径: Path) -> dict:
    屏障 = threading.Barrier(2)
    写手结果: list[dict] = []
    翻冻结果: list[dict] = []
    异常: list[str] = []
    锁 = threading.Lock()

    def 写手() -> None:
        c = 开连接(db路径)
        try:
            for i in range(rounds):
                try:
                    屏障.wait(timeout=30)
                except threading.BrokenBarrierError:
                    with 锁:
                        异常.append(f"写手第{i}轮屏障破裂")
                    break
                try:
                    r = 冻闸.点录(c, "臂甲", 来源="race真双线程", 线程="写手-甲")
                    with 锁:
                        写手结果.append({"轮": i, "ok": r["ok"], "错码": r.get("错码"), "灯": r.get("冻录灯")})
                except Exception as e:  # noqa: BLE001
                    with 锁:
                        异常.append(f"写手第{i}轮异常: {e!r}\n{traceback.format_exc()}")
        finally:
            c.close()

    def 冻令手() -> None:
        c = 开连接(db路径)
        try:
            for i in range(rounds):
                try:
                    屏障.wait(timeout=30)
                except threading.BrokenBarrierError:
                    with 锁:
                        异常.append(f"冻令手第{i}轮屏障破裂")
                    break
                try:
                    snap = 冻闸.冻态快照(c, "臂甲")
                    if snap["开"]:
                        r = 冻闸.解冻签放(c, "臂甲", 签放人="race-维护主管")
                        动作 = "解冻"
                    else:
                        r = 冻闸.下冻令(c, "臂甲", 签发人="race-维护主管")
                        动作 = "下冻令"
                    with 锁:
                        翻冻结果.append(
                            {"轮": i, "动作": 动作, "ok": r.get("ok"), "证号": r.get("证号"), "世代": r.get("世代")}
                        )
                except Exception as e:  # noqa: BLE001
                    with 锁:
                        异常.append(f"冻令手第{i}轮异常: {e!r}\n{traceback.format_exc()}")
        finally:
            c.close()

    t1 = threading.Thread(target=写手, name="race-写手", daemon=True)
    t2 = threading.Thread(target=冻令手, name="race-freeze-flip", daemon=True)
    t0 = time.time()
    t1.start(); t2.start()
    t1.join(timeout=120)
    t2.join(timeout=120)
    耗时 = time.time() - t0
    return {
        "耗时秒": round(耗时, 3),
        "写手结果": 写手结果,
        "翻冻结果": 翻冻结果,
        "异常": 异常,
        "线程存活": {"写手": t1.is_alive(), "冻令手": t2.is_alive()},
    }


def 核验(db路径: Path, 对撞: dict) -> tuple[list[str], dict]:
    c = 开连接(db路径)
    违例: list[str] = []
    try:
        核 = 冻闸.核账(c, "臂甲")
        if not 核["一致"]:
            违例.extend(f"核账冲突: {x}" for x in 核["冲突"])

        分组 = c.execute(
            "SELECT 结果, 错码, 冻态, COUNT(*) n FROM 冻写账 GROUP BY 结果, 错码, 冻态"
        ).fetchall()
        红拒 = 绿放 = 其他 = 0
        for r in 分组:
            if r["结果"] == "拒":
                红拒 += r["n"]
                if r["错码"] != 冻闸.错码_冻开 or r["冻态"] != 冻闸.态_开:
                    违例.append(f"冻侧非红口径: 结果=拒 错码={r['错码']} 冻态={r['冻态']} n={r['n']}")
            elif r["结果"] == "放":
                绿放 += r["n"]
                if r["错码"] is not None or r["冻态"] != "解冻":
                    违例.append(f"放写快照异常: 错码={r['错码']} 冻态={r['冻态']} n={r['n']}")
            else:
                其他 += r["n"]
                违例.append(f"未知写账结果: {r['结果']} n={r['n']}")

        活点 = c.execute(
            "SELECT COUNT(*) FROM 录点链 WHERE 臂号='臂甲' AND 态='活'"
        ).fetchone()[0]
        if 活点 != 绿放:
            违例.append(f"活点 {活点} 与放行账 {绿放} 不一致（无证/冻下上涨即错）")

        if 对撞["异常"]:
            违例.extend(对撞["异常"][:5])
        if any(对撞["线程存活"].values()):
            违例.append("对撞线程超时仍存活")
        if 红拒 == 0:
            违例.append("未观测到冻侧红拒：对撞没有真正压到冻结窗口")

        终态 = 冻闸.冻态快照(c, "臂甲")
        统计 = {
            "轮次": len(对撞["写手结果"]),
            "红拒_MAINT_FREEZE_OPEN": 红拒,
            "绿放_解冻可写": 绿放,
            "其他账": 其他,
            "活点数": 活点,
            "翻冻动作": {
                "下冻令": sum(1 for x in 对撞["翻冻结果"] if x["动作"] == "下冻令"),
                "解冻": sum(1 for x in 对撞["翻冻结果"] if x["动作"] == "解冻"),
            },
            "终态灯": 终态["灯"],
            "终态世代": 终态["世代"],
            "核账一致": 核["一致"],
            "耗时秒": 对撞["耗时秒"],
        }
    finally:
        c.close()
    return 违例, 统计


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="维护冻录写真双线程对撞")
    ap.add_argument("--rounds", type=int, default=240, help="双线程同刻对撞轮数（默认 240）")
    ap.add_argument("--db", type=str, default="", help="SQLite 路径（默认临时目录）")
    args = ap.parse_args(argv)

    db路径 = Path(args.db) if args.db else Path(os.environ.get("TMPDIR", "/tmp")) / "teachcord-mfz-race.db"
    print(f"[race] DB: {db路径}")
    print(f"[race] 真双线程对撞 {args.rounds} 轮（写手 vs 冻令翻转，Barrier 同刻释放）")
    建场(db路径)
    t0 = time.time()
    对撞 = 跑对撞(args.rounds, db路径)
    违例, 统计 = 核验(db路径, 对撞)

    print("[race] ---- 对撞统计 ----")
    print(json.dumps(统计, ensure_ascii=False, indent=2))
    if 违例:
        print("[race] ❌ 发现违例：")
        for x in 违例:
            print("  -", x)
        try:
            冻闸._写验收件(冻闸.验收目录(), "race报告", {"通过": False, "统计": 统计, "违例": 违例}, 名前缀="race-报告")
        except Exception:  # noqa: BLE001
            pass
        print(f"[race] 结果：FAIL（{round(time.time() - t0, 2)}s）")
        return 1

    print("[race] ✅ 不变量全部成立：冻侧对撞只能红 —— 所有冻窗写均为 MAINT_FREEZE_OPEN，")
    print("       放写均发生在解冻快照且活点与放账一一对应，会话账×冻令核账一致。")
    件 = None
    try:
        件 = 冻闸._写验收件(冻闸.验收目录(), "race报告", {"通过": True, "统计": 统计}, 名前缀="race-报告")
        print(f"[race] 报告已单放：{件}")
    except Exception as e:  # noqa: BLE001
        print(f"[race] 报告落盘跳过：{e!r}")
    print(f"[race] 结果：PASS（{round(time.time() - t0, 2)}s）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
