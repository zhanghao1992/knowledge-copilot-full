"""HTTP 中间件（类比前端的 axios 拦截器，但运行在服务端）。

每个请求在进入路由前、响应返回后都会经过这里，适合做：
请求日志、统一追加响应头、耗时统计等。

第 11 周：这里也是一条 trace 的根。中间件生成/透传 request_id，写入
request.state 供路由依赖复用，并开 `http.request` 根 span；下游的 RAG / LLM /
工具 span 通过 ContextVar 自动挂到它下面。默认后端是 noop，不改任何 HTTP 行为。
"""

import logging
import time
import uuid

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from app.observability import reset_trace_context, set_trace_context, span

logger = logging.getLogger("copilot.request")


def _feature_for(path: str) -> str:
    """按路径给 trace 打功能标签（成本低，便于按 feature 聚合成本与延迟）。"""
    if "/agent" in path:
        return "agent"
    if "/graph" in path:
        return "graph"
    if "/rag" in path or "/chat" in path or "/conversations" in path:
        return "rag"
    if "/documents" in path:
        return "documents"
    return "api"


class RequestLogMiddleware(BaseHTTPMiddleware):
    """记录每个请求的方法、路径、状态码、耗时，并回写 X-Request-Id。"""

    async def dispatch(self, request: Request, call_next) -> Response:
        """中间件核心方法：call_next(request) 之前是请求阶段，之后是响应阶段。

        参数：
            request: 进来的请求；call_next: 调用下一层（最终到达路由）并返回响应。
        返回：加工后的响应。整体类似 axios 响应拦截器，但包住的是服务端处理全过程。
        """
        # perf_counter 取单调时钟，适合测耗时（不受系统时间被调整影响）
        start = time.perf_counter()
        # 网关注入的 X-Request-Id 优先；没有就自己生成一个，并让路由依赖复用同一个，
        # 避免「响应头 / 日志 / trace / 响应体」四处各生成一个 id 对不上。
        request_id = request.headers.get("x-request-id") or str(uuid.uuid4())
        request.state.trace_request_id = request_id
        token = set_trace_context(
            request_id=request_id, feature=_feature_for(request.url.path)
        )

        try:
            with span("http.request", method=request.method, path=request.url.path) as root:
                try:
                    response = await call_next(request)
                except Exception:
                    dur_ms = (time.perf_counter() - start) * 1000
                    logger.exception(
                        "%s %s -> 500 %.1fms", request.method, request.url.path, dur_ms
                    )
                    raise  # span() 会把该 span 标 error，异常继续交给全局兜底

                dur_ms = (time.perf_counter() - start) * 1000
                # 不记 querystring 里可能带的敏感参数，只记 path
                logger.info(
                    "%s %s -> %s %.1fms",
                    request.method,
                    request.url.path,
                    response.status_code,
                    dur_ms,
                )
                root.set(status_code=response.status_code)
                response.headers["X-Request-Id"] = request_id
                return response
        finally:
            reset_trace_context(token)
