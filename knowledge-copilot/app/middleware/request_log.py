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
        """中间件核心方法：call_next(request) 之前是请求阶段，之后是响应阶段。

        参数：
            request: 进来的请求；call_next: 调用下一层（最终到达路由）并返回响应。
        返回：加工后的响应。整体类似 axios 响应拦截器，但包住的是服务端处理全过程。
        """
        # perf_counter 取单调时钟，适合测耗时（不受系统时间被调整影响）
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
            # 把 request id 回写给前端：出问题时用户报上这个 id，即可在日志里定位整次请求
            response.headers["X-Request-Id"] = request_id
        return response
