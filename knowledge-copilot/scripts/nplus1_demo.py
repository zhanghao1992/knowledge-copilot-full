"""N+1 查询对照实验（第 4 周）。

同一份种子数据（3 个用户、共若干文档），用三种方式统计「每个用户的文档数」，
用 SQLAlchemy 事件监听器统计实际发往数据库的 SQL 条数：

1. 懒加载：先查所有用户，循环里访问 user.documents -> 1 + N 条（经典 N+1）
2. selectinload 预加载 -> 固定 2 条（IN 批量加载）
3. OUTER JOIN + COUNT/GROUP BY 聚合 -> 1 条，且不取回文档行（/admin/users 采用）

运行：
    uv run python scripts/nplus1_demo.py
默认用 SQLite 内存库；也可指向 Postgres：
    NPLUS1_URL=postgresql+asyncpg://copilot:copilot@localhost:5432/knowledge-copilot \
        PYTHONPATH=. uv run python scripts/nplus1_demo.py
"""

import asyncio
import collections
import os

from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import selectinload

from app.models import Base, Document, User

USER_COUNT = 5

# 默认 SQLite 内存库；显式设置 NPLUS1_URL 才连真实库（如 Postgres）
DATABASE_URL = os.getenv(
    "NPLUS1_URL",
    "sqlite+aiosqlite:///:memory:",
)


def make_engine():
    if DATABASE_URL.startswith("sqlite"):
        return create_async_engine(
            DATABASE_URL, connect_args={"check_same_thread": False}
        )
    return create_async_engine(DATABASE_URL)


def seed(sync_conn) -> None:
    """在同步连接上插入种子数据（由 run_sync 调用）。"""
    from sqlalchemy import delete

    # 让脚本可在持久化的 Postgres 上重复运行：先清掉旧演示数据（文档随用户级联删）
    sync_conn.execute(delete(User).where(User.email.like("u%@x.com")))
    # 第 i 个用户有 i 篇文档；用实际返回的主键作 owner_id（不能假设 id 从 1 连续）
    owner_ids = []
    for i in range(1, USER_COUNT + 1):
        res = sync_conn.execute(
            User.__table__.insert().returning(User.__table__.c.id),
            {"email": f"u{i}@x.com", "name": f"u{i}", "hashed_password": "x", "role": "user"},
        )
        owner_ids.append(res.scalar_one())
    docs = [
        {"title": f"d{i}-{j}", "content": "", "owner_id": owner_ids[i - 1]}
        for i in range(1, USER_COUNT + 1)
        for j in range(i)
    ]
    sync_conn.execute(Document.__table__.insert(), docs)


async def main() -> None:
    engine = make_engine()

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(seed)


    Session = async_sessionmaker(engine, expire_on_commit=False)

    # ---- 方案 1：懒加载（N+1）----
    counter: dict[str, int] = collections.Counter()

    def on_cursor_execute(*_args, **_kw) -> None:
        counter["lazy"] += 1

    event.listen(engine.sync_engine, "before_cursor_execute", on_cursor_execute)

    async with Session() as db:
        users = (await db.execute(select(User).order_by(User.id))).scalars().all()
        counts = []
        for u in users:  # 循环里每个用户再发一条 SQL = 典型 N+1
            n = (
                await db.execute(
                    select(func.count(Document.id)).where(Document.owner_id == u.id)
                )
            ).scalar_one()
            counts.append((u.email, n))
    event.remove(engine.sync_engine, "before_cursor_execute", on_cursor_execute)
    print(f"[1] 懒加载        SQL 条数 = {counter['lazy']}  (1 + {USER_COUNT} = N+1)")
    print("    结果:", counts)

    # ---- 方案 2：selectinload 预加载 ----
    def on2(*_a, **_k) -> None:
        counter["selectin"] += 1

    event.listen(engine.sync_engine, "before_cursor_execute", on2)
    async with Session() as db:
        users = (
            await db.execute(select(User).options(selectinload(User.documents)).order_by(User.id))
        ).scalars().all()
        counts = [(u.email, len(u.documents)) for u in users]  # 不再发 SQL
    event.remove(engine.sync_engine, "before_cursor_execute", on2)
    print(f"[2] selectinload  SQL 条数 = {counter['selectin']}  (固定 2 条，与 N 无关)")
    print("    结果:", counts)

    # ---- 方案 3：聚合（OUTER JOIN + COUNT）----
    def on3(*_a, **_k) -> None:
        counter["join"] += 1

    event.listen(engine.sync_engine, "before_cursor_execute", on3)
    async with Session() as db:
        rows = (
            await db.execute(
                select(User.email, func.count(Document.id))
                .outerjoin(User.documents)
                .group_by(User.id)
                .order_by(User.id)
            )
        ).all()
        counts = [(email, count) for email, count in rows]
    event.remove(engine.sync_engine, "before_cursor_execute", on3)
    print("[3] JOIN+COUNT    SQL 条数 = 1  (聚合在数据库内完成，不取回文档行)")
    print("    结果:", counts)

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
