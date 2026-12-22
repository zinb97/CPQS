"""登录 / 退出路由。

表单解析用标准库 urllib.parse.parse_qs，不依赖 python-multipart。
"""
from __future__ import annotations

import asyncio
import urllib.parse

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.auth import (
    SESSION_COOKIE,
    check_credentials,
    make_token,
    safe_next_url,
    verify_token,
)


router = APIRouter()


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request, next: str = "") -> HTMLResponse:
    settings = request.app.state.settings
    next_url = safe_next_url(next, "")
    token = request.cookies.get(SESSION_COOKIE, "")
    if verify_token(token, settings):
        return RedirectResponse(url=next_url or "/", status_code=302)
    return request.app.state.templates.TemplateResponse(
        request,
        "login.html",
        {
            "title": "用户登录 - 算力网络服务质量控制系统",
            "next_url": next_url,
            "username": "",
            "error": "",
        },
    )


@router.post("/login")
async def login_submit(request: Request):
    settings = request.app.state.settings
    raw = (await request.body()).decode("utf-8", errors="replace")
    form = urllib.parse.parse_qs(raw, keep_blank_values=True)

    def _get(key: str) -> str:
        vals = form.get(key) or [""]
        return vals[0]

    username = _get("username")
    password = _get("password")
    next_url = safe_next_url(_get("next"), "/")

    if check_credentials(username, password, settings):
        resp = RedirectResponse(url=next_url, status_code=303)
        resp.set_cookie(
            key=SESSION_COOKIE,
            value=make_token(username, settings),
            max_age=int(settings.auth_session_ttl_s),
            httponly=True,
            samesite="lax",
            path="/",
        )
        return resp

    # 失败时轻微非阻塞延迟，减缓暴力破解
    await asyncio.sleep(0.4)
    return request.app.state.templates.TemplateResponse(
        request,
        "login.html",
        {
            "title": "用户登录 - 算力网络服务质量控制系统",
            "next_url": next_url if next_url != "/" else "",
            "username": username,
            "error": "用户名或密码错误，请重新输入",
        },
        status_code=401,
    )


@router.api_route("/logout", methods=["GET", "POST"])
async def logout(request: Request) -> RedirectResponse:
    resp = RedirectResponse(url="/login", status_code=302)
    resp.delete_cookie(key=SESSION_COOKIE, path="/")
    return resp
