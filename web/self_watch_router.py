"""Shared watchlist UI. Mutations require an administrator and same-origin JS."""
from datetime import datetime

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, StrictBool

from core.realtime.self_watch import SelfWatchStore
from core.realtime.trading_session import shanghai_now, realtime_session_status


class WatchInput(BaseModel):
    code: str = Field(pattern=r"^(?:00|30|60|68|43|83|87|92)\d{4}$")
    name: str = Field(default="", max_length=32)
    enabled: StrictBool = True
    notify: StrictBool = True


def self_watch_router(templates, store=None):
    router = APIRouter()
    store = store or SelfWatchStore()

    def authorize(request, *, write=False):
        user = getattr(request.state, "user", None)
        if not user:
            raise HTTPException(401, "请先登录")
        if write:
            if user.get("role") != "admin":
                raise HTTPException(403, "仅管理员可维护共享自选名单")
            if request.headers.get("X-Requested-With") != "XMLHttpRequest":
                raise HTTPException(403, "请从自选监控页面提交")
            origin = request.headers.get("origin")
            if origin and origin.rstrip("/") != str(request.base_url).rstrip("/"):
                raise HTTPException(403, "不允许跨站修改")

    @router.get("/realtime/watchlist")
    def page(request: Request):
        authorize(request)
        return templates.TemplateResponse(request, "self_watch.html", {})

    @router.get("/api/realtime/watchlist")
    def read(request: Request):
        authorize(request)
        now = shanghai_now()
        session = realtime_session_status(now)
        rows = []
        for watch in store.rows():
            state = store.state(watch["code"])
            try:
                age = (now-shanghai_now(datetime.fromisoformat(state["evaluated_at"]))).total_seconds()
            except (KeyError, ValueError, TypeError):
                age = float("inf")
            if not watch["enabled"]:
                state = {**state, "status": "paused", "reason": "已暂停"}
            elif not session["is_open"]:
                state = {**state, "status": "closed", "reason": session["reason"]}
            elif not 0 <= age <= 15:
                state = {**state, "status": "waiting", "reason": "等待监控进程更新"}
            rows.append({**watch, "assessment": state})
        return {"ok": True, "rows": rows, "alerts": store.alerts(), "session": session,
                "execution_allowed": False, "limit": 20}

    @router.get("/api/realtime/watchlist/name/{code}")
    def name(request: Request, code: str):
        authorize(request)
        import re
        from core.realtime.stock_names import stock_name
        if not re.fullmatch(r"(?:00|30|60|68|43|83|87|92)\d{4}", code):
            raise HTTPException(400, "请输入有效的六位A股代码")
        return {"ok": True, "code": code, "name": stock_name(code)}

    @router.put("/api/realtime/watchlist")
    def put(request: Request, value: WatchInput):
        authorize(request, write=True)
        try:
            store.put(value.code, value.name, enabled=value.enabled, notify=value.notify)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"ok": True}

    @router.delete("/api/realtime/watchlist/{code}")
    def remove(request: Request, code: str):
        authorize(request, write=True)
        store.remove(code)
        return {"ok": True}

    return router
