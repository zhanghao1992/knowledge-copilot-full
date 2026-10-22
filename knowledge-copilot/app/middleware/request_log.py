"""HTTP 中间件（类比前端的 axios 拦截器，但运行在服务端）。

每个请求在进入路由前、响应返回后都会经过这里，适合做：
请求日志、统一追加响应头、耗时统计等。
"""

import logging
import time

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

logger = logging.getLogger("copilot.request")


class RequestLogMiddleware(BaseHTTPMiddleware):
    """记录每个请求的方法、路径、状态码、耗时，并回写 X-Request-Id。"""

    async def dispatch(self, request: Request, call_next) -> Response:
        start = time.perf_counter()
        # 请求体还没读，先从头里取网关注入的 request id（没有就让路由依赖自己生成）
        request_id = request.headers.get("x-request-id")

        try:
            response = await call_next(request)
        except Exception:
            dur_ms = (time.perf_counter() - start) * 1000
            logger.exception("%s %s -> 500 %.1fms", request.method, request.url.path, dur_ms)
            raise

        dur_ms = (time.perf_counter() - start) * 1000
        # 不记 querystring 里可能带的敏感参数，只记 path
        logger.info(
            "%s %s -> %s %.1fms",
            request.method,
            request.url.path,
            response.status_code,
            dur_ms,
        )
        if request_id:
            response.headers["X-Request-Id"] = request_id
        return response
