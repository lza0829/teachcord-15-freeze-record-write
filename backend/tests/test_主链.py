from app.db import 连接, 库路径
from app.modules import 教索栈


def setup_function():
    if 库路径.exists():
        库路径.unlink()
    c = 连接()
    教索栈.初始化(c)
    教索栈.清场归零(c)
    c.close()


def test_灌录点与回放():
    c = 连接()
    r = 教索栈.灌一撮录点(c, 3)
    assert r["ok"] and len(r["行"]) == 3
    r2 = 教索栈.开回放(c)
    assert r2["ok"]
    g = 教索栈.情概况(c)
    assert g["录点活"] == 3 and g["回放中"] == 1
    c.close()


def test_急停打断回放():
    c = 连接()
    教索栈.灌一撮录点(c, 2)
    教索栈.开回放(c)
    r = 教索栈.扳急停(c)
    assert r["ok"] and r["急停"] == "扳"
    assert 教索栈.情概况(c)["回放中"] == 0
    bad = 教索栈.开回放(c)
    assert bad["ok"] is False and bad["错码"] == "急停已扳"
    c.close()


def test_教索核半截脏():
    c = 连接()
    教索栈.灌一撮录点(c, 1)
    教索栈.半截录点(c)
    k = 教索栈.教索核(c)
    assert k["核对位"] == "未齐" and k["半截脏"] is True
    c.close()
