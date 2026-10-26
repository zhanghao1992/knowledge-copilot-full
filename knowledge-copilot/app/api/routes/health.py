"""健康检查（第 1 周）：第 12 周部署时扩展成探 DB/Redis/LLM 上游的依赖探针。

只暴露一个无需登录的 GET /api/v1/health。路由层只懂 HTTP：
取注入的 request_id、读配置，原样序列化返回，不碰数据库与业务。
"""

from fastapi import APIRouter, Depends

from app.api.deps import get_request_id
from app.core.config import settings

# tags 决定 Swagger 文档里的分组；此处不设 prefix，路径就是 /health
# （总路由统一在 routes/__init__.py 加 /api/v1 前缀）
router = APIRouter(tags=["health"])


@router.get("/health")
async def health_check(request_id: str = Depends(get_request_id)) -> dict[str, str]:
    """GET /api/v1/health 存活探针；无需认证，成功恒返回 200。

    响应：status / 当前 environment / request_id（方便串联日志）。
    部署后负载均衡器会周期性打这个接口判断实例是否存活。
    """
    return {"status": "ok", "environment": settings.environment, "request_id": request_id}
