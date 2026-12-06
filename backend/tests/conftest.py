"""pytest 夹具与路径隔离。

任务点名的两个夹具：
- ``freeze_rec_ok``  ：一张完整、票印正确、可核的有效冻结证（MFZ-臂甲-0001 / 世代 1）。
- ``freeze_rec_torn``：一张砍半的半写冻结证（缺维护会话账、票印残缺、带一条残活点）。

二者与仓库 ``fixtures/freeze_rec_ok.json`` / ``fixtures/freeze_rec_torn.json``
同形同源（夹具优先读 JSON，缺失时回退到内联样例），供四测与 scripts 共用口径。
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
sys.path.insert(0, str(BACKEND))

# 测试全程使用临时数据目录/验收目录，绝不碰仓库里的 backend/data/教索.db 与 冻证验收/
os.environ.setdefault("数据目录", tempfile.mkdtemp(prefix="teachcord-pytest-data-"))
os.environ.setdefault(
    "冻证验收目录", str(Path(tempfile.gettempdir()) / "teachcord-pytest-冻证验收")
)

import pytest  # noqa: E402

from app.modules import 教索栈  # noqa: E402
from app.modules.维护冻录写 import maint_freeze_gate as 冻闸  # noqa: E402


def _读夹具_json(名: str) -> dict | None:
    p = ROOT / "fixtures" / f"{名}.json"
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return None
    return None


@pytest.fixture
def freeze_rec_ok() -> dict:
    """完整有效冻结证：臂号=臂甲、冻结世代=1、证号=MFZ-臂甲-0001、票印可核。"""
    rec = _读夹具_json("freeze_rec_ok")
    if rec is not None:
        return rec
    rec = {
        "证号": "MFZ-臂甲-0001",
        "臂号": "臂甲",
        "世代": 1,
        "签发人": 冻闸.主管,
        "态": "开",
    }
    rec["票印"] = 冻闸.票印(rec["臂号"], rec["世代"], rec["证号"], rec["签发人"])
    return rec


@pytest.fixture
def freeze_rec_torn() -> dict:
    """半写冻结证：证已落半、会话账缺失、票印残缺，并挂一条残活点。"""
    rec = _读夹具_json("freeze_rec_torn")
    if rec is not None:
        return rec
    return {
        "证号": "MFZ-臂甲-0002",
        "臂号": "臂甲",
        "世代": 2,
        "签发人": 冻闸.主管,
        "残态": "半写",
        "缺": ["维护会话账"],
        "票印": "TORN-PARTIAL",
        "残留点": [{"点号": "点-残-MFZ-臂甲-0002-0", "序": 9001}],
    }


@pytest.fixture
def db() -> sqlite3.Connection:
    """内存库：教索主链 + 维护冻录模块建表，双臂关节态就位。"""
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys = ON")
    教索栈.初始化(c)
    冻闸.初始化(c)
    c.execute("INSERT INTO 关节态(臂号,当前摘要,更新时) VALUES('臂甲','home-甲',0.0)")
    c.execute("INSERT INTO 关节态(臂号,当前摘要,更新时) VALUES('臂乙','home-乙',0.0)")
    c.commit()
    yield c
    c.close()


@pytest.fixture
def ok_gate(db, freeze_rec_ok):
    """已载入 freeze_rec_ok 的冻闸库（seed 冻结令已开的同构场景）。"""
    冻闸.载入冻证(db, freeze_rec_ok)
    return db
