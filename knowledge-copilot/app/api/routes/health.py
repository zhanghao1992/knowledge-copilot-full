"""健康检查：第 12 周部署时扩展成探 DB/Redis/LLM 上游的依赖探针。"""

from fastapi import APIRouter, Depends

from app.api.deps import get_request_id
from app.core.config import settings

router = APIRouter(tags=["health"])


@router.get("/health")
async def health_check(request_id: str = Depends(get_request_id)) -> dict[str, str]:
    return {"status": "ok", "environment": settings.environment, "request_id": request_id}
