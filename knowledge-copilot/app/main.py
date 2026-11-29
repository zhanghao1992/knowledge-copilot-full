"""FastAPI 应用入口：组装整个后端的地方（最顶层）。

这里只做「装配」：创建 app、挂中间件、注册异常处理器、include 总路由，
本身不写业务逻辑。请求流向：中间件 → /api/v1 路由（routes 层）→ services/crud → db。

前端类比：相当于前端的 main.tsx + 全局 providers（RouterProvider、拦截器、ErrorBoundary），
应用启动时把各层接在一起；app 这个 ASGI 对象等价于「整个后端应用实例」，交给 uvicorn 运行。

启动：uv run uvicorn app.main:app --port 8001 --reload
文档：启动后访问 http://127.0.0.1:8001/docs
"""

import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from app.api.routes import router as api_router
from app.core.config import settings
from app.core.errors import AppError
from app.db import engine
from app.middleware.request_log import RequestLogMiddleware
from app.observability import configure_tracer, shutdown_tracer

logger = logging.getLogger("uvicorn.error")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """应用生命周期钩子：yield 之前是启动逻辑，yield 之后是关闭逻辑。

    类似前端组件的 useEffect(() => { ...; return () => 清理 }, [])，
    但粒度是整个应用：进程启动执行一次、进程退出时清理一次。
    """
    # 启动：engine 是全局连接池，在此之前创建即可（首次连接惰性建立）
    logger.info("knowledge-copilot starting (env=%s)", settings.environment)
    # 第 11 周：按配置装 tracing 后端。默认 noop；langfuse 缺凭据 / 缺 SDK 时
    # build_langfuse_client() 会明确抛错，绝不让「以为开了观测」变成静默降级。
    configure_tracer(settings.tracing_backend)
    logger.info("tracing backend ready: %s", settings.tracing_backend)

    # 第 9 周：图编排的 checkpoint 用 SQLite 文件持久化。from_conn_string 是
    # asynccontextmanager，连接必须整个进程生命周期持有；每请求开一次就失去
    # 「暂停后换请求 / 换进程 resume」的能力（那是 checkpoint 的核心价值）。
    ckpt = Path(settings.graph_checkpoint_db)
    ckpt.parent.mkdir(parents=True, exist_ok=True)
    async with AsyncSqliteSaver.from_conn_string(str(ckpt)) as saver:
        app.state.graph_checkpointer = saver
        logger.info("graph checkpointer ready: %s", ckpt)
        yield
    # 退出：先让 saver 关掉 sqlite 连接，再释放业务库连接池。
    # 最后冲刷 Langfuse 缓冲区，否则进程退出时最后几条 trace 可能丢失。
    await engine.dispose()
    shutdown_tracer()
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
    """构造统一错误响应体；details 可选（如字段级校验明细），没有就不下发。"""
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
async def validation_error_handler(
    _: Request, exc: RequestValidationError
) -> JSONResponse:
    """入参校验失败：也收敛到统一信封，同时保留可定位字段的 details（默认 422）。"""
    fields = [
        {
            "field": ".".join(str(p) for p in err["loc"] if p != "body"),
            "msg": err["msg"],
        }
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


app.include_router(api_router)


@app.get("/", tags=["meta"])
async def root() -> dict[str, str]:
    """根路径：返回服务名与交互式文档地址，方便浏览器打开确认服务活着。"""
    return {"name": "knowledge-copilot", "docs": "/docs"}
