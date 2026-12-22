"""FastAPI 应用入口（uvicorn app.main:app）。"""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.auth import SESSION_COOKIE, verify_token
from app.config import Settings
from app.prometheus.client import PrometheusClient
from app.prometheus.queries import load_cluster_locations
from app.routers import api as api_router
from app.routers import auth as auth_router
from app.routers import dashboard as dashboard_router
from app.routers import health as health_router
from app.routers import resource as resource_router
from app.routers import shells as shells_router


BASE_DIR = Path(__file__).resolve().parent
PROJECT_DIR = BASE_DIR.parent


@asynccontextmanager
async def lifespan(app: FastAPI):
    """启动/关闭钩子：初始化 Prometheus 客户端、加载集群元数据。"""
    settings: Settings = app.state.settings
    app.state.prom = PrometheusClient(
        base_url=settings.prometheus_url,
        timeout_s=settings.request_timeout_s,
    )
    app.state.cluster_meta = load_cluster_locations(
        PROJECT_DIR / settings.cluster_meta_path,
    )
    try:
        yield
    finally:
        await app.state.prom.close()


def create_app() -> FastAPI:
    settings = Settings.from_env()

    templates = Jinja2Templates(directory=BASE_DIR / "templates")

    app = FastAPI(
        title="算力网络服务质量控制系统",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
    )
    app.state.settings = settings
    app.state.templates = templates

    # 登录保护：除 /login 与 /static 静态资源外，页面与 API 均需有效会话 Cookie。
    # 未登录访问页面 302 跳 /login（带 next 回跳），访问 /api/* 返回 401 JSON。
    @app.middleware("http")
    async def login_required(request: Request, call_next):
        path = request.url.path
        if path == "/login" or path.startswith("/static/"):
            return await call_next(request)

        token = request.cookies.get(SESSION_COOKIE, "")
        username = verify_token(token, settings)
        if username:
            request.state.username = username
            return await call_next(request)

        if path.startswith("/api/"):
            return JSONResponse({"detail": "未登录或登录已过期"}, status_code=401)
        target = path + (f"?{request.url.query}" if request.url.query else "")
        return RedirectResponse(url=f"/login?next={quote(target, safe='')}", status_code=302)

    app.mount(
        "/static",
        StaticFiles(directory=BASE_DIR / "static"),
        name="static",
    )

    app.include_router(auth_router.router)
    app.include_router(dashboard_router.router)
    app.include_router(shells_router.router)
    app.include_router(resource_router.router)
    app.include_router(api_router.router)
    # /health：浏览器侧时延测量页（时延由运行浏览器的设备实测）
    app.include_router(health_router.router)

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=8080,
        reload=True,
    )