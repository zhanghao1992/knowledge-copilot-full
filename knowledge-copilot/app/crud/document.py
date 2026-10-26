"""documents 表的数据访问。

安全约定：所有面向单用户的查询/写操作都在 WHERE 里同时带 id 和 owner_id——
属主隔离在数据层兜底，路由层漏了也查不到别人的数据（防 IDOR）。
"""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import models


async def create(
    db: AsyncSession, owner_id: int, *, title: str, content: str = ""
) -> models.Document:
    """新建文档。只吃基础类型，不依赖 HTTP schema（持久层不渗漏）。

    owner_id 只来自调用方传入的「当前登录用户 id」，绝不来自请求体。
    """
    doc = models.Document(title=title, content=content, owner_id=owner_id)
    db.add(doc)
    await db.flush()  # 发 INSERT 拿到自增 id；提交由 get_db 的事务统一完成
    return doc


async def list_for_user(
    db: AsyncSession, owner_id: int, skip: int, limit: int
) -> tuple[list[models.Document], int]:
    """返回 (当前页文档, 该用户文档总数)，两条都是带 owner_id 的聚合/分页查询。"""
    stmt = (
        select(models.Document)
        .where(models.Document.owner_id == owner_id)
        .order_by(models.Document.id.desc())
        .offset(skip)
        .limit(limit)
    )
    items = list((await db.execute(stmt)).scalars().all())

    total = (
        await db.execute(
            select(func.count())
            .select_from(models.Document)
            .where(models.Document.owner_id == owner_id)
        )
    ).scalar_one()
    return items, total


async def get_for_user(
    db: AsyncSession, doc_id: int, owner_id: int
) -> models.Document | None:
    """WHERE id=? AND owner_id=?：属主不匹配时和「不存在」无法区分（配合 404）。"""
    return (
        await db.execute(
            select(models.Document).where(
                models.Document.id == doc_id,
                models.Document.owner_id == owner_id,
            )
        )
    ).scalar_one_or_none()


async def update_for_user(
    db: AsyncSession,
    doc_id: int,
    owner_id: int,
    *,
    title: str | None = None,
    content: str | None = None,
) -> models.Document | None:
    """局部更新：None 表示不改。返回 None 表示不属于该用户（配合 404）。"""
    doc = await get_for_user(db, doc_id, owner_id)
    if doc is None:
        return None
    if title is not None:
        doc.title = title
    if content is not None:
        doc.content = content
    await db.flush()
    return doc


async def delete_for_user(db: AsyncSession, doc_id: int, owner_id: int) -> bool:
    """删除文档，返回是否删到。属主不匹配/不存在都返回 False（路由映射成 404）。"""
    doc = await get_for_user(db, doc_id, owner_id)
    if doc is None:
        return False
    await db.delete(doc)
    await db.flush()
    return True
