"""附加 API 层测试：main.py 挂载 /api/维护冻 路由，seed 冻结令已开，HTTP 全链口径一致。

仅在安装了 fastapi + httpx（requirements.txt 口径）时运行；纯标准库环境自动 skip。
"""
from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:  # 触发 startup：seed.初始化库（含 seed 冻结令已开）
        yield c


def test_启动即seed冻结令已开_况为冻红(client):
    r = client.get("/api/维护冻/况")
    assert r.status_code == 200
    d = r.json()
    甲 = next(x for x in d["臂表"] if x["臂号"] == "臂甲")
    assert 甲["冻结证有无"] == "有"
    assert 甲["证号"] == "MFZ-臂甲-0001"
    assert 甲["冻结世代"] == 1
    assert 甲["冻录灯"] == "冻红" and 甲["可录"] is False
    assert d["核账一致"] is True


def test_http冻下点录与主链灌点皆红_解冻转绿_再冻再红(client):
    r = client.post("/api/维护冻/点录", json={"臂号": "臂甲"})
    assert r.status_code == 200
    j = r.json()
    assert j["ok"] is False and j["错码"] == "MAINT_FREEZE_OPEN"

    r2 = client.post("/api/灌一撮录点", json={"条数": 2})
    j2 = r2.json()
    assert j2["ok"] is False and j2["错码"] == "MAINT_FREEZE_OPEN"

    t = client.post("/api/维护冻/解冻", json={"臂号": "臂甲", "签放人": "测试主管"}).json()
    assert t["ok"] is True and t["冻录灯"] == "可录绿"

    w = client.post("/api/维护冻/点录", json={"臂号": "臂甲"}).json()
    assert w["ok"] is True and w["冻录灯"] == "可录绿"

    k = client.get("/api/教索核").json()
    assert k["冻录灯"] == "可录绿" and k["冻结世代"] == 1

    v = client.post("/api/维护冻/核证", json={"证号": "MFZ-臂甲-0001", "臂号": "臂甲"}).json()
    assert v["有效"] is False and v["错码"] == "MAINT_FREEZE_TICKET_REJECTED"  # 旧票已解冻

    f = client.post("/api/维护冻/下冻令", json={"臂号": "臂甲"}).json()
    assert f["ok"] is True and f["世代"] == 2 and f["证号"].startswith("MFZ-臂甲-")

    b = client.post("/api/维护冻/点录", json={"臂号": "臂甲"}).json()
    assert b["ok"] is False and b["错码"] == "MAINT_FREEZE_OPEN"


def test_http邻臂票串被拒且邻臂隔离(client):
    # 臂乙下冻令
    f乙 = client.post("/api/维护冻/下冻令", json={"臂号": "臂乙", "证号": "MFZ-臂乙-0001", "世代": 1}).json()
    assert f乙["ok"] is True
    v = client.post("/api/维护冻/核证", json={"证号": "MFZ-臂乙-0001", "臂号": "臂甲"}).json()
    assert v["有效"] is False and v["错码"] == "MAINT_FREEZE_TICKET_REJECTED"
    # 臂甲当前也冻着（世代2），臂乙票串点录 → 票拒
    r = client.post("/api/维护冻/点录", json={"臂号": "臂甲", "证号": "MFZ-臂乙-0001"}).json()
    assert r["ok"] is False and r["错码"] == "MAINT_FREEZE_TICKET_REJECTED"


def test_http半写注入清残与导出账(client, tmp_path):
    inj = client.post("/api/维护冻/半写注入").json()
    assert inj["ok"] is True and inj["活点"] >= 1
    rec = client.post("/api/维护冻/清残", json={"目录": str(tmp_path)}).json()
    assert rec["ok"] is True and rec["清除残证"] == ["MFZ-臂甲-0002"]
    assert Path(rec["验收件"]).exists()
    ex = client.post("/api/维护冻/导出账", json={"目录": str(tmp_path)}).json()
    assert ex["ok"] is True and ex["核账一致"] is True
    assert (tmp_path / "验收索引.json").exists()
