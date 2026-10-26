from fastapi import APIRouter
from app.api.routes import health, auth, documents, rag, chat, admin, echo

API_PREFIX = "/api/v1"
router = APIRouter(prefix=API_PREFIX)

# 父 router 已带 prefix=API_PREFIX（/api/v1），这里不要再传 prefix，
# 否则路径会变成 /api/v1/api/v1/... 导致 404。
# 子路由各自的前缀（/auth、/documents 等）在其 APIRouter(prefix=...) 里定义。
router.include_router(health.router)
router.include_router(auth.router)
router.include_router(documents.router)
router.include_router(rag.router)
router.include_router(chat.router)
router.include_router(chat.conv_router)
router.include_router(admin.router)
router.include_router(echo.router)
