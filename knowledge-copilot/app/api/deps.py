"""可注入的通用依赖（FastAPI 的 Depends，对应 NestJS 的 Provider / Guard）。

- get_request_id：链路追踪 id。
- get_db：每请求一个数据库 session/事务（从 app.db 转出，路由直接 Depends）。
- get_current_user：真正的安全边界——验签 JWT、查用户，绕不过。
- require_role：在认证之上做角色授权（RBAC）。

前端类比：Depends 像 React Context 注入 + <RequireAuth> 路由守卫——
依赖声明在参数上，FastAPI 会在调函数前按顺序先执行；同一请求内同依赖只算一次。
"""

import uuid

from fastapi import Depends, Header
from fastapi.security import HTTPBearer
from fastapi.security.http import HTTPAuthorizationCredentials
from sqlalchemy.ext.asyncio import AsyncSession

from app import crud
from app.core.errors import AppError
from app.core.security import decode_token
from app.db import get_db
from app.models import User

__all__ = ["get_db", "get_current_user", "require_role", "get_request_id"]


def get_request_id(x_request_id: str | None = Header(default=None)) -> str:
    """优先用客户端/网关传入的 X-Request-Id，没有就生成 uuid。"""
    return x_request_id or str(uuid.uuid4())


# 认证方案选 HTTPBearer 而不是 OAuth2PasswordBearer：
# 本项目登录接口走 JSON（{email, password}）而非 OAuth2 表单，HTTPBearer 会让
# Swagger 的 Authorize 弹窗变成「直接粘贴 JWT」的单输入框，调试最直接。
# auto_error=False：未带凭证时由我们自己统一抛 401（框架默认是 403）。
bearer_scheme = HTTPBearer(auto_error=False)


async def get_current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> User:
    """从 Authorization: Bearer <token> 解出当前用户；失败 401。

    身份只从「服务端验签后的 token」得到，请求体里传 user_id/owner_id 一律不信。
    """
    if creds is None:
        raise AppError("not_authenticated", "未认证", 401)
    token = creds.credentials
    # 认证链路：HTTPBearer 取 Bearer token → decode_token 验签解出 user_id →
    # crud.user.get 查库确认用户仍存在；任一步失败都抛 401。
    user_id = decode_token(token)  # 失败会在 security 里抛 401
    user = await crud.user.get(db, user_id)
    if user is None:
        # token 合法但用户已被删除
        raise AppError("user_not_found", "用户不存在", 401)
    # 注意：这里也 Depends(get_db)，会与端点函数拿到同一个 session（请求级缓存）
    return user


def require_role(*roles: str):
    """生成一个「要求角色」依赖。普通用户命中返回 403。

    用法：admin: User = Depends(require_role("admin"))
    前端隐藏按钮只是 UX；这一道才是绕不过的授权。
    """

    async def _checker(user: User = Depends(get_current_user)) -> User:
        if user.role not in roles:
            raise AppError("forbidden", "没有权限", 403)
        return user

    return _checker
