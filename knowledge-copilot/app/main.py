"""FastAPI 应用入口。

启动：uv run uvicorn app.main:app --reload
文档：启动后访问 http://127.0.0.1:8000/docs
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routes import admin, auth, chat, documents, echo, health, rag
from app.core.config import settings
from app.core.errors import AppError
from app.db import engine
from app.middleware.request_log import RequestLogMiddleware

logger = logging.getLogger("uvicorn.error")

API_PREFIX = "/api/v1"


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    # 启动：engine 是全局连接池，在此之前创建即可（首次连接惰性建立）
    logger.info("knowledge-copilot starting (env=%s)", settings.environment)
    yield
    # 关闭：释放连接池，第 6 周还会在这里关闭向量库连接
    await engine.dispose()
    logger.info("knowledge-copilot shutting down")


app = FastAPI(
    title="knowledge-copilot",
    version="0.1.0",
    description="前端 → AI 全栈 12 周学习主线项目",
    lifespan=lifespan,
)


# 中间件是「洋葱模型」：后 add 的在更外层。
# CORS 放最外层，保证预检(OPTIONS)请求也能被正确处理；日志中间件在里层记录真实状态码。
app.add_middleware(RequestLogMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _error_envelope(code: str, message: str, details: object = None) -> dict:
    body: dict = {"error": {"code": code, "message": message}}
    if details is not None:
        body["error"]["details"] = details
    return body


@app.exception_handler(AppError)
async def app_error_handler(_: Request, exc: AppError) -> JSONResponse:
    """统一业务错误响应格式：{"error": {"code", "message"}}。"""
    return JSONResponse(
        status_code=exc.status_code,
        content=_error_envelope(exc.code, exc.message),
    )


@app.exception_handler(RequestValidationError)
async def validation_error_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
    """入参校验失败：也收敛到统一信封，同时保留可定位字段的 details（默认 422）。"""
    fields = [
        {"field": ".".join(str(p) for p in err["loc"] if p != "body"), "msg": err["msg"]}
        for err in exc.errors()
    ]
    return JSONResponse(
        status_code=422,
        content=_error_envelope("validation_error", "参数校验失败", details=fields),
    )


@app.exception_handler(Exception)
async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """兜底：未预期异常不把内部细节（堆栈/SQL/文件路径）泄漏给客户端，统一记日志。"""
    logger.exception("unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content=_error_envelope("internal_error", "服务器内部错误"),
    )


app.include_router(health.router, prefix=API_PREFIX)
app.include_router(auth.router, prefix=API_PREFIX)
app.include_router(documents.router, prefix=API_PREFIX)
app.include_router(rag.router, prefix=API_PREFIX)
app.include_router(chat.router, prefix=API_PREFIX)
app.include_router(chat.conv_router, prefix=API_PREFIX)
app.include_router(admin.router, prefix=API_PREFIX)
app.include_router(echo.router, prefix=API_PREFIX)


@app.get("/", tags=["meta"])
async def root() -> dict[str, str]:
    return {"name": "knowledge-copilot", "docs": "/docs"}
