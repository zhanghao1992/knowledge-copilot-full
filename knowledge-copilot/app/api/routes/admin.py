"""仅管理员可访问的接口（第 4 周，RBAC 演示 + N+1 实验）。

GET /api/v1/admin/users
  返回全部用户及每人文档数。用一条「LEFT JOIN + GROUP BY + COUNT」聚合，
  而不是先查 N 个用户、再循环访问 user.documents（那会发出 1+N 条 SQL）。

与业务路由一样，本层只解析 HTTP、声明管理员依赖、做 schema 序列化；
聚合 SQL 封装在 crud.user.list_with_document_count。

对照实验（开 SQLALCHEMY echo=True 观察实际 SQL 条数）：
- 懒加载写法：users = select(User)；循环里 print(u.documents) -> 1 + N 条
- 预加载写法：select(User).options(selectinload(User.documents)) -> 2 条
- 聚合写法（本接口）：OUTER JOIN + COUNT/GROUP BY -> 1 条，且不用取回文档行
"""

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app import crud
from app.api.deps import get_db, require_role
from app.models import User

router = APIRouter(prefix="/admin", tags=["admin"])

# 模块级先构造好角色依赖，避免在参数默认值里直接调用（B008）
require_admin = require_role("admin")


class UserWithCount(BaseModel):
    """出参模型：用户字段 + 聚合计数 document_count（相当于一个 TS interface）。"""

    id: int
    email: str
    name: str
    role: str
    document_count: int


@router.get("/users", response_model=list[UserWithCount])
async def list_users(
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> list[UserWithCount]:
    """GET /api/v1/admin/users：列出全部用户及文档数，成功 200。

    权限：未登录 401；已登录但非 admin 由 require_role 拦成 403
    （这里是纯管理员后台，资源不属于某个用户，故用 403 而非业务接口的 404）。
    参数名 _admin 下划线开头：只用它的鉴权副作用，返回值在函数体里不使用。
    """
    rows = await crud.user.list_with_document_count(db)
    return [
        UserWithCount(
            id=u.id,
            email=u.email,
            name=u.name,
            role=u.role,
            document_count=count,
        )
        for u, count in rows
    ]
