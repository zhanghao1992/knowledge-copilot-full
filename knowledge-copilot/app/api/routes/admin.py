"""仅管理员可访问的接口（RBAC 演示 + N+1 实验）。

GET /api/v1/admin/users
  返回全部用户及每人文档数。用一条「LEFT JOIN + GROUP BY + COUNT」聚合，
  而不是先查 N 个用户、再循环访问 user.documents（那会发出 1+N 条 SQL）。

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
