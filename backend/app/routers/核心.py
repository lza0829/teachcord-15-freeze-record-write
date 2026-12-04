from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.db import 连接
from app.modules import 教索栈

api = APIRouter()


class 窗体(BaseModel):
    条数: int = Field(default=3, ge=1, le=8)


def _run(fn, *a, **kw):
    c = 连接()
    try:
        return fn(c, *a, **kw)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    finally:
        c.close()


@api.get("/api/健康")
def 健康():
    return {"ok": True, "名": "教索"}


@api.get("/api/情概况")
def 情概况():
    return _run(教索栈.情概况)


@api.get("/api/列表/{name}")
def 列表(name: str):
    return _run(教索栈.列表, name)


@api.post("/api/清场归零")
def 清场归零():
    return _run(教索栈.清场归零)


@api.post("/api/灌一撮录点")
def 灌一撮录点(body: 窗体):
    return _run(教索栈.灌一撮录点, body.条数)


@api.post("/api/开回放")
def 开回放():
    return _run(教索栈.开回放)


@api.post("/api/扳急停")
def 扳急停():
    return _run(教索栈.扳急停)


@api.post("/api/松急停")
def 松急停():
    return _run(教索栈.松急停)


@api.post("/api/半截录点")
def 半截录点():
    return _run(教索栈.半截录点)


@api.get("/api/教索核")
def 教索核():
    return _run(教索栈.教索核)
