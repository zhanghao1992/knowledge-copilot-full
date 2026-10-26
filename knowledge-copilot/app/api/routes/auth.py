"""认证接口（第 4 周）：注册 / 登录 / 当前用户。

  POST /api/v1/auth/register   注册（argon2 哈希存密码）-> 201
  POST /api/v1/auth/login      校验邮箱密码，签发 JWT
  GET  /api/v1/auth/me         凭 token 看自己是谁（验证登录态）

分层位置：路由只做「解析请求体 -> 调 crud/security -> 序列化 schema」，
密码哈希、JWT 签发都在 app.core.security，不写在本文件。
安全要点：登录失败不区分「邮箱不存在」还是「密码错」，统一 401，
避免被用来枚举哪些邮箱已注册。
"""

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app import crud, schemas
from app.api.deps import get_current_user, get_db
from app.core.config import settings
from app.core.errors import AppError
from app.core.security import create_access_token, verify_password
from app.models import User

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post(
    "/register",
    response_model=schemas.UserOut,
    status_code=status.HTTP_201_CREATED,
)
async def register(
    body: schemas.RegisterIn,
    db: AsyncSession = Depends(get_db),
) -> User:
    """POST /api/v1/auth/register：邮箱注册，无需认证；成功返回 201 + UserOut。

    请求体 RegisterIn 由 Pydantic 校验。邮箱重复时返 409（email_registered），
    入参非法返 422。密码在 crud 层做 argon2 慢哈希，明文绝不入库。
    """
    # 邮箱小写归一化，避免 A@x.com 与 a@x.com 注册成两个账号
    email = body.email.lower()
    if await crud.user.get_by_email(db, email) is not None:
        raise AppError("email_registered", "邮箱已注册", status.HTTP_409_CONFLICT)
    data = body.model_copy(update={"email": email})
    return await crud.user.create(db, data)


@router.post("/login", response_model=schemas.TokenOut)
async def login(
    body: schemas.LoginIn,
    db: AsyncSession = Depends(get_db),
) -> schemas.TokenOut:
    """POST /api/v1/auth/login：校验邮箱+密码，成功 200 签发 JWT（TokenOut）。

    邮箱不存在或密码错统一返 401「邮箱或密码错误」（防账号枚举，见模块说明）。
    前端拿到 access_token 后存 localStorage，之后请求带
    Authorization: Bearer <token>。
    """
    user = await crud.user.get_by_email(db, body.email.lower())
    # 统一错误信息：不暴露邮箱是否存在
    if user is None or not verify_password(body.password, user.hashed_password):
        raise AppError("invalid_credentials", "邮箱或密码错误", status.HTTP_401_UNAUTHORIZED)
    return schemas.TokenOut(
        access_token=create_access_token(user.id),
        expires_in=settings.access_token_expire_minutes * 60,
    )


@router.get("/me", response_model=schemas.UserOut)
async def me(current_user: User = Depends(get_current_user)) -> User:
    """GET /api/v1/auth/me：凭 Bearer token 返回当前用户（200）。

    必须带合法 token，否则 401。前端常用它在刷新页面后确认登录态是否仍有效。
    入参里没有 user_id——身份完全由 get_current_user 从 token 解出。
    """
    return current_user
