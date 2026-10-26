"""users 表的数据访问（CRUD 层）。

分层位置：routes/auth.py 不直接写 SQL/ORM，只调这里；本层只负责「怎么存取」，
不含 HTTP 概念（不感知状态码）。所有函数都只 flush 不 commit——事务由 get_db 统一提交。
"""

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import models, schemas
from app.core.security import hash_password


class EmailAlreadyRegistered(Exception):
    """邮箱已被注册（数据库唯一约束的业务化表达）。"""


async def get(db: AsyncSession, user_id: int) -> models.User | None:
    """按主键取用户；不存在返回 None（用于从 JWT 里的 sub 还原当前登录用户）。"""
    return (
        await db.execute(select(models.User).where(models.User.id == user_id))
    ).scalar_one_or_none()


async def get_by_email(db: AsyncSession, email: str) -> models.User | None:
    """按邮箱取用户（登录、注册查重用）；不存在返回 None。"""
    return (
        await db.execute(select(models.User).where(models.User.email == email))
    ).scalar_one_or_none()


async def create(db: AsyncSession, data: schemas.RegisterIn) -> models.User:
    """注册：明文密码在这里变成 argon2 哈希后才落库。"""
    user = models.User(
        email=data.email,
        name=data.name,
        hashed_password=hash_password(data.password),
        role="user",
    )
    db.add(user)
    try:
        await db.flush()  # 发 INSERT 拿到 id；唯一冲突在这里抛出
    except IntegrityError as exc:
        # 唯一索引兜底并发注册同一邮箱；路由层映射成 409
        raise EmailAlreadyRegistered(data.email) from exc
    return user


async def list_with_document_count(db: AsyncSession) -> list[tuple[models.User, int]]:
    """用户列表 + 每人文档数（N+1 实验的「聚合 COUNT」版本，共 1 条 SQL）。

    返回 (user, doc_count) 列表；比 selectinload 更省——不需要真的取回文档行。
    """
    from sqlalchemy import func

    stmt = (
        select(models.User, func.count(models.Document.id))
        .outerjoin(models.User.documents)
        .group_by(models.User.id)
        .order_by(models.User.id)
    )
    rows = (await db.execute(stmt)).all()
    return [(user, count) for user, count in rows]
