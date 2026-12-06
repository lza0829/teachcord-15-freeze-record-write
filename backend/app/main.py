from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import seed
from app.routers import api
from app.modules.维护冻录写 import maint_freeze_gate as 冻闸

app = FastAPI(title="教索", version="0.1.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


@app.on_event("startup")
def _启动():
    seed.初始化库()


app.include_router(api)
# 维护冻录模块路由：/api/维护冻/...（与急停红钮入口分色、分路径）
app.include_router(冻闸.router or 冻闸.build_router())
