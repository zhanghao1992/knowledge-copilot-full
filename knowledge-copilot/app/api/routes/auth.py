"""认证接口：注册 / 登录 / 当前用户。

  POST /api/v1/auth/register   注册（argon2 哈希存密码）-> 201
  POST /api/v1/auth/login      校验邮箱密码，签发 JWT
  GET  /api/v1/auth/me         凭 token 看自己是谁（验证登录态）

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
    return current_user
